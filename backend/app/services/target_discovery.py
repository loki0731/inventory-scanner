"""
Обнаружение живых хостов (host discovery) через nmap -sn.

Используется в двух местах:
  * как подготовительный шаг перед инвентаризацией подсети (discover_targets,
    чтобы не тратить попытки аутентификации на мёртвые хосты);
  * как самостоятельный тип сканирования "Host discovery" (run_host_discovery,
    app/api/discovery.py) — без каких-либо учётных данных, только живость.

Защита от false positive
-------------------------
Голый "nmap -sn" на части сетей массово врёт: прозрачный firewall,
балансировщик или upstream-роутер отвечает ICMP Echo Reply за ЛЮБОЙ адрес
подсети (в том числе за несуществующие хосты), и тогда "живыми" оказываются
99% адресов. Чтобы не тащить это в инвентаризацию и не показывать в отчёте
"все 254 адреса подсети живы", здесь применяется двухпроходная проверка:

 1. Обычный sweep (ICMP echo + ARP на локальном сегменте + TCP SYN/ACK —
    это то, что nmap -sn и так делает по умолчанию), с флагом --reason,
    чтобы знать, ЧЕМ именно хост подтвердил, что он жив.
 2. Если в опрошенной пачке (>= _FALSE_POSITIVE_MIN_BATCH адресов) живыми
    оказались подозрительно много (>= _FALSE_POSITIVE_RATIO) — это сигнал
    "кто-то отвечает за всех". Для хостов, подтверждённых только слабой
    причиной (эхо на ICMP, которое как раз и подделывается таким
    "отвечающим за всех" устройством), запускается контрольный проход:
    прицельные TCP SYN/ACK-пробы по горстке частых портов. Поддельные
    ICMP-ответы для несуществующих адресов TCP-рукопожатием не
    подтверждаются, поэтому второй проход либо подтверждает хост, либо
    переводит его обратно в "не отвечает".
    ARP-ответы (arp-response) и настоящие TCP SYN/ACK/RST — сильные
    сигналы сами по себе: подделать их для каждого адреса подсети
    устройству, которое не является этим адресом, уже не получится.
"""

import asyncio
from dataclasses import dataclass
from ipaddress import ip_address, ip_network
from xml.etree import ElementTree

MAX_BULK_TARGETS = 4096

# Эти причины ("why nmap thinks the host is up") нельзя массово подделать
# ответом за произвольный адрес подсети: ARP привязан к MAC на локальном
# сегменте, а SYN-ACK/RST требует реального TCP-стека именно на этом IP.
_STRONG_REASONS = {"arp-response", "syn-ack", "reset"}
_FALSE_POSITIVE_MIN_BATCH = 8
_FALSE_POSITIVE_RATIO = 0.9
_RECHECK_PROBE_ARGS = ("-PS22,80,443,445,3389,8080", "-PA80,443", "--max-retries", "1")


def parse_targets(value: str) -> list[str]:
    addresses: dict[str, None] = {}
    tokens = value.split()
    if not tokens:
        raise ValueError("Enter at least one IP address or CIDR")
    for token in tokens:
        try:
            if "/" in token:
                network = ip_network(token, strict=False)
                if network.num_addresses > MAX_BULK_TARGETS + 2:
                    raise ValueError(f"Network exceeds {MAX_BULK_TARGETS} hosts")
                targets = network.hosts()
            else:
                targets = (ip_address(token),)
        except ValueError as exc:
            raise ValueError(f"{token}: {exc}") from exc
        for address in targets:
            addresses[str(address)] = None
            if len(addresses) > MAX_BULK_TARGETS:
                raise ValueError(f"At most {MAX_BULK_TARGETS} distinct hosts per request")
    return list(addresses)


@dataclass
class TargetSelection:
    targets: list[str]
    reachable: list[str]
    skipped: list[dict[str, str]]


@dataclass
class HostProbeResult:
    ip_address: str
    alive: bool
    reason: str | None = None       # причина nmap ("echo-reply", "syn-ack", "arp-response", ...)
    rechecked: bool = False         # прошёл(ла) через контрольный TCP-проход


@dataclass
class DiscoverySummary:
    total: int
    alive: int
    false_positive_guard_triggered: bool
    results: list[HostProbeResult]


class TargetDiscoveryError(RuntimeError):
    pass


async def _run_nmap(addresses: list[str], ipv6: bool, extra_args: tuple[str, ...] = ()) -> dict[str, str]:
    """Один запуск nmap -sn. Возвращает {ip: reason} для живых адресов из `addresses`."""
    args = ["nmap", "-sn", "-n", "--reason", "-oX", "-", "-iL", "-", *extra_args]
    if ipv6:
        args.append("-6")
    try:
        process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise TargetDiscoveryError("Subnet discovery could not start nmap") from exc

    try:
        output, error = await asyncio.wait_for(
            process.communicate(("\n".join(addresses) + "\n").encode()), timeout=45,
        )
    except (TimeoutError, asyncio.CancelledError) as exc:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise TargetDiscoveryError("nmap subnet discovery timed out after 45 seconds") from exc

    if process.returncode != 0:
        details = " ".join(error.decode(errors="replace").split())[:400]
        raise TargetDiscoveryError(f"nmap subnet discovery failed: {details or process.returncode}")
    try:
        root = ElementTree.fromstring(output)
    except ElementTree.ParseError as exc:
        raise TargetDiscoveryError("nmap returned invalid discovery results") from exc

    wanted = set(addresses)
    found: dict[str, str] = {}
    for host in root.findall("host"):
        status = host.find("status")
        if status is None or status.get("state") != "up":
            continue
        reason = status.get("reason") or "unknown"
        for address in host.findall("address"):
            if address.get("addrtype") in {"ipv4", "ipv6"}:
                ip = str(ip_address(address.attrib["addr"]))
                if ip in wanted:
                    found[ip] = reason
    return found


async def nmap_live_addresses(addresses: list[str], ipv6: bool) -> set[str]:
    """Старый плоский интерфейс (только множество живых адресов, без reason
    и без защиты от false positive). Оставлен ради обратной совместимости
    для внешнего кода/тестов, которые патчат именно эту функцию; текущая
    реализация (discover_targets/run_host_discovery) использует
    probe_hosts() и сюда не заходит."""
    return set(await _run_nmap(addresses, ipv6))


async def probe_hosts(addresses: list[str], ipv6: bool) -> tuple[list[HostProbeResult], bool]:
    """nmap -sn по списку адресов с защитой от false positive.

    Возвращает (результаты по каждому адресу, сработала ли защита от
    массового ложного "живой")."""
    if not addresses:
        return [], False

    reasons = await _run_nmap(addresses, ipv6)
    guard_triggered = (
        len(addresses) >= _FALSE_POSITIVE_MIN_BATCH
        and len(reasons) / len(addresses) >= _FALSE_POSITIVE_RATIO
    )

    results: list[HostProbeResult] = []
    to_recheck: list[str] = []
    for ip in addresses:
        reason = reasons.get(ip)
        if reason is None:
            results.append(HostProbeResult(ip, False, None))
        elif guard_triggered and reason not in _STRONG_REASONS:
            to_recheck.append(ip)
        else:
            results.append(HostProbeResult(ip, True, reason))

    if to_recheck:
        confirmed = await _run_nmap(to_recheck, ipv6, _RECHECK_PROBE_ARGS)
        for ip in to_recheck:
            reason = confirmed.get(ip)
            results.append(HostProbeResult(ip, reason is not None, reason or reasons.get(ip), rechecked=True))

    order = {ip: index for index, ip in enumerate(addresses)}
    results.sort(key=lambda item: order[item.ip_address])
    return results, guard_triggered


async def _probe_all(targets: list[str]) -> tuple[list[HostProbeResult], bool]:
    v4 = [item for item in targets if ":" not in item]
    v6 = [item for item in targets if ":" in item]
    batches = [probe_hosts(items, ipv6) for items, ipv6 in ((v4, False), (v6, True)) if items]
    if not batches:
        return [], False
    outcomes = await asyncio.gather(*batches, return_exceptions=True)
    results: list[HostProbeResult] = []
    guard_triggered = False
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome
        batch_results, batch_guard = outcome
        results.extend(batch_results)
        guard_triggered = guard_triggered or batch_guard
    return results, guard_triggered


async def run_host_discovery(value: str) -> DiscoverySummary:
    """Самостоятельный host discovery: только живость, без креденшлов и инвентаризации."""
    targets = parse_targets(value)
    results, guard_triggered = await _probe_all(targets)
    by_ip = {item.ip_address: item for item in results}
    ordered = [by_ip[ip] for ip in targets if ip in by_ip]
    return DiscoverySummary(
        total=len(targets), alive=sum(item.alive for item in ordered),
        false_positive_guard_triggered=guard_triggered, results=ordered,
    )


async def discover_targets(value: str) -> TargetSelection:
    # Явно указанные IP всегда идут в очередь; диапазоны CIDR сначала
    # сужаются до отвечающих хостов через nmap -sn (с защитой от false
    # positive, см. probe_hosts), чтобы задача по большой подсети не тратила
    # попытки аутентификации на мёртвые хосты.
    targets = parse_targets(value)
    explicit = {str(ip_address(token)) for token in value.split() if "/" not in token}
    subnet_targets = [item for item in targets if item not in explicit]
    results, _ = await _probe_all(subnet_targets)
    live = explicit | {item.ip_address for item in results if item.alive}
    reasons = {item.ip_address: item for item in results}
    return TargetSelection(
        targets,
        [item for item in targets if item in live],
        [
            {
                "ip_address": item,
                "reason": (
                    "No response confirmed by TCP probe after a suspected network-wide false ping reply"
                    if item in reasons and reasons[item].rechecked and not reasons[item].alive
                    else "No response during nmap host discovery"
                ),
            }
            for item in targets if item not in live
        ],
    )
