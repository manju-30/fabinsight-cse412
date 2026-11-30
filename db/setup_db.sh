#!/usr/bin/env bash
# One-time database setup for FabInsight (works on macOS Homebrew and Linux).
#
#   macOS (Homebrew):   ./db/setup_db.sh
#   Linux:              ADMIN_PSQL="sudo -u postgres psql" ./db/setup_db.sh
#
# Creates the roles fabinsight (owner) and fabinsight_ro (read-only, used by the app),
# the database fabinsight, then loads db/fabinsight_full_dump.sql.gz (schema + data).
set -e
cd "$(dirname "$0")"
ADMIN_PSQL="${ADMIN_PSQL:-psql}"
DUMP="fabinsight_full_dump.sql.gz"

adm() { $ADMIN_PSQL -v ON_ERROR_STOP=1 -q "$@"; }

echo "1/4 Creating roles and database ..."
adm -d postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname='fabinsight'" | grep -q 1 || \
  adm -d postgres -c "CREATE ROLE fabinsight LOGIN PASSWORD 'fabinsight' CREATEDB"
adm -d postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname='fabinsight_ro'" | grep -q 1 || \
  adm -d postgres -c "CREATE ROLE fabinsight_ro LOGIN PASSWORD 'fabinsight'"
adm -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='fabinsight'" | grep -q 1 || \
  adm -d postgres -c "CREATE DATABASE fabinsight OWNER fabinsight"

echo "2/4 Loading $DUMP (about 10 seconds) ..."
gunzip -c "$DUMP" | PGPASSWORD=fabinsight psql -h localhost -U fabinsight -d fabinsight -q -v ON_ERROR_STOP=1 > /dev/null

echo "3/4 Granting the read-only role SELECT ..."
adm -d fabinsight -c "GRANT CONNECT ON DATABASE fabinsight TO fabinsight_ro" \
    -c "GRANT USAGE ON SCHEMA public TO fabinsight_ro" \
    -c "GRANT SELECT ON ALL TABLES IN SCHEMA public TO fabinsight_ro" \
    -c "ALTER ROLE fabinsight_ro SET default_transaction_read_only = on"

echo "4/4 Checking row counts ..."
PGPASSWORD=fabinsight psql -h localhost -U fabinsight_ro -d fabinsight -At -c "
SELECT 'experiment', COUNT(*) FROM experiment UNION ALL
SELECT 'component', COUNT(*) FROM component UNION ALL
SELECT 'process_unit_state', COUNT(*) FROM process_unit_state UNION ALL
SELECT 'transducer_reading', COUNT(*) FROM transducer_reading UNION ALL
SELECT 'run_log', COUNT(*) FROM run_log" | sed 's/|/: /'
echo "Done. Start the app with:  streamlit run streamlit_app.py"
