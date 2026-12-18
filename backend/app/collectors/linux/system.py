import json

import json

from app.collectors.base import Collector
from app.domain.inventory import RawInventory


class LinuxSystemCollector(Collector):
    """
    Собирает системную информацию Linux-хоста за один SSH-вызов.

    Собираемые данные:
      - OS: /etc/os-release (vendor, name, version, ID_LIKE)
      - hostname / FQDN
      - kernel (uname -sr)
      - architecture (uname -m)
      - CPU (кол-во логических ядер)
      - RAM (MemTotal из /proc/meminfo, байты)
      - IP-адрес основного интерфейса (hostname -I)
      - Uptime (секунды из /proc/uptime)
    """

    name = "linux.system"

    # Маркеры секций в выводе одной команды
    _SECTIONS = (
        "__OS__",
        "__HOST__",
        "__FQDN__",
        "__KERNEL__",
        "__ARCH__",
        "__CPU__",
        "__RAM__",
        "__IP__",
        "__UPTIME__",
    )

    # Команда намеренно сформирована так, чтобы работать на любом POSIX-sh
    # (без башизмов), и не падать если какой-то файл отсутствует.
    _CMD = (
        "printf '__OS__\\n'; cat /etc/os-release 2>/dev/null; "
        "printf '__HOST__\\n'; hostname 2>/dev/null; "
        "printf '__FQDN__\\n'; hostname -f 2>/dev/null || hostname; "
        "printf '__KERNEL__\\n'; uname -sr 2>/dev/null; "
        "printf '__ARCH__\\n'; uname -m 2>/dev/null; "
        "printf '__CPU__\\n'; nproc 2>/dev/null || grep -c '^processor' /proc/cpuinfo 2>/dev/null || echo ''; "
        "printf '__RAM__\\n'; awk '/MemTotal:/{print $2*1024}' /proc/meminfo 2>/dev/null; "
        "printf '__IP__\\n'; hostname -I 2>/dev/null | awk '{print $1}'; "
        "printf '__UPTIME__\\n'; awk '{print int($1)}' /proc/uptime 2>/dev/null; "
        "printf '__NETWORK__\\n'; ip -j address show 2>/dev/null || true; "
        "printf '__STORAGE__\\n'; lsblk -J -b -d -o NAME,TYPE,TRAN,RM,SIZE,MODEL 2>/dev/null || true"
    )

    async def collect(self, connection, inventory: RawInventory) -> None:
        data = await connection.run(self._CMD)
        sections = self._parse_sections(data)

        os_data = self._parse_os_release(sections.get("os", []))
        s = inventory.system

        s.platform = "linux"
        s.os_evidence = os_data
        s.os_vendor = os_data.get("ID")
        s.os_name = os_data.get("PRETTY_NAME") or os_data.get("NAME")
        s.os_version = os_data.get("VERSION_ID")

        # ID_LIKE позволяет downstream-дистрибутивам (Mint, PopOS, Kali)
        # корректно наследовать логику выбора пакетного менеджера
        s.os_id_like = os_data.get("ID_LIKE", "")

        s.hostname = self._one_line(sections.get("host", []))
        s.fqdn = self._one_line(sections.get("fqdn", [])) or s.hostname
        s.kernel = self._one_line(sections.get("kernel", []))
        s.architecture = self._one_line(sections.get("arch", []))
        s.ip_address = self._one_line(sections.get("ip", []))

        try:
            interfaces = json.loads("\n".join(sections.get("network", [])) or "[]")
        except json.JSONDecodeError:
            interfaces = []
        s.network_interfaces = [
            {
                "name": item["ifname"],
                "mac": item.get("address"),
                "addresses": [
                    f"{entry['local']}/{entry['prefixlen']}"
                    for entry in item.get("addr_info", [])
                    if entry.get("local") and entry.get("prefixlen") is not None
                ],
            }
            for item in interfaces if item.get("ifname") and "LOOPBACK" not in item.get("flags", [])
        ]

        storage = self._one_line(sections.get("storage", []))
        if storage:
            try:
                devices = json.loads(storage).get("blockdevices", [])
                s.storage_devices = []
                for device in devices:
                    if device.get("type") != "disk":
                        continue
                    bus = device.get("tran")
                    removable = bus == "usb" or str(device.get("rm")).lower() in {"1", "true"}
                    s.storage_devices.append({
                        "name": "/dev/" + device["name"], "label": device.get("model"),
                        "type": "USB" if bus == "usb" else "Removable" if removable else "Fixed",
                        "bus": bus, "size_bytes": device.get("size"),
                        "removable": removable, "software_scan": False if removable else None,
                    })
            except (ValueError, KeyError, TypeError):
                s.storage_devices = None

        cpu_raw = self._one_line(sections.get("cpu", []))
        s.cpu = cpu_raw if cpu_raw and cpu_raw.isdigit() else None

        ram_raw = self._one_line(sections.get("ram", []))
        s.ram_bytes = int(ram_raw) if ram_raw and ram_raw.isdigit() else None

        uptime_raw = self._one_line(sections.get("uptime", []))
        s.uptime_seconds = int(uptime_raw) if uptime_raw and uptime_raw.isdigit() else None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _parse_sections(self, data: str) -> dict[str, list[str]]:
        sections: dict[str, list[str]] = {}
        current: str | None = None
        for line in data.splitlines():
            marker = line.strip()
            if marker.startswith("__") and marker.endswith("__"):
                current = marker.strip("_").lower()
                sections[current] = []
            elif current is not None:
                sections[current].append(line)
        return sections

    def _parse_os_release(self, lines: list[str]) -> dict[str, str]:
        result: dict[str, str] = {}
        for line in lines:
            if "=" in line:
                k, v = line.split("=", 1)
                result[k.strip()] = v.strip().strip('"')
        return result

    def _one_line(self, lines: list[str]) -> str | None:
        val = "\n".join(lines).strip()
        return val or None
