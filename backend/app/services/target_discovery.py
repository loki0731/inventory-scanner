"""Discover live inventory targets before queuing credentialed collectors."""

import asyncio
from dataclasses import dataclass
from ipaddress import ip_address, ip_network
from xml.etree import ElementTree

MAX_BULK_TARGETS = 4096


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


class TargetDiscoveryError(RuntimeError):
    pass


async def nmap_live_addresses(addresses: list[str], ipv6: bool) -> set[str]:
    args = ["nmap", "-sn", "-n", "-oX", "-", "-iL", "-"]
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

    found = set()
    for host in root.findall("host"):
        status = host.find("status")
        if status is None or status.get("state") != "up":
            continue
        for address in host.findall("address"):
            if address.get("addrtype") in {"ipv4", "ipv6"}:
                found.add(str(ip_address(address.attrib["addr"])))
    return found.intersection(addresses)


async def discover_targets(value: str) -> TargetSelection:
    targets = parse_targets(value)
    explicit = {str(ip_address(token)) for token in value.split() if "/" not in token}
    subnet_targets = [item for item in targets if item not in explicit]
    v4 = [item for item in subnet_targets if ":" not in item]
    v6 = [item for item in subnet_targets if ":" in item]
    live = set(explicit)
    discoveries = [nmap_live_addresses(items, ipv6) for items, ipv6 in ((v4, False), (v6, True)) if items]
    if discoveries:
        results = await asyncio.gather(*discoveries, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result
            live.update(result)
    return TargetSelection(
        targets,
        [item for item in targets if item in live],
        [{"ip_address": item, "reason": "No response during nmap host discovery"}
         for item in targets if item not in live],
    )
