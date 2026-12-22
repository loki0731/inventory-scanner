# Kage Inventory

Kage Inventory tracks hardware, operating systems, and installed software on Windows and Linux hosts. It uses WinRM and SSH without requiring an agent on each machine.

[Quick start](#quick-start) · [Assets](#assets-and-scan-history) · [Software inventory](#software-inventory) · [Report Builder](#report-builder) · [CVE Monitor](#cve-monitor) · [Development](#development) · [Documentation](#documentation)

![Dashboard with eight registered assets, seven complete inventories and one partial result](docs/screenshots/dashboard.webp)

*Screenshots show the current frontend in Chromium with simulated API responses. All hostnames and addresses are examples.*

## Quick start

For a new installation, use Docker with Compose and Python 3. The scanner needs access to the hosts you manage over SSH or WinRM.

1. Copy the environment template and generate a credential encryption key.

   ```sh
   cp .env.example .env
   python3 -c 'import base64, secrets; print("CREDENTIAL_ENCRYPTION_KEY=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
   ```

2. Set the generated `CREDENTIAL_ENCRYPTION_KEY` in `.env`. Keep the key available for restarts and database restores. [Security and access](docs/security.md)
3. Start the stack.

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

4. Open [Kage Inventory](http://localhost:3000) and complete the one-time administrator setup.

## Assets and scan history

1. Add the appropriate SSH or WinRM credential in **Credentials**.
2. Open **Assets → Add asset** to register a host. Use projects and tags to organize hosts by team, environment, or location.
3. Run an inventory task and open **Scan Tasks**. Expand the task and the run you want to inspect. Use **Download run log** for the results of that specific run.

![Assets grouped by project with platform, tags, last inventory time and status](docs/screenshots/assets.webp)

When a run shows **Partial success**, check which sources completed before interpreting missing software. Kage retains previously collected information when a source becomes unavailable.

## Equipment profiles

Kage saves an equipment profile only when a full Inventory result contains
structured device data. Host Discovery and manual asset forms cannot create
profiles. The standard Windows and Linux collectors do not yet provide this
section. Assets retains the latest profile and shows up to 50 distinct versions.

## Software inventory

Open **Software Inventory → All installations** to find a product across hosts. Search by name or version, then use **Filters** and **Columns** to narrow the table. **First inventory** tells you when Kage first recorded the installation on that asset. **Last successful inventory** tells you how recently the information was verified.

![All installations with one row selected and the Export selected action visible](docs/screenshots/software-inventory.webp)

Use **Software changes** to review additions, removals, updates, and reappearances. **Software groups** lets you maintain a manual selection or define rules for group membership.

### Choose an export

| What you need | Where to start |
| --- | --- |
| A few specific installations | Check the rows in **All installations** and choose **Export selected**. |
| A report covering every matching row, including later pages | Open **Report Builder** and set the asset scope and filters. |
| A versioned inventory file for CVE Monitor | Open **Software Inventory → CVE Monitor JSON**. |

## Report Builder

1. Choose a **Data source** and **Asset scope**. Apply filters, choose columns, and set the sort order.
2. Under **Document settings**, choose PDF, XLSX, or DOCX. For PDF, you can adjust page orientation and include a title page or summary.
3. Select **Refresh preview** and check the matching row count. Choose **Export PDF** to generate and download the PDF in one step. Previous downloads are available in **Export history**.

![Report Builder showing PDF document settings, a five-column preview and Export PDF](docs/screenshots/report-builder.webp)

**Save a reusable report.** Once the preview is ready, expand **Report templates**, enter a **Template name**, and click **Save template**. Use **Load** to apply the saved settings or **Edit** to revise them.

## CVE Monitor

Choose the current inventory or a saved scan snapshot. Select the assets, check the asset and software counts under **File contents**, then choose **Download JSON**. Import the file into CVE Monitor.

![CVE Monitor JSON export with three assets selected and four software records](docs/screenshots/cve-monitor-export.webp)

The [export contract](docs/cve-monitor-integration.md) covers the API, coverage semantics, and supported scopes. See the [JSON Schema](docs/schemas/inventory-export-1.0.json) and [example export](docs/examples/inventory-export-1.0.json). For automatic snapshot delivery, see [segment workers and data exchange](docs/architecture.md#segment-workers-and-data-exchange).

## Development

The backend uses Python 3.12, FastAPI, SQLAlchemy, and PostgreSQL. The frontend uses Node.js 22, React, TypeScript, and Vite.

```sh
cd backend
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

Set `TEST_DATABASE_URL` to a PostgreSQL test database whose user can create schemas to include the integration tests. See [scan jobs and test setup](docs/architecture.md#scan-jobs).

Run the frontend build from the repository root.

```sh
cd frontend
npm install
npm run build
```

To smoke-test the JSON attachment through Nginx, configure a test `API_TOKEN`, run the Compose stack and invoke the test from the repository root.

```sh
node --env-file=.env --test frontend/tests/export-nginx.test.mjs
```

Set `INVENTORY_TEST_URL` to test an instance at an address other than `http://127.0.0.1:3000`.

## Documentation

| Guide | Contents |
| --- | --- |
| [Architecture](docs/architecture.md) | Scan jobs, collection profiles, segments, workers, and delivery |
| [Software Inventory](docs/software-inventory.md) | Catalog, groups, normalization, change history, and reports |
| [Report Builder](docs/report-builder-phase-2.md) | Report configuration and export |
| [CVE Monitor export contract](docs/cve-monitor-integration.md) | Download scopes, endpoints, JSON fields, and coverage |
| [Importer requirements](docs/cve-monitor-tz.md) | Validation, idempotency, and historical snapshots |
| [Inventory data formats](docs/inventory-schema.md) | Scan snapshots and the versioned export schema |
| [Security and access](docs/security.md) | Credential handling, accounts, roles, and secure deployment |
| [Logging and audit](docs/logging.md) | Technical events, audit, scan diagnostics, and retention |
| [Frontend](frontend/README.md) | Local development, production serving, and routes |
