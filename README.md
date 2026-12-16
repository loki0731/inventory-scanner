# Kage Inventory

**Agentless, credentialed inventory for Windows and Linux.**

Kage Inventory collects software, operating system, and hardware data over SSH and WinRM. Schedule scans, verify collection coverage, track software changes, and export the inventory for reporting or import into CVE Monitor.

[Quick start](#quick-start) · [Software inventory](#software-inventory) · [CVE Monitor](#cve-monitor) · [Development](#development) · [Documentation](#documentation)

![Kage Inventory dashboard showing coverage, recent scans, and registered assets](docs/screenshots/dashboard.webp)

*The screenshots use demonstration data from an isolated Kage Inventory instance.*

## What you can do

| Workflow | Capabilities |
| --- | --- |
| Collect inventory | Scan Linux over SSH and Windows over WinRM. Use on-demand and scheduled tasks, credentialed discovery, and connection checks. |
| Verify coverage | Inspect collector and connection results. Keep the last known inventory when a host or source becomes unavailable. |
| Find software | Search installations across projects. Browse by product, vendor, version, or asset. Create static and rule-based software groups. |
| Track changes | Review new, removed, reappeared, and updated installations with their discovery time and source. |
| Export | Build XLSX, DOCX, and PDF reports from the complete filtered result. Download versioned JSON for CVE Monitor. |

## Quick start

**Prerequisites** Docker with Compose, Python 3 for generating an encryption key, and connectivity from the scanner to the SSH or WinRM services you intend to inventory.

1. Copy the environment template and generate an encryption key.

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

4. Open [Kage Inventory](http://localhost:3000) and complete the one-time administrator setup. In **Credentials**, add an SSH password, SSH private key, or WinRM password as appropriate. Register a host in **Assets** and run a scan. Follow its progress in **Scan Tasks** and review the result in **Inventory**.

Compose starts PostgreSQL, the FastAPI backend, and the React frontend served by Nginx. The backend applies Alembic migrations during startup. PostgreSQL uses a named data volume.

| Endpoint | Local URL |
| --- | --- |
| Web application | <http://localhost:3000> |
| OpenAPI UI | <http://localhost:8000/docs> |
| API health | <http://localhost:8000/health> |
| Database readiness | <http://localhost:8000/ready> |

## Software inventory

Open **Software Inventory → Vendors** and choose a publisher to see its installations across all accessible projects. Narrow the results with filters or switch to assets, products, or versions. Use **Software Groups** to save manual selections or rules. **Export** downloads filtered or selected rows with the columns and report sections you choose.

![Software Inventory showing installed software, vendor, version, source, and asset](docs/screenshots/software-inventory.webp)

From an asset's software table, **Find on all assets** opens the same product in the global registry. [Software Inventory guide](docs/software-inventory.md)

## CVE Monitor

Open **Software Inventory → CVE Monitor JSON**, choose current inventory or a saved scan snapshot, then select **Download JSON**. Import the file into CVE Monitor. The download includes versioned software observations, operating system details, coverage, and scan metadata.

![CVE Monitor JSON export showing selected assets and a file preview](docs/screenshots/cve-monitor-export.webp)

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
| [CVE Monitor export contract](docs/cve-monitor-integration.md) | Download scopes, endpoints, JSON fields, and coverage |
| [Importer requirements](docs/cve-monitor-tz.md) | Validation, idempotency, and historical snapshots |
| [Inventory data formats](docs/inventory-schema.md) | Scan snapshots and the versioned export schema |
| [Security and access](docs/security.md) | Credential handling, accounts, roles, and secure deployment |
| [Logging and audit](docs/logging.md) | Technical events, audit, scan diagnostics, and retention |
| [Frontend](frontend/README.md) | Local development, production serving, and routes |
