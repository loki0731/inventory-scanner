# Inventory data formats

Kage Inventory stores a scan snapshot with scanner and scan metadata, asset identity and operating system, system and network information, software, updates, and coverage for the sources read during the scan. A snapshot can preserve previous observations when a later collection cannot verify a source.

A full inventory scan records local and domain accounts in the optional `users` section. Each item includes a username and an `account_type` of `local` or `domain`. Windows records a SID and the enabled state when available. It discovers domain accounts from user profiles present on the host. Linux records UID, primary GID, and login shell. It queries configured directory services through NSS and looks up active session users when directory enumeration is disabled. The per-host list reflects account visibility through these sources.

Open **Assets → select a host → Users** to view the list, account types, and collection time. An incomplete collection can retain previously discovered accounts. Existing snapshots with a `local_users` section are presented as local accounts. The per-asset JSON export includes the `users` section.

Raw software identity combines the normalized name, source, architecture, and ecosystem. The publisher comes from inventory evidence. The [global software registry](software-inventory.md) consolidates these observations for product, vendor, and installation views.

The separate [CVE Monitor download](cve-monitor-integration.md) has its own versioned [JSON Schema](schemas/inventory-export-1.0.json). Additive schema changes must remain compatible with existing consumers. Breaking contract changes require a new major version.
