# Global Software Inventory

Open **Software Inventory** from the main menu. The default scope is **All Assets** across projects. Choose **Vendors**, open **Google**, then use **Installations**, **Assets**, **Products**, or **Versions**. Set additional filters, set column visibility and order, and use **Export**. **Find on all assets** in an asset's software table opens the global view of that product. **Software Changes** shows installation, removal, version changes, reappearance and metadata changes.

## Software groups

Under **Software Groups**, create a static group from catalog products and vendors, or create a dynamic group with rules. A dynamic group matches all or any positive rules and applies exclusions to the result. Manually included products and vendors also participate and are subject to exclusions. Preview shows matching installation, product and asset counts. The group card exposes Overview, Installations, Assets, Products, Versions and Rules. Saving a group does not modify scan observations.

Use **Normalization aliases** to map a current product or publisher name to a canonical value. Matching is exact and case-insensitive. Built-in aliases normalize known Google, Mozilla and Microsoft publisher variants. Chrome Stable, Beta and Dev retain distinct product identities. Manual aliases apply to current results and to the labels in history. Original inventory values remain available. Manually selected group members retain their underlying identities when labels are changed. Version comparisons support dotted numeric versions with up to 16 components. Distribution-specific, prerelease and free-form versions support exact and text matching. Results with those formats follow numeric versions when sorting by release.

## Reports

In **Export**, choose Excel, Word or PDF, an export scope, the primary table and ordered columns. Add tables for installations, assets, products or versions as needed. The default scope includes all filtered records across pages and projects. Check individual rows or pages and choose **Selected records** for a narrower report. The query and report use the same SQL filters. Excel uses a Summary sheet followed by the selected tables. Word and PDF use the same sections and repeat column headers on subsequent pages. The existing report size limit also applies to registry exports. Report rows are read in batches and documents are rendered in the existing synchronous pipeline.

For inventory interchange, open **CVE Monitor JSON** from the Software Inventory header. This download uses the [versioned inventory contract](cve-monitor-integration.md) and offers current inventory or a saved snapshot.

## Data lifecycle

Alembic revision `0017_software_registry` creates `software_registry_installations`, `software_registry_changes`, `software_registry_groups` and `software_registry_aliases`. It replays existing inventory snapshots in bounded batches to initialize the installation index and change history. The source observations, asset cards, snapshots, existing change history and earlier export endpoints are retained. The projection uses the database asset ID so overlapping addresses in different segments remain independent. Project and asset-group filters read existing project and tag assignments. A host created as a discovery candidate is excluded until promoted.

A new snapshot updates the projection in the inventory transaction. Repeated observations retain First Seen and update Last Seen. A failed, unavailable or partial source leaves its previous data visible. An absence is confirmed only when all previously contributing sources provide complete coverage. A version change is recorded when a single removed version and a single new version of the same product and architecture can be paired. Parallel releases retain their own observations. Last Successful Inventory is the latest detection confirmed by a complete contributing source. Freshness follows observation status and the asset scan interval. Asset deletion cascades to its registry records according to the existing deletion policy.

## API

The interactive OpenAPI specification is available at `/docs`.

| Endpoint under `/api/v1` | Purpose |
| --- | --- |
| `POST /software/query` | Shared query for installations, assets, products, vendors, versions and changes. Supports rule arrays, search, product/vendor/group/asset scope, sorting and pagination. |
| `GET /software/installations`, `/products`, `/vendors`, `/changes` | Read common views with query parameters. |
| `GET /software/products/{id}`, `/products/{id}/assets` | Read a product and matching assets. |
| `GET /software/vendors/{id}`, `/vendors/{id}/installations` | Read a vendor and matching installations. |
| `GET /software/assets/{id}/links` | Resolve products and group membership from the asset card. |
| `GET /software/statistics` | Workspace-wide registry counts. |
| `GET, POST /software/groups`, `GET, PATCH, DELETE /software/groups/{id}` | List, create, read, edit or remove groups. |
| `POST /software/groups/preview`, `POST /software/groups/{id}/copy` | Test a definition or copy it under a new name. |
| `GET /software/groups/{id}/installations`, `/groups/{id}/assets` | Read group installations or unique assets. |
| `GET, PUT, DELETE /software/aliases` | Read and maintain exact name mappings. |
| `POST /exports/inventory/software/registry` | Download XLSX, DOCX or PDF using the shared query and selected report sections. |

Read operations require `inventory:read`. Group and alias mutations also require `assets:manage`. Report downloads also require `exports:read`. The current access model grants permissions at workspace level. Assets with different projects can therefore be queried together by a user permitted to read inventory.

## Upgrade and verification

```sh
docker compose up -d --build
docker compose ps
docker compose exec backend alembic current
```

The backend entrypoint applies `alembic upgrade head` during startup. For a manually managed backend run `alembic upgrade head` from the backend directory before starting the API. PostgreSQL integration tests use a separate schema and require `TEST_DATABASE_URL` for a test database.

```sh
cd backend
TEST_DATABASE_URL=postgresql+asyncpg://user:password@localhost/test python -m pytest -q
```

## Report Builder

Open **Report Builder** from the main menu or pass the current filters and selected assets from **Assets**. Choose a data source, asset scope, table layout, and columns. Filters apply independently of the columns shown. Preview pages contain 25 rows in the interface. Downloads use the full result.

Use **Matching software only** to keep installations that satisfy the filter. **All software on matching assets** first identifies matching hosts, then includes their other installations. An installation-level **Not equals** condition filters individual rows. **Asset lacks matching software** requires current, complete coverage of the relevant sources on the whole asset.

A matrix displays every observed version. Stale observations are marked. An empty cell reports confirmed absence only when a fresh complete inventory verified all known applicable package sources. Otherwise it reports **Unknown**. Matrix reports support up to 24 products. Save reusable templates on the server or import older column templates from the browser.

Hardware and network fields come from retained snapshots. Available fields depend on the collectors and layout. Dotted numeric versions support release ordering and range comparisons. Other version formats support exact and text matching. The report download inherits the configured inventory export size limit.

The authenticated endpoints under `/api/v1/exports/reports` expose field metadata, paginated lookup options, preview, and download. Preview and download accept the same versioned report configuration. Both require inventory read access and export access.

See [Report Builder Phase 2](report-builder-phase-2.md) for export history, retention, access rules, workload measurements and upgrade commands.
