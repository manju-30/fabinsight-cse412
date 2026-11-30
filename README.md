# FabInsight (CSE 412, Phase 3)

A web application that answers plain-English questions about the ACIMS Two-Stage Cascade Mini-Fab
simulation data. It sits on top of the PostgreSQL database built in Phase 2 and uses an LLM agent with
six tools (`get_database_schema`, `search_metadata`, `execute_sql`, `compute_metric`, `verify_result`,
`visualize_result`). The model never touches the database directly, and everything it runs is read-only.

Group: Manjunadha Reddy Konda, Jacob Northcote, Kieran Lynch.

## What is in this folder

| Path | What it is |
|---|---|
| `streamlit_app.py` | The user interface (chat, dashboard, data explorer, schema view) |
| `app/tools.py` | The six tools |
| `app/agent.py` | The agent loop, system prompt and answer trace |
| `app/providers.py` | Claude and Gemini adapters |
| `app/offline.py` | Offline demo planner (no API key needed, answers the 7 example questions) |
| `app/db.py`, `app/config.py` | Read-only database access and settings |
| `db/fabinsight_full_dump.sql.gz` | Database dump: schema and data (393,535 fact rows) |
| `db/schema.sql` | The Phase 2 DDL |
| `db/setup_db.sh` | One-time database setup |
| `tests/test_fabinsight.py` | 34 automated tests |
| `docs/` | Report, user manual, screenshots |

The raw ACIMS CSV files are not included. The data policy does not allow redistribution.

## Setup (macOS with Homebrew PostgreSQL; Linux notes below)

```bash
# 1. PostgreSQL running (any version 14 or newer)
brew services start postgresql@14

# 2. Python packages
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3. Create the database from the dump (about 10 seconds)
./db/setup_db.sh

# 4. Start the app
streamlit run streamlit_app.py
```

Linux: run step 3 as `ADMIN_PSQL="sudo -u postgres psql" ./db/setup_db.sh`.

The app opens at http://localhost:8501.

## Choosing the answer engine

In the sidebar, pick one of:

* Offline demo planner: no key, no internet. Understands the seven example question types.
* Claude: paste an Anthropic API key (or `export ANTHROPIC_API_KEY=...` before starting).
* Gemini: paste a Google AI Studio key (or `export GEMINI_API_KEY=...`). The free tier is enough.

Model names can be changed in the sidebar (defaults: `claude-sonnet-5-5`, `gemini-3.8-flash`).

## Tests

```bash
pytest -q          # 34 tests, needs the database from step 3
```

## Database access and safety

* The app connects as `fabinsight_ro`, a role with SELECT only (falls back to `fabinsight` with a read-only session).
* Every query runs in a READ ONLY transaction with a 20 second timeout and a 500 row cap.
* `execute_sql` accepts exactly one SELECT or WITH ... SELECT statement and rejects anything else.

## Data attribution

This data is provided by the Arizona Center for Integrative Modeling & Simulation for research and teaching purposes.
