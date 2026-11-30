"""Runtime settings, all overridable with environment variables."""
import os

DB = {
    "host": os.getenv("PGHOST", "localhost"),
    "port": int(os.getenv("PGPORT", "5432")),
    "dbname": os.getenv("PGDATABASE", "fabinsight"),
    "user": os.getenv("FABINSIGHT_USER", "fabinsight_ro"),
    "password": os.getenv("FABINSIGHT_PASSWORD", "fabinsight"),
}
# If the read-only role does not exist yet, fall back to the owner role.
# The session is still forced read-only, so nothing can be written either way.
DB_FALLBACK = {**DB, "user": "fabinsight", "password": "fabinsight"}

MAX_ROWS = 500            # rows returned to the agent / UI per query
STATEMENT_TIMEOUT_MS = 20000
MAX_AGENT_STEPS = 8       # tool-calling rounds per question

DEFAULT_MODELS = {
    "Claude": os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
    "Gemini": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
}

ATTRIBUTION = ("This data is provided by the Arizona Center for Integrative "
               "Modeling & Simulation for research and teaching purposes.")
