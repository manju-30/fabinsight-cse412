"""Read-only PostgreSQL access. Every query runs in a READ ONLY transaction
with a statement timeout, so even a bad query cannot change the database."""
import re
import psycopg2
import psycopg2.extras
from . import config

_conn = None
role_in_use = None


def _connect(params):
    c = psycopg2.connect(**params, connect_timeout=5)
    c.set_session(readonly=True, autocommit=True)
    with c.cursor() as cur:
        cur.execute(f"SET statement_timeout = {int(config.STATEMENT_TIMEOUT_MS)}")
    return c


def get_conn():
    global _conn, role_in_use
    if _conn is not None and not _conn.closed:
        try:
            with _conn.cursor() as cur:
                cur.execute("SELECT 1")
            return _conn
        except Exception:
            _conn = None
    try:
        _conn = _connect(config.DB)
        role_in_use = config.DB["user"]
    except psycopg2.OperationalError:
        _conn = _connect(config.DB_FALLBACK)
        role_in_use = config.DB_FALLBACK["user"]
    return _conn


_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|"
    r"vacuum|call|do|execute|set|reset|lock|comment|refresh|reindex|cluster|"
    r"listen|notify|pg_sleep|pg_read_file|lo_import|lo_export|dblink)\b", re.I)


def validate_select(sql: str) -> str:
    """Accept exactly one SELECT / WITH ... SELECT statement. Returns cleaned SQL."""
    if not sql or not sql.strip():
        raise ValueError("Empty query.")
    s = re.sub(r"--[^\n]*", " ", sql)                 # strip line comments
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S)      # strip block comments
    s = s.strip().rstrip(";").strip()
    if ";" in s:
        raise ValueError("Only one statement is allowed per query.")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise ValueError("Only SELECT queries are allowed (the agent is read-only).")
    # blank out string literals before looking for forbidden keywords
    probe = re.sub(r"'(?:[^']|'')*'", "''", s)
    m = _FORBIDDEN.search(probe)
    if m:
        raise ValueError(f"Keyword '{m.group(0)}' is not allowed in a read-only query.")
    return s


def run_query(sql: str, params=None, max_rows: int = None, validate: bool = True):
    """Run a SELECT. Returns dict(columns, rows, row_count, truncated)."""
    max_rows = max_rows or config.MAX_ROWS
    if validate:
        sql = validate_select(sql)
    conn = get_conn()
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params)
        fetched = cur.fetchmany(max_rows + 1)
        cols = [d.name for d in cur.description] if cur.description else []
    truncated = len(fetched) > max_rows
    rows = [_clean(dict(r)) for r in fetched[:max_rows]]
    return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated}


def _clean(row: dict) -> dict:
    """Make values JSON friendly (Decimal -> float, inf/nan -> strings)."""
    import decimal, math
    out = {}
    for k, v in row.items():
        if isinstance(v, decimal.Decimal):
            v = float(v)
        if isinstance(v, float):
            if math.isinf(v):
                v = "Infinity" if v > 0 else "-Infinity"
            elif math.isnan(v):
                v = None
            else:
                v = round(v, 6)
        out[k] = v
    return out
