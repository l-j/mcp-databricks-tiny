# Databricks Tiny MCP Server

A **tiny, read-only MCP server** for local development that lets Codex (or other MCP-aware AI coding agent) safely browse and query **Azure Databricks (SQL Warehouse)**.

This server is intentionally minimal:

* MCP over **stdio**
* Uses **databricks-sql-connector**
* **Read-only enforcement** (blocks DDL/DML)
* Row caps
* Optional catalog/schema allowlists
* Designed for **developer use**, not client delivery

## What this is for

* Local development while building AI / ML pipelines
* Exploring Databricks schemas and tables
* Running **safe, read-only SQL queries**
* Pulling sample data for downstream scripts (training, validation, etc.)
* Avoiding accidental destructive queries from LLMs

## What this is NOT

* Not a full Databricks admin tool
* Not intended for production or client environments
* Does not manage jobs, clusters, permissions, or writes
* Does not implement OAuth flows internally

## Requirements

* **Python 3.11+**
* Developed against Python 3.14.2
* Windows (tested), macOS/Linux should also work
* Access to an **Azure Databricks SQL Warehouse**
* Codex (or other MCP-aware AI coding agent) with MCP support enabled

## Python environment setup

Navigate to the project folder in Powershell

### 1) Create a virtual environment

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2) Install or upgrade pip

```powershell
python -m pip install --upgrade pip
```

### 3) Install dependencies

```powershell
pip install -r requirements.txt
```

---

## Environment variables (Databricks)

The server loads a repo-local `.env` file automatically via `python-dotenv`.

Create a local `.env` file in the project root by copying `.env.example`.
That file is ignored by Git.

Required variables:

| Variable                     | Description                                   |
| ---------------------------- | --------------------------------------------- |
| `DATABRICKS_SERVER_HOSTNAME` | e.g. `adb-123456789012.3.azuredatabricks.net` |
| `DATABRICKS_HTTP_PATH`       | e.g. `/sql/1.0/warehouses/<warehouse-id>`     |
| `DATABRICKS_TOKEN`           | PAT **or** OAuth access token                 |

Optional guardrails:

| Variable               | Purpose                              |
| ---------------------- | ------------------------------------ |
| `DBX_ALLOWED_CATALOGS` | Comma-separated list (Unity Catalog) |
| `DBX_ALLOWED_SCHEMAS`  | Comma-separated list                 |
| `DBX_DEFAULT_MAX_ROWS` | Default row cap (default: 1000)      |
| `DBX_HARD_MAX_ROWS`    | Absolute row cap (default: 5000)     |

Example `.env`:

```env
DATABRICKS_SERVER_HOSTNAME=adb-xxx.azuredatabricks.net
DATABRICKS_HTTP_PATH=/sql/1.0/warehouses/abc123
DATABRICKS_TOKEN=your-token-here
```

## MCP tools exposed

| Tool                                | Description                              |
| ----------------------------------- | ---------------------------------------- |
| `ping()`                            | Sanity check                             |
| `healthcheck(probe?)`               | Env readiness + optional probe           |
| `warmup()`                          | Warm SQL warehouse in the background     |
| `discover_namespace()`              | Detect Unity Catalog vs legacy metastore |
| `list_schemas(catalog?)`            | List schemas                             |
| `list_tables(namespace, schema)`    | List tables                              |
| `describe_table(full_name)`         | Describe table columns                   |
| `run_query_preview(sql, max_rows?)` | Read-only query preview                  |
| `run_query_readonly(sql, max_rows)` | Read-only SQL query with guardrails      |

### Read-only enforcement

* Only allows queries starting with:

  * `SELECT`, `WITH`, `SHOW`, `DESCRIBE`, `EXPLAIN`
* Blocks keywords like:

  * `DROP`, `DELETE`, `INSERT`, `UPDATE`, `MERGE`, `ALTER`, `GRANT`, etc.
* Hard row caps enforced via `fetchmany`

---

## Smoke test

Run a quick Python-level smoke test from the repo root:

```powershell
python test_server.py
```

Optional:

```powershell
python test_server.py --discover-namespace
python test_server.py --no-probe
```

`--discover-namespace` verifies the MCP tool can connect and inspect the Databricks namespace.
`--no-probe` only checks local config/env loading without opening a live Databricks session.
## Running the server manually (optional)

```powershell
python databricks_mcp_server.py
```

You should see no output -- MCP communicates over stdio.

---

## Codex MCP configuration

Add this to your Codex config file:

**Location**

```
~/.codex/config.toml
```

**Entry**

```toml
[mcp_servers.databricks_tiny]
command = "C:\Dev\Projects\mcp-databricks-tiny\.venv\Scripts\python.exe"
args = ["C:\Dev\Projects\mcp-databricks-tiny\databricks_mcp_server.py"]
```

The Databricks connection values live in the MCP server repo's local `.env` file,
not in Codex `config.toml`.

If you prefer the system Python, change `command` back to `python` and ensure the
dependencies are installed globally.

Restart Codex after editing.

## Warming up the SQL warehouse

Cold starts can take longer than the MCP tool timeout. You have two options:

* Call `warmup()` first to trigger a background connection, then run your query.
* Warm it manually in DBeaver by running `SELECT 1` in the same warehouse.

Once the warehouse is running, `discover_namespace()` and `list_schemas()` should respond quickly.

---

## Testing without Databricks access

You can test the MCP wiring immediately:

* `ping()` should succeed
* `discover_namespace()` should fail with a friendly "missing env var" error

This confirms:

* MCP server is loading
* Codex can talk to it
* Errors are clean and non-destructive

---

## Authentication notes

* This server accepts **any Databricks bearer token**
* That can be:

  * a **Personal Access Token (PAT)**
  * an **OAuth access token** (service principal)
* Token refresh is intentionally out of scope for this dev tool

---

## Why this exists (design rationale)

* Safer than generic Databricks MCP servers
* Smaller blast radius
* Predictable outputs
* Easy to reason about
* Matches execution-focused DevOps workflows
* Can be extended later (export to JSONL / Parquet)

---

## Future extensions (optional)

* `export_query_jsonl(sql, path)`
* `export_query_parquet(sql, path)`
* Structured logging
* Containerization (Docker)
* OAuth token refresh helper

---

## License / usage

Internal developer tool.
Not intended for redistribution or client delivery without review.



