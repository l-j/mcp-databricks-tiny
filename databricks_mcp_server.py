"""
databricks_mcp_server.py
Tiny MCP server for Databricks (Azure Databricks) over stdio.

Env vars (when you get access):
  DATABRICKS_SERVER_HOSTNAME   e.g. adb-1234567890123456.7.azuredatabricks.net
  DATABRICKS_HTTP_PATH         e.g. /sql/1.0/warehouses/<warehouse-id>
  DATABRICKS_TOKEN             PAT or OAuth access token (optional, see below)

When DATABRICKS_TOKEN is not set, Databricks SDK unified auth is used instead,
e.g. a databricks CLI profile from ~/.databrickscfg (auth_type = databricks-cli):
  DATABRICKS_CONFIG_PROFILE    profile name; its host is used if hostname is unset
  DATABRICKS_AUTH_TYPE         optional, e.g. databricks-cli or azure-cli
  DATABRICKS_WAREHOUSE_ID      used if DATABRICKS_HTTP_PATH is unset; falls back to
                               the profile's warehouse_id

Optional guardrails:
  DBX_ALLOWED_CATALOGS         comma-separated (Unity Catalog) e.g. main,prod
  DBX_ALLOWED_SCHEMAS          comma-separated e.g. gold,analytics
  DBX_DEFAULT_MAX_ROWS         default row cap (int) e.g. 1000
  DBX_HARD_MAX_ROWS            hard row cap (int) e.g. 5000
"""

from __future__ import annotations

import configparser
import functools
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from databricks import sql  # databricks-sql-connector
import databricks.sql.client  # noqa: F401  # heavy (pandas/numpy); import before serving stdio
from databricks.sdk.core import Config
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP  # MCP Python SDK

mcp = FastMCP("databricks-tiny")
PROJECT_DIR = Path(__file__).resolve().parent

# Load repo-local secrets/config from .env if present.
load_dotenv(PROJECT_DIR / ".env")

# ----------------------------
# Guardrails / configuration
# ----------------------------

# Strong read-only enforcement: allow only queries that begin with these keywords.
# (LLMs can be “creative”; keep this strict for safety.)
ALLOWED_PREFIXES = (
    "SELECT",
    "WITH",      # CTEs that end in SELECT
    "SHOW",
    "DESCRIBE",
    "DESC",
    "EXPLAIN",
)

# Blocklist keywords to catch anything dangerous even if it starts with e.g. WITH.
BLOCKLIST = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|REPLACE|"
    r"GRANT|REVOKE|VACUUM|OPTIMIZE|REFRESH|RESTORE|"
    r"SET\s+|USE\s+|"
    r"ADD\s+|REMOVE\s+|"
    r"MSCK|ANALYZE|"
    r"COPY\s+INTO|"
    r"PUT|GET|"
    r"CALL|EXEC|EXECUTE"
    r")\b",
    re.IGNORECASE,
)

# Simple comment stripping for prefix checks
LINE_COMMENT = re.compile(r"--.*?$", re.MULTILINE)
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

def _strip_comments(sql_text: str) -> str:
    s = BLOCK_COMMENT.sub(" ", sql_text)
    s = LINE_COMMENT.sub(" ", s)
    return s

def _first_token(sql_text: str) -> str:
    s = _strip_comments(sql_text).strip()
    # Collapse leading whitespace and parentheses
    s = re.sub(r"^[\s(]+", "", s)
    m = re.match(r"([A-Za-z]+)", s)
    return (m.group(1) if m else "").upper()

def _validate_identifier(value: str, label: str) -> str:
    s = value.strip()
    if not s:
        raise ValueError(f"Blocked: {label} cannot be empty.")
    if not IDENTIFIER_RE.fullmatch(s):
        raise ValueError(
            f"Blocked: {label} must be a simple identifier containing only "
            "letters, numbers, and underscores, and cannot start with a number."
        )
    return s

def _validate_full_name(full_name: str) -> Tuple[str, str, str]:
    parts = [p.strip() for p in full_name.split(".")]
    if len(parts) != 3 or any(not p for p in parts):
        raise ValueError(
            "Blocked: full_name must be exactly catalog.schema.table "
            "or db.schema.table."
        )
    return (
        _validate_identifier(parts[0], "catalog/db"),
        _validate_identifier(parts[1], "schema"),
        _validate_identifier(parts[2], "table"),
    )

def _load_allowlist_env() -> Tuple[set[str], set[str]]:
    catalogs = set(filter(None, (os.getenv("DBX_ALLOWED_CATALOGS", "")).split(",")))
    schemas = set(filter(None, (os.getenv("DBX_ALLOWED_SCHEMAS", "")).split(",")))
    catalogs = {c.strip() for c in catalogs if c.strip()}
    schemas = {s.strip() for s in schemas if s.strip()}
    return catalogs, schemas

ALLOWED_CATALOGS, ALLOWED_SCHEMAS = _load_allowlist_env()

CONFIG_WARNINGS: list[str] = []

def _load_int_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        CONFIG_WARNINGS.append(
            f"Invalid integer for {name}: {raw!r}. Falling back to default {default}."
        )
        return default
    if value < minimum:
        CONFIG_WARNINGS.append(
            f"{name} must be >= {minimum}. Falling back to default {default}."
        )
        return default
    return value

DEFAULT_MAX_ROWS = _load_int_env("DBX_DEFAULT_MAX_ROWS", 1000)
HARD_MAX_ROWS = _load_int_env("DBX_HARD_MAX_ROWS", 5000)
if DEFAULT_MAX_ROWS > HARD_MAX_ROWS:
    CONFIG_WARNINGS.append(
        "DBX_DEFAULT_MAX_ROWS is greater than DBX_HARD_MAX_ROWS. "
        f"Clamping default row cap to {HARD_MAX_ROWS}."
    )
    DEFAULT_MAX_ROWS = HARD_MAX_ROWS

_WARMUP_LOCK = threading.Lock()
_WARMUP_INFLIGHT = False
_WARMUP_LAST_OK: Optional[int] = None
_WARMUP_LAST_ERROR: Optional[str] = None

def _env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(
            f"Missing env var: {name}. "
            f"Set it in your shell or in {PROJECT_DIR / '.env'}."
        )
    return v

def _env_present(name: str) -> bool:
    v = os.getenv(name)
    return bool(v and v.strip())

def _auth_mode() -> str:
    return "token" if _env_present("DATABRICKS_TOKEN") else "sdk"

@functools.lru_cache(maxsize=1)
def _sdk_config() -> Config:
    # Cached so OAuth/CLI tokens are reused until they expire.
    hostname = (os.getenv("DATABRICKS_SERVER_HOSTNAME") or "").strip()
    return Config(host=f"https://{hostname}") if hostname else Config()

def _sdk_warehouse_configured() -> bool:
    """
    Cheap check (no auth, no network) that an SQL warehouse is resolvable in SDK mode:
    DATABRICKS_HTTP_PATH, DATABRICKS_WAREHOUSE_ID, or warehouse_id in the config profile.
    """
    if _env_present("DATABRICKS_HTTP_PATH") or _env_present("DATABRICKS_WAREHOUSE_ID"):
        return True
    cfg_file = os.getenv("DATABRICKS_CONFIG_FILE") or str(Path.home() / ".databrickscfg")
    profile = (os.getenv("DATABRICKS_CONFIG_PROFILE") or "").strip() or "DEFAULT"
    parser = configparser.ConfigParser()
    try:
        parser.read(cfg_file, encoding="utf-8")
        return bool(parser.get(profile, "warehouse_id", fallback="").strip())
    except configparser.Error:
        return False

def _connect():
    """
    Uses the Databricks SQL Connector. Common vars:
      DATABRICKS_SERVER_HOSTNAME, DATABRICKS_HTTP_PATH, DATABRICKS_TOKEN
    Falls back to Databricks SDK unified auth when DATABRICKS_TOKEN is unset.
    """
    if _auth_mode() == "token":
        return sql.connect(
            server_hostname=_env("DATABRICKS_SERVER_HOSTNAME"),
            http_path=_env("DATABRICKS_HTTP_PATH"),
            access_token=_env("DATABRICKS_TOKEN"),
        )

    cfg = _sdk_config()
    hostname = urlparse(cfg.host).netloc if cfg.host else ""
    if not hostname:
        raise RuntimeError(
            "No Databricks host configured. Set DATABRICKS_SERVER_HOSTNAME or "
            "DATABRICKS_CONFIG_PROFILE (profile with a host)."
        )
    http_path = (os.getenv("DATABRICKS_HTTP_PATH") or "").strip()
    if not http_path:
        # cfg.warehouse_id resolves DATABRICKS_WAREHOUSE_ID first, then the profile.
        if not cfg.warehouse_id:
            # cfg.profile is None when the SDK fell back to the DEFAULT profile.
            profile = cfg.profile or "DEFAULT"
            raise RuntimeError(
                "No SQL warehouse configured. Set DATABRICKS_HTTP_PATH or "
                f"DATABRICKS_WAREHOUSE_ID, or add warehouse_id to the '{profile}' "
                "profile in ~/.databrickscfg."
            )
        http_path = f"/sql/1.0/warehouses/{cfg.warehouse_id}"
    return sql.connect(
        server_hostname=hostname,
        http_path=http_path,
        credentials_provider=lambda: cfg.authenticate,
    )

def _enforce_readonly(sql_text: str) -> None:
    if not sql_text or not sql_text.strip():
        raise ValueError("Empty SQL text.")

    token = _first_token(sql_text)
    if token not in ALLOWED_PREFIXES:
        raise ValueError(
            f"Blocked: only {', '.join(ALLOWED_PREFIXES)} statements are allowed. "
            f"Detected leading token: {token or '(none)'}"
        )

    # Secondary safety net
    if BLOCKLIST.search(sql_text):
        raise ValueError("Blocked: query contains a non-read-only keyword.")

def _cap_rows(max_rows: int) -> int:
    try:
        n = int(max_rows)
    except Exception:
        n = DEFAULT_MAX_ROWS
    if n < 1:
        n = 1
    if n > HARD_MAX_ROWS:
        n = HARD_MAX_ROWS
    return n

def _fetch(cur, max_rows: int) -> Dict[str, Any]:
    cols = [d[0] for d in (cur.description or [])]
    rows = cur.fetchmany(max_rows) if cols else []
    return {
        "columns": cols,
        "rows": [list(r) for r in rows],
        "row_count": len(rows),
    }

def _warmup_worker() -> None:
    global _WARMUP_INFLIGHT, _WARMUP_LAST_OK, _WARMUP_LAST_ERROR
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        _WARMUP_LAST_OK = int(time.time())
        _WARMUP_LAST_ERROR = None
    except Exception as exc:
        _WARMUP_LAST_ERROR = str(exc)
    finally:
        with _WARMUP_LOCK:
            _WARMUP_INFLIGHT = False

def _enforce_allowlists_from_name(full_name: str) -> None:
    """
    Enforce catalog/schema allowlists for a validated three-part object name.
    """
    if not (ALLOWED_CATALOGS or ALLOWED_SCHEMAS):
        return

    p1, p2, _ = _validate_full_name(full_name)
    # For UC, p1=catalog, p2=schema. For legacy, p1=db, p2=schema.
    if p1 and ALLOWED_CATALOGS and p1 not in ALLOWED_CATALOGS:
        raise ValueError(f"Blocked: catalog/db '{p1}' is not in DBX_ALLOWED_CATALOGS.")
    if p2 and ALLOWED_SCHEMAS and p2 not in ALLOWED_SCHEMAS:
        raise ValueError(f"Blocked: schema '{p2}' is not in DBX_ALLOWED_SCHEMAS.")

# ----------------------------
# MCP tools
# ----------------------------

@mcp.tool()
def ping() -> Dict[str, Any]:
    """Sanity check that the MCP server is running."""
    return {"status": "ok", "server": "databricks-tiny", "time": int(time.time())}

@mcp.tool()
def healthcheck(probe: bool = False) -> Dict[str, Any]:
    """
    Check environment readiness and optional connection probe.
    Set probe=True to attempt a lightweight SELECT 1.
    """
    env_status = {
        "DATABRICKS_SERVER_HOSTNAME": _env_present("DATABRICKS_SERVER_HOSTNAME"),
        "DATABRICKS_HTTP_PATH": _env_present("DATABRICKS_HTTP_PATH"),
        "DATABRICKS_WAREHOUSE_ID": _env_present("DATABRICKS_WAREHOUSE_ID"),
        "DATABRICKS_TOKEN": _env_present("DATABRICKS_TOKEN"),
        "DATABRICKS_CONFIG_PROFILE": _env_present("DATABRICKS_CONFIG_PROFILE"),
    }
    warnings = list(CONFIG_WARNINGS)
    if _auth_mode() == "sdk" and not _sdk_warehouse_configured():
        warnings.append(
            "No SQL warehouse configured. Set DATABRICKS_HTTP_PATH or "
            "DATABRICKS_WAREHOUSE_ID, or add warehouse_id to the config profile "
            "in ~/.databrickscfg."
        )
    result: Dict[str, Any] = {
        "auth_mode": _auth_mode(),
        "env": env_status,
        "config_warnings": warnings,
        "warmup": {
            "in_flight": _WARMUP_INFLIGHT,
            "last_ok": _WARMUP_LAST_OK,
            "last_error": _WARMUP_LAST_ERROR,
        },
    }
    if probe:
        try:
            with _connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            result["probe"] = {"status": "ok"}
        except Exception as exc:
            result["probe"] = {"status": "error", "error": str(exc)}
    return result

@mcp.tool()
def warmup() -> Dict[str, Any]:
    """
    Trigger a background connection to wake the SQL warehouse.
    Returns immediately so clients don't time out on cold start.
    """
    global _WARMUP_INFLIGHT
    with _WARMUP_LOCK:
        if _WARMUP_INFLIGHT:
            return {
                "status": "in_progress",
                "last_ok": _WARMUP_LAST_OK,
                "last_error": _WARMUP_LAST_ERROR,
            }
        _WARMUP_INFLIGHT = True

    t = threading.Thread(target=_warmup_worker, daemon=True)
    t.start()
    return {
        "status": "started",
        "last_ok": _WARMUP_LAST_OK,
        "last_error": _WARMUP_LAST_ERROR,
    }

@mcp.tool()
def discover_namespace() -> Dict[str, Any]:
    """
    Detect Unity Catalog (SHOW CATALOGS) vs legacy metastore (SHOW DATABASES).
    Returns basic info and a small sample list.
    """
    with _connect() as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SHOW CATALOGS")
                res = _fetch(cur, 200)
                return {"namespace": "unity_catalog", "sample": res}
            except Exception as e1:
                try:
                    cur.execute("SHOW DATABASES")
                    res = _fetch(cur, 200)
                    return {"namespace": "legacy", "sample": res}
                except Exception as e2:
                    return {
                        "namespace": "unknown",
                        "error": "Failed to run SHOW CATALOGS or SHOW DATABASES",
                        "details": {"show_catalogs": str(e1), "show_databases": str(e2)},
                    }

@mcp.tool()
def list_schemas(catalog_or_db: Optional[str] = None) -> Dict[str, Any]:
    """
    List schemas in a UC catalog (SHOW SCHEMAS IN <catalog>) or in legacy context.
    If catalog_or_db omitted, runs SHOW SCHEMAS (context-dependent).
    """
    if catalog_or_db:
        catalog_or_db = _validate_identifier(catalog_or_db, "catalog/db")
        if ALLOWED_CATALOGS and catalog_or_db not in ALLOWED_CATALOGS:
            raise ValueError(f"Blocked: '{catalog_or_db}' not in DBX_ALLOWED_CATALOGS.")
        q = f"SHOW SCHEMAS IN {catalog_or_db}"
    else:
        q = "SHOW SCHEMAS"

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(q)
            return _fetch(cur, 2000)

@mcp.tool()
def list_tables(namespace: str, schema: str) -> Dict[str, Any]:
    """
    List tables in namespace.schema.
    For Unity Catalog: namespace=catalog, schema=schema
    For legacy: namespace=database, schema=schema (often 'default')
    """
    namespace = _validate_identifier(namespace, "namespace")
    schema = _validate_identifier(schema, "schema")
    if ALLOWED_CATALOGS and namespace not in ALLOWED_CATALOGS:
        raise ValueError(f"Blocked: namespace '{namespace}' not in DBX_ALLOWED_CATALOGS.")
    if ALLOWED_SCHEMAS and schema not in ALLOWED_SCHEMAS:
        raise ValueError(f"Blocked: schema '{schema}' not in DBX_ALLOWED_SCHEMAS.")

    q = f"SHOW TABLES IN {namespace}.{schema}"
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(q)
            return _fetch(cur, 5000)

@mcp.tool()
def describe_table(full_name: str) -> Dict[str, Any]:
    """DESCRIBE a table (catalog.schema.table or db.schema.table)."""
    _enforce_allowlists_from_name(full_name)
    catalog_or_db, schema, table = _validate_full_name(full_name)
    q = f"DESCRIBE {catalog_or_db}.{schema}.{table}"
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(q)
            return _fetch(cur, 5000)

@mcp.tool()
def run_query_readonly(sql_text: str, max_rows: int = DEFAULT_MAX_ROWS) -> Dict[str, Any]:
    """
    Run a read-only query. Enforces allowed prefixes + keyword blocklist + row caps.
    Returns columns/rows/row_count and does fetchmany(max_rows).
    """
    _enforce_readonly(sql_text)
    max_rows = _cap_rows(max_rows)

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql_text)
            res = _fetch(cur, max_rows)

    return {
        "max_rows": max_rows,
        **res,
    }

@mcp.tool()
def run_query_preview(sql_text: str, max_rows: int = 50) -> Dict[str, Any]:
    """Run a read-only query with a small default row cap for quick previews."""
    return run_query_readonly(sql_text, max_rows=max_rows)

# ----------------------------
# Entrypoint (stdio transport)
# ----------------------------

def _detach_child_stdin() -> None:
    # Children (e.g. databricks CLI for auth) must not inherit the MCP stdio pipe:
    # on Windows they block on it while the transport has a pending read.
    original_init = subprocess.Popen.__init__

    def patched_init(self, *args, **kwargs):
        if kwargs.get("stdin") is None:
            kwargs["stdin"] = subprocess.DEVNULL
        original_init(self, *args, **kwargs)

    subprocess.Popen.__init__ = patched_init

if __name__ == "__main__":
    _detach_child_stdin()
    mcp.run()


