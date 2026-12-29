"""
Тесты host discovery (nmap -sn) и защиты от массового false positive.

Реальный nmap не запускается: _run_nmap подменяется фикстурой, которая
по сигнатуре вызова (обычный sweep vs контрольный TCP-проход — отличаются
наличием extra_args) возвращает заранее заданные причины.
"""
import pytest

from app.services import target_discovery as td


def _patch_nmap(monkeypatch, *, sweep: dict[str, str], recheck: dict[str, str] | None = None):
    calls = []

    async def fake_run_nmap(addresses, ipv6, extra_args=()):
        calls.append((set(addresses), extra_args))
        source = recheck if extra_args else sweep
        return {ip: reason for ip, reason in source.items() if ip in addresses}

    monkeypatch.setattr(td, "_run_nmap", fake_run_nmap)
    return calls


@pytest.mark.asyncio
async def test_small_batch_trusts_plain_ping_reply(monkeypatch):
    # Маленькая пачка (< _FALSE_POSITIVE_MIN_BATCH) — guard не должен включаться
    # даже если ответили все адреса.
    addresses = [f"10.0.0.{i}" for i in range(1, 4)]
    _patch_nmap(monkeypatch, sweep={ip: "echo-reply" for ip in addresses})

    results, guard = await td.probe_hosts(addresses, ipv6=False)

    assert guard is False
    assert all(item.alive for item in results)
    assert all(not item.rechecked for item in results)


@pytest.mark.asyncio
async def test_network_wide_false_positive_is_rechecked_and_rejected(monkeypatch):
    # Подсеть из 20 адресов: "отвечает" 19 из 20 только по ICMP echo-reply —
    # похоже на устройство, отвечающее за всю подсеть. Контрольный TCP-проход
    # подтверждает только реально живой хост.
    addresses = [f"10.0.1.{i}" for i in range(1, 21)]
    real_host = "10.0.1.5"
    sweep = {ip: "echo-reply" for ip in addresses if ip != addresses[-1]}  # 19 из 20 отвечают
    calls = _patch_nmap(monkeypatch, sweep=sweep, recheck={real_host: "syn-ack"})

    results, guard = await td.probe_hosts(addresses, ipv6=False)

    assert guard is True
    alive = {item.ip_address for item in results if item.alive}
    assert alive == {real_host}
    # Второй (контрольный) проход должен был реально состояться.
    assert any(extra for _, extra in calls)
    rechecked_ips = {ip for item in results if item.rechecked for ip in [item.ip_address]}
    assert real_host in rechecked_ips
    assert all(not item.alive for item in results if item.ip_address != real_host)


@pytest.mark.asyncio
async def test_strong_reason_skips_recheck_even_under_guard(monkeypatch):
    # Тот же сценарий "подозрительно много живых", но хост подтверждён ARP —
    # сильный сигнал, контрольный проход для него не нужен.
    addresses = [f"10.0.2.{i}" for i in range(1, 11)]
    sweep = {ip: "echo-reply" for ip in addresses}
    sweep[addresses[0]] = "arp-response"
    calls = _patch_nmap(monkeypatch, sweep=sweep, recheck={})

    results, guard = await td.probe_hosts(addresses, ipv6=False)

    assert guard is True
    by_ip = {item.ip_address: item for item in results}
    assert by_ip[addresses[0]].alive is True
    assert by_ip[addresses[0]].rechecked is False


@pytest.mark.asyncio
async def test_discover_targets_keeps_explicit_ips_without_probing(monkeypatch):
    async def fail_if_called(addresses, ipv6, extra_args=()):
        raise AssertionError("explicit IPs must not be probed")

    monkeypatch.setattr(td, "_run_nmap", fail_if_called)

    selection = await td.discover_targets("192.0.2.42")

    assert selection.targets == ["192.0.2.42"]
    assert selection.reachable == ["192.0.2.42"]
    assert selection.skipped == []


@pytest.mark.asyncio
async def test_run_host_discovery_reports_totals(monkeypatch):
    addresses = [f"10.0.3.{i}" for i in range(1, 6)]
    sweep = {addresses[0]: "syn-ack", addresses[1]: "arp-response"}
    _patch_nmap(monkeypatch, sweep=sweep)

    summary = await td.run_host_discovery(" ".join(addresses))

    assert summary.total == 5
    assert summary.alive == 2
    assert summary.false_positive_guard_triggered is False
    assert [item.ip_address for item in summary.results] == addresses
