# Report Builder Phase 2

Open **Report Builder** directly or start with the selection in **Assets** or **Software Inventory**. The report still uses the existing field registry, SQL engine, document renderers and workspace permission model.

## Audit and implementation status

| Requirement | Status | Result |
| --- | --- | --- |
| Field registry, SQL engine, filters, aggregation and preview | Implemented | Seven existing sources remain available. PostgreSQL applies scope, conditions, sorting, aggregation and preview pagination. Preview and exports use the same dataset engine. |
| Server templates and browser import | Implemented | PostgreSQL stores the complete versioned configuration. Create, edit, copy, delete, load and share templates. Import is explicit and idempotent per owner and configuration. Old matrix column templates can be loaded as drafts. Select matrix products before exporting. |
| Dataset cardinality and aggregation | Implemented | Installations join on internal asset IDs. Network interfaces expand only in the network layout. The asset software summary keeps product, version, architecture and sources together. |
| Software relationships, filters and freshness | Implemented | Installation exclusions filter individual observations. Asset absence requires a current complete inventory and complete coverage of all known applicable package sources. Incomplete, stale, and unverifiable evidence produces Unknown for absence. Matrix cells expose stale observations. |
| Excel, Word and PDF selection | Implemented | Each job reads its rows and statistics in one repeatable-read transaction. Every format receives the full result in the selected order. A report run again reads current data. |
| Document settings | Implemented | The builder exposes format-specific controls. Excel supports widths, wrap, filters, freeze and typed cells. Word and PDF support paper size, orientation, page numbers, repeated headers and optional title pages. Wide print tables continue on new pages in column order. |
| Large reports and progress | Implemented | A PostgreSQL-backed worker processes one queued report at a time. XLSX uses disk spooling and a write-only workbook. The history shows Pending, Processing, Completed, Failed and Cancelled. |
| Export history, repeat and retention | Implemented | History retains configuration, actor, timestamps, row and asset totals, file size and duration. Owners can download, delete a file or run the same configuration again. Files expire after 24 hours. |
| Security and access | Implemented at workspace level | Inventory and export grants are required. Shared template publication requires access management, private templates and report files are owner-scoped. The application has no project-level data grants. IDs, operators and query limits are validated server-side. Spreadsheet cells are emitted as text when the field contains text. |
| UI workflow | Implemented | Searchable field categories, ordered columns, quick filters, background progress, export warnings and history use the existing components and layout. |
| Load verification | Partial | PostgreSQL was measured with 10,000 assets, 1,000,000 installations, ten projects, three interfaces per asset and four concurrent scan-record writers. Full Word and PDF exports exceed their document limit. Full remote scan throughput was outside this fixture. |

## API

All endpoints below are relative to `/api/v1/exports/reports`.

| Endpoint | Purpose |
| --- | --- |
| `GET /fields`, `GET /options/{kind}` | Read registry metadata and lookup values. The lookup also accepts selected `value` IDs for restored templates. |
| `POST /preview`, `POST /download` | Preview a page or generate a complete document directly using the existing request contract. Direct downloads keep history metadata. |
| `GET, POST /templates` | List accessible templates or save a new one. |
| `GET, PUT, DELETE /templates/{id}` | Read, replace or delete a template subject to its access policy. |
| `POST /templates/{id}/copy`, `POST /templates/import` | Make a personal copy or import a legacy definition without duplicates. |
| `GET, POST /exports`, `GET /exports/{id}` | List export history, enqueue a report or read its status and stored configuration. |
| `POST /exports/{id}/repeat`, `POST /exports/{id}/cancel` | Run against current inventory or cancel an active job. |
| `GET, DELETE /exports/{id}/file` | Download or delete a completed artifact. Deleting a file preserves job history. |

## Limits and operations

- Excel supports up to 1,048,576 physical rows per sheet, including headings, and up to 32,767 UTF-16 code units per cell. Use a narrower report when these bounds or the configured byte limit are reached.
- Word and PDF support up to 25,000 report rows, 250,000 cells and 60 selected columns, including row numbers and matrix columns. The print generators use the existing formatting and continue wide tables in consecutive column groups. The underlying document libraries retain their table objects in memory.
- Cancellation discards the result of a renderer already in progress. Native rendering may continue until that call returns. Database preparation checks the job state between progress updates.
- The worker purges expired file contents while preserving export metadata. Shared users can copy a shared template into their personal workspace. When a regular account is deleted, its report records follow the owner foreign-key cascade.
- A missing or unverified collector can leave software absence unknown even if other software was collected successfully. The registry cannot infer coverage of unscanned portable paths.
- The independent runs for each format read their own database snapshots. Identical configurations yield identical results when the database state is unchanged.
- Query execution has a 90-second statement timeout. Reports validate the field registry, filter depth of eight and a maximum of 120 filter nodes.

## Upgrade

Revision `0018_report_workspace` creates `report_templates`, `report_exports`, `report_artifacts` and an index for finding the latest inventory snapshot by asset. Existing inventory records remain intact. The backend applies migrations on startup.

```sh
docker compose build backend frontend
docker compose up -d --wait backend frontend
docker compose exec backend alembic current
```

For a manually managed backend run `alembic upgrade head` from the backend directory before starting the API. In the browser, open **Report templates → Import browser templates** once from the browser that contains the previous local templates.

## Load measurements

PostgreSQL 16.4 ran against disposable synthetic data. The aggregate statistics and first 25 rows took 4.128 s on the full inventory. The SQL plan for the 25-row unfiltered query took about 543 ms. PostgreSQL chose a parallel sequential scan and an external sort for the broadly scoped query. The Google row query took 207 ms. A preview scoped to three assets took 25 ms end to end and used the asset primary key and latest-snapshot index. The app issued a fixed number of SQL statements, independent of preview page row count.

The one-million-row XLSX completed in 90.636 s. Its file size was 9,154,855 bytes and peak renderer process RSS was 101,328 KiB. On the same database, 200-row Word and PDF reports took 0.233 s and 0.167 s, respectively. These measurements include data selection and document generation in the benchmark process. The RSS values exclude PostgreSQL and the operating system file cache.

## Verification

The full PostgreSQL 16.4 integration suite passed 74 tests. It exercises overlapping asset addresses, multiple network interfaces, nested conditions, complete versus partial software coverage, template ownership and sharing, idempotent imports, export replay and artifact access. It also checks spreadsheet cell types, formula protection, document settings and existing export routes.

In Chromium, the builder saved and imported a template and downloaded XLSX, DOCX and PDF. All three documents contained all 82 test assets from the paginated report. A separate 24-column test verified 1,559 cell values and long Cyrillic text across the generated portrait PDF and the landscape DOCX rendered in LibreOffice. The visual check covered table width, repeated headings, and page numbers.
