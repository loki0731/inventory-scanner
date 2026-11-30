from app.collectors.base import Collector
from app.domain.inventory import CollectionStatus, RawInventory, SoftwareItem


class ApkCollector(Collector):
    name = "linux.apk"
    _QUERY = "cat /lib/apk/db/installed"

    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus:
        output = await connection.run(self._QUERY)
        found = malformed = False
        for record in output.strip().split("\n\n") if output.strip() else []:
            fields = dict(line.split(":", 1) for line in record.splitlines() if ":" in line)
            name, version, arch = (fields.get(key) for key in ("P", "V", "A"))
            if not all((name, version, arch)):
                malformed = True
                continue
            found = True
            upstream, marker, release = version.rpartition("-r")
            inventory.software.append(SoftwareItem(
                name=name, version=version, version_upstream=upstream if marker else version,
                source="apk", source_package=fields.get("o"), package_source=inventory.system.os_vendor,
                architecture=arch,
                evidence={"type": "package_manager", "source": "apk",
                          "version": upstream if marker else version, "release": release if marker else None},
            ))
        if malformed:
            return CollectionStatus.PARTIAL
        return CollectionStatus.SUCCESS if found else CollectionStatus.EMPTY
