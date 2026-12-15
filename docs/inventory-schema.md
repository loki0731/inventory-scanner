# Inventory data formats

Kage Inventory stores a scan snapshot with scanner and scan metadata, asset identity and operating system, system and network information, software, updates, and coverage for the sources read during the scan. A snapshot can preserve previous observations when a later collection cannot verify a source.

Raw software identity combines the normalized name, source, architecture, and ecosystem. The publisher comes from inventory evidence. The [global software registry](software-inventory.md) consolidates these observations for product, vendor, and installation views.

The separate [CVE Monitor download](cve-monitor-integration.md) has its own versioned [JSON Schema](schemas/inventory-export-1.0.json). Additive schema changes must remain compatible with existing consumers. Breaking contract changes require a new major version.
