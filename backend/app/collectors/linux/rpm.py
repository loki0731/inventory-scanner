from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, SoftwareItem


class RpmCollector(Collector):
    """Read native installed package metadata and retain distribution revisions."""

    name = "linux.rpm"

    _QUERY = (
        "rpm -qa --qf "
        "'%{NAME}\\t%{EPOCH}:%{VERSION}-%{RELEASE}\\t%{ARCH}\\t%{VENDOR}\\t%{SOURCERPM}\\n'"
    )

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        out = await connection.run(self._QUERY)
        os_id = inventory.system.os_vendor

        valid = 0
        malformed = False
        for line in filter(str.strip, out.splitlines()):
            parts = line.split("\t", 4)
            if len(parts) != 5:
                malformed = True
                continue

            name = parts[0].strip()
            version_raw = parts[1].strip()
            arch = parts[2].strip() or "unknown"
            vendor = self._none(parts[3].strip() if len(parts) > 3 else "")
            source_rpm = self._none(parts[4].strip() if len(parts) > 4 else "")

            if not name or not version_raw or arch == "unknown":
                malformed = True
                continue
            valid += 1

            # rpm выводит "(none):" когда epoch отсутствует — нормализуем
            version = version_raw.replace("(none):", "")
            epoch, _, evr = version_raw.partition(":")
            upstream_ver, has_release, release = (evr or epoch).rpartition("-")
            upstream_ver = upstream_ver if has_release else (evr or epoch)
            epoch = epoch if epoch.isdigit() and evr else None

            # source package — имя без версии и .src.rpm
            source_pkg = self._sourcerpm_to_name(source_rpm) or name

            inventory.software.append(SoftwareItem(
                name=name,
                version=version,
                version_upstream=upstream_ver,
                vendor=vendor,
                source="rpm",
                source_package=source_pkg,
                package_source=os_id,
                ecosystem="system",
                architecture=arch,
                raw_version=version_raw,
                evidence={
                    "type": "package_manager",
                    "source": "rpm",
                    "source_rpm": source_rpm,
                    "epoch": epoch, "version": upstream_ver, "release": release if has_release else None,
                },
            ))

        if malformed:
            return CollectionStatus.PARTIAL
        return CollectionStatus.SUCCESS if valid else CollectionStatus.EMPTY

    @staticmethod
    def _none(val: str) -> str | None:
        return None if not val or val.lower() == "(none)" else val

    @staticmethod
    def _sourcerpm_to_name(source_rpm: str | None) -> str | None:
        """openssl-1.1.1k-7.el8.src.rpm → openssl"""
        if not source_rpm or source_rpm.lower() == "(none)":
            return None
        # Убираем .src.rpm и версионный хвост
        base = source_rpm.removesuffix(".src.rpm")
        # base = "openssl-1.1.1k-7.el8"
        # Имя — всё до первого дефиса-перед-цифрой
        return base.removesuffix(".nosrc.rpm").rsplit("-", 2)[0]
