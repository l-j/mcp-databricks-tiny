# Databricks Tiny MCP Server

MCP Databricks Tiny is a small, local-first MCP server that helps you connect Codex and other MCP-aware AI tools to Azure Databricks SQL Warehouses with a safer, simpler setup. Built for practical local development, it provides controlled schema discovery and read-only SQL access for inspecting catalogs, schemas, and tables, with guardrails like row caps, identifier validation, environment-based configuration, optional whitelists, and a warmup path for cold warehouses.

This project is built for developers who want a simple, practical bridge between AI coding agents and Azure Databricks SQL Warehouses. It keeps the workflow simple for local development while focusing on the features that matter most: safe read-only querying, schema and table inspection, configurable guardrails, lightweight setup, and fast diagnostics when a warehouse is cold or configuration is incomplete.

## Features

* Local-first MCP server over **stdio** for Codex and other MCP-aware tools
* Azure Databricks SQL Warehouse connectivity via **databricks-sql-connector**
* **Token auth (legacy PAT/OAuth)** or **Databricks unified authentication** (e.g. `databricks auth login` CLI profiles) with automatic token refresh
* Safe, **read-only SQL execution** with prefix checks and blocked write/admin keywords
* Schema exploration tools for namespaces, schemas, tables, and table descriptions
* Configurable row caps for controlled previews and query results
* Identifier validation to reduce injection risk in lookup-style tools
* Optional catalog and schema whitelists to narrow accessible data
* Repo-local `.env` configuration with lightweight smoke tests
* `healthcheck()` and `warmup()` helpers for startup diagnostics and cold warehouses

## What this is NOT

* Not a full Databricks admin tool
* Not a replacement for Databricks permissions or governance
* Does not manage jobs, clusters, permissions, or writes
* Does not implement OAuth flows internally (delegates to the Databricks unified authentication)

## Repo URL

View project and clone from Github here -
https://github.com/compkick/mcp-databricks-tiny

## Requirements

* **Python 3.11+**
* Developed against Python 3.14.2
* Windows (tested), macOS/Linux should also work
* Access to an **Azure Databricks SQL Warehouse**
* Codex (or other MCP-aware AI coding agent) with MCP support enabled

## Quickstart

From the repo root in PowerShell:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
python test_server.py --no-probe
```

If you want to run the pytest suite too:

```powershell
pip install -r requirements-dev.txt
pytest
```

## Environment variables (Databricks)

The server loads a repo-local `.env` file automatically via `python-dotenv`.

Create a local `.env` file in the project root by copying `.env.example`.
That file is ignored by Git.

### Token-based auth

| Variable                     | Description                                   |
| ---------------------------- | --------------------------------------------- |
| `DATABRICKS_SERVER_HOSTNAME` | e.g. `adb-123456789012.3.azuredatabricks.net` |
| `DATABRICKS_HTTP_PATH`       | e.g. `/sql/1.0/warehouses/<warehouse-id>`     |
| `DATABRICKS_TOKEN`           | PAT (legacy) **or** OAuth access token        |

### Databricks unified authentication

When `DATABRICKS_TOKEN` is not set, the server uses Databricks unified authentication,
so a `databricks auth login` profile works with no token in `.env`, and tokens are refreshed automatically by the SDK/CLI.

| Variable                     | Description                                              |
| ---------------------------- | -------------------------------------------------------- |
| `DATABRICKS_CONFIG_PROFILE`  | The profile from `~/.databrickscfg` (optional) |
| `DATABRICKS_SERVER_HOSTNAME` | e.g. `adb-123456789012.3.azuredatabricks.net` (optional), `host` from the profile is used if unset |
| `DATABRICKS_AUTH_TYPE`       | e.g. `databricks-cli` or `azure-cli` (optional), `auth_type` from the profile is used if unset          |
| `DATABRICKS_HTTP_PATH`       | e.g. `/sql/1.0/warehouses/<warehouse-id>` (optional), `DATABRICKS_WAREHOUSE_ID` is used if unset |
| `DATABRICKS_WAREHOUSE_ID`    | e.g. `<warehouse-id>` (optional), `warehouse_id` from the profile is used if unset |

The SQL warehouse is resolved in this order of precedence; at least one must be set:

1. `DATABRICKS_HTTP_PATH`
2. `DATABRICKS_WAREHOUSE_ID`, used only if `DATABRICKS_HTTP_PATH` is unset
3. `warehouse_id` from the profile, used only if both of the above are unset

`DATABRICKS_WAREHOUSE_ID` and the profile's `warehouse_id` are supported by the
[Databricks SDK for Python](https://github.com/databricks/databricks-sdk-py/blob/main/databricks/sdk/config.py)
but are not documented by Databricks in the
[unified authentication fields reference](https://learn.microsoft.com/azure/databricks/dev-tools/auth/env-vars).

Tokens are refreshed automatically by the SDK/CLI.

### Optional guardrails

| Variable               | Purpose                              |
| ---------------------- | ------------------------------------ |
| `DBX_ALLOWED_CATALOGS` | Comma-separated list (Unity Catalog) |
| `DBX_ALLOWED_SCHEMAS`  | Comma-separated list                 |
| `DBX_DEFAULT_MAX_ROWS` | Default row cap (default: 1000)      |
| `DBX_HARD_MAX_ROWS`    | Absolute row cap (default: 5000)     |

### Example `.env` setups

#### Token-based authentication

```env
DATABRICKS_SERVER_HOSTNAME=adb-xxx.azuredatabricks.net
DATABRICKS_HTTP_PATH=/sql/1.0/warehouses/abc123
DATABRICKS_TOKEN=your-token-here
```

#### Profile-based authentication

```env
DATABRICKS_CONFIG_PROFILE=my-profile
```

`~/.databrickscfg`:

```ini
[my-profile]
host         = https://adb-<host>.azuredatabricks.net
auth_type    = databricks-cli
warehouse_id = <warehouse-id>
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

Common examples:

```powershell
python test_server.py --no-probe
python test_server.py --discover-namespace
python test_server.py --discover-namespace --no-probe
```

Sample output shape:

```text
=== ping ===
{
  "status": "ok",
  "server": "databricks-tiny",
  "time": 1774630268
}
=== healthcheck ===
{
  "auth_mode": "token",
  "env": {
    "DATABRICKS_SERVER_HOSTNAME": true,
    "DATABRICKS_HTTP_PATH": true,
    "DATABRICKS_WAREHOUSE_ID": false,
    "DATABRICKS_TOKEN": true,
    "DATABRICKS_CONFIG_PROFILE": false
  },
  "config_warnings": [],
  "warmup": {
    "in_flight": false,
    "last_ok": null,
    "last_error": null
  }
}
```

`auth_mode` is `token` when `DATABRICKS_TOKEN` is set, otherwise `sdk` (Databricks SDK unified auth).

`--discover-namespace` verifies the MCP tool can connect and inspect the Databricks namespace. `--no-probe` only checks local config/env loading without opening a live Databricks session.

## Pytest

Run the automated unit tests from the repo root:

```powershell
pytest
pytest -q
pytest tests\test_databricks_mcp_server.py
```

These tests cover the local safety and configuration logic without requiring a live Databricks connection.

## Running the server manually (optional)

```powershell
python databricks_mcp_server.py
```

You should see no output -- MCP communicates over stdio.

## Codex MCP configuration

Add this to your Codex config file:

**Location**

```
~/.codex/config.toml
```

**Entry**

```toml
[mcp_servers.databricks_tiny]
command = 'PROJECT_DIR\mcp-databricks-tiny\.venv\Scripts\python.exe'
args = ['PROJECT_DIR\mcp-databricks-tiny\databricks_mcp_server.py']
```

Replace `PROJECT_DIR` with the full path to the parent folder where this repo lives on your machine. For example, if the repo is in `C:\Dev\Projects`, the paths above should point to `C:\Dev\Projects\mcp-databricks-tiny\...`.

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

## Testing without Databricks access

You can test the MCP wiring immediately:

* `ping()` should succeed
* `discover_namespace()` should fail with a friendly "missing env var" error

This confirms:

* MCP server is loading
* Codex can talk to it
* Errors are clean and non-destructive

## Authentication notes

* With `DATABRICKS_TOKEN` set, the server accepts **any Databricks bearer token**:

  * a **Personal Access Token (PAT)**, which Databricks now labels as legacy
  * an **OAuth access token** (service principal)
* Static tokens are not refreshed by the server
* Without `DATABRICKS_TOKEN`, the server uses **Databricks SDK unified auth** (e.g. a `databricks-cli` or `azure-cli` profile), which refreshes tokens automatically
* When running as an MCP server, child processes (such as the Databricks CLI used for auth) get a detached stdin so they do not hang on the MCP stdio pipe on Windows

## Security model

This server is designed to reduce risk, not eliminate it completely.

* `run_query_readonly()` and `run_query_preview()` only accept statements that begin with read-only keywords and reject a blocklist of write/admin keywords.
* `list_schemas()`, `list_tables()`, and `describe_table()` now only accept simple identifier inputs, not arbitrary SQL fragments.
* Row caps are enforced on fetch size, with configurable default and hard limits.
* Optional catalog and schema allowlists can narrow what the tools are allowed to inspect.
* This is still a direct Databricks client using your credentials. It does not sandbox Databricks itself, replace Databricks permissions, or provide complete SQL parsing guarantees.

Use a least-privilege token and keep the allowed catalogs/schemas narrow if you plan to share this setup.

## Why this exists (design rationale)

* Safer than generic Databricks MCP servers
* Smaller blast radius
* Predictable outputs
* Easy to reason about
* Matches execution-focused DevOps workflows
* Can be extended later (export to JSONL / Parquet)

## Changelog

This project uses semantic versioning. `0.1.1` is the current public release.

### Unreleased

* Databricks CLI / SDK unified auth fallback when `DATABRICKS_TOKEN` is unset (`DATABRICKS_CONFIG_PROFILE`, `DATABRICKS_AUTH_TYPE`)
* SQL warehouse fallback in unified auth mode: `DATABRICKS_HTTP_PATH`, then `DATABRICKS_WAREHOUSE_ID`, then the profile's `warehouse_id`
* `healthcheck()` reports `auth_mode` and `DATABRICKS_CONFIG_PROFILE` / `DATABRICKS_WAREHOUSE_ID` presence
* Fix stdio hangs on Windows by giving child processes a `DEVNULL` stdin
* Import `databricks.sql.client` at startup to avoid first-call timeouts
* New dependency: `databricks-sdk`
* Tests for token vs SDK connection paths

### 0.1.1

Documentation-focused update for the Databricks Tiny MCP Server.

Included in this release:

* README documentation refinements for public-facing usage and setup guidance
* License URL correction in the README
* Changelog, highlights, features, and Codex MCP configuration wording improvements

### 0.1.0

First public release of the Databricks Tiny MCP Server.

Included in this release:

* Core MCP tools for `ping`, `discover_namespace`, `list_schemas`, `list_tables`, `describe_table`, `run_query_preview`, and `run_query_readonly`
* Read-only SQL enforcement with row caps and optional catalog/schema allowlists
* `warmup()` and `healthcheck()` helpers for cold warehouses and startup diagnostics
* Local `.env` loading via `python-dotenv` and a matching `.env.example`
* Smoke test script via `python test_server.py`
* Pytest coverage for local safety and configuration logic
* README cleanup for public usage, setup, and Codex MCP configuration
* MIT licensing and versioned dependency ranges in `requirements.txt`
* Identifier validation hardening for schema/table lookup tools

## Future roadmap

* `export_query_jsonl(sql, path)`
* `export_query_parquet(sql, path)`
* Python package artifacts (`pyproject.toml`, wheel, source distribution)
* Structured logging
* Containerization (Docker)

## License / usage

Released under the MIT License. See [LICENSE](/LICENSE).

## Support / Questions

View project page here - 
[https://computerkick.com/mcp-databricks-tiny](https://computerkick.com/mcp-databricks-tiny)
