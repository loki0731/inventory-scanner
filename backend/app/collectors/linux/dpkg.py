from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, SoftwareItem


class DpkgCollector(Collector):
    """Read native installed package metadata and retain distribution revisions."""

    name = "linux.dpkg"

    _QUERY = (
        "dpkg-query -W "
        "-f='${db:Status-Status}\\t${Package}\\t${Version}\\t${Architecture}\\t${source:Package}\\t${source:Version}\\n'"
    )

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        out = await connection.run(self._QUERY)
        os_id = inventory.system.os_vendor

        found = False
        malformed = False
        for line in filter(str.strip, out.splitlines()):
            parts = line.split("\t")
            if len(parts) != 6:
                malformed = True
                continue
            state, pkg_name, version, arch, source_pkg, source_version = parts
            if state not in {"installed", "triggers-awaited", "triggers-pending"}:
                if state not in {"not-installed", "config-files"}:
                    malformed = True
                continue

            if not pkg_name or not version or not arch:
                malformed = True
                continue
            found = True
            epoch, separator, remainder = version.partition(":")
            if not separator:
                epoch, remainder = None, version
            upstream, separator, release = remainder.rpartition("-")
            upstream = upstream if separator else remainder

            inventory.software.append(SoftwareItem(
                name=pkg_name,
                version=version,
                version_upstream=upstream,
                source="dpkg",
                source_package=source_pkg or pkg_name,
                package_source=os_id,
                ecosystem="system",
                architecture=arch,
                evidence={
                    "type": "package_manager",
                    "source": "dpkg", "status": state,
                    "source_package": source_pkg or None,
                    "source_version": source_version or None,
                    "epoch": epoch, "version": upstream, "release": release or None,
                },
            ))

        if malformed:
            return CollectionStatus.PARTIAL
        return CollectionStatus.SUCCESS if found else CollectionStatus.EMPTY
