"""The six tools from the Phase 1 design (Section 3.1).

    get_database_schema   search_metadata   execute_sql
    compute_metric        verify_result     visualize_result

The LLM never touches PostgreSQL directly. It calls these functions, and every
one of them goes through app.db, which is read-only.

Data-producing tools (execute_sql, compute_metric) store their full result in a
ToolContext and hand the LLM a small summary plus a result_id. verify_result
and visualize_result take that result_id, so big result sets never have to be
pasted back through the model.
"""
import json
import math
import re
from . import db, config

# --------------------------------------------------------------------------
# Tool context: remembers results and charts for one user question
# --------------------------------------------------------------------------


class ToolContext:
    def __init__(self):
        self.results = {}     # result_id -> full result dict
        self.figures = []     # list of dicts {id, title, figure(json str)}
        self.verifications = []
        self._n = 0

    def store(self, result: dict) -> str:
        self._n += 1
        rid = f"r{self._n}"
        self.results[rid] = result
        return rid

    def get(self, rid):
        if rid in (None, "", "last"):
            if not self.results:
                raise ValueError("No result to use yet. Run execute_sql or compute_metric first.")
            rid = list(self.results)[-1]
        if rid not in self.results:
            raise ValueError(f"Unknown result_id '{rid}'. Known ids: {list(self.results)}")
        return rid, self.results[rid]


def _llm_view(result: dict, rid: str, extra: dict = None, preview: int = 25) -> dict:
    """What the LLM sees: the first rows plus metadata. The UI gets the full result."""
    rows = result["rows"]
    out = {
        "result_id": rid,
        "columns": result["columns"],
        "row_count": result["row_count"],
        "truncated": result.get("truncated", False),
        "rows": rows[:preview],
    }
    if len(rows) > preview:
        out["note"] = (f"Showing the first {preview} of {len(rows)} rows. "
                       "The full result is saved as " + rid + " for verify_result / visualize_result.")
    if extra:
        out.update(extra)
    return out


# --------------------------------------------------------------------------
# 1. get_database_schema
# --------------------------------------------------------------------------

SCHEMA_HINTS = """\
- component holds 25 parts: machines A-G, coordinator stations AB/CD/EE and transducers. machine, station, process_unit and transducer are subtypes that share component_id.
- Machines A-E exist twice (Stage 1 and Stage 2) in two different component rows; F and G are shared (stage is NULL). Use component.display_name or component.stage to tell them apart.
- process_unit_state: one row per machine/station per time_step per experiment. phase is one of idle, active, waiting, loading, unloading, transporting, setup, sending, busy_1..busy_6. Idle percentage = idle rows / all rows.
- sigma and t_next can be the float Infinity (an idle unit has no next event).
- transducer_reading: about_component_id points at the machine/station being measured (NULL for the whole-fab transducer, where about_label = 'fab'). turnaround and throughput are running values recorded at each time_step.
- run_log only exists for 5 of the 18 experiments (experiment.has_runlog = TRUE). section = 'MINIFAB TRANSDUCER' holds the whole-factory summary (arrived_jobs, solved_jobs, avg_turnaround, throughput).
- experiment.folder_name encodes the demand profile as <Pa>-<Pb>-<Tw>-<total_steps>, e.g. 12-18-6-1541.
- The agent is read-only: SELECT statements only."""


def get_database_schema(ctx: ToolContext, table_name: str = None) -> dict:
    tables_sql = """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name"""
    names = [r["table_name"] for r in db.run_query(tables_sql, validate=False)["rows"]]
    if table_name:
        if table_name not in names:
            return {"error": f"Unknown table '{table_name}'. Tables: {names}"}
        names = [table_name]
    tables = []
    for t in names:
        cols = db.run_query(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
            (t,), validate=False)["rows"]
        pk = db.run_query(
            "SELECT a.attname AS col FROM pg_index i JOIN pg_attribute a "
            "ON a.attrelid=i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid = %s::regclass AND i.indisprimary", (t,), validate=False)["rows"]
        fk = db.run_query(
            "SELECT a.attname AS col, rc.relname AS ref_table, ra.attname AS ref_col "
            "FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
            "JOIN pg_class rc ON rc.oid = c.confrelid "
            "JOIN pg_attribute ra ON ra.attrelid = c.confrelid AND ra.attnum = c.confkey[1] "
            "WHERE c.contype = 'f' AND t.relname = %s AND t.relnamespace = 'public'::regnamespace "
            "ORDER BY a.attname", (t,), validate=False)["rows"]
        n = db.run_query(f'SELECT COUNT(*) AS n FROM "{t}"', validate=False)["rows"][0]["n"]
        tables.append({
            "table": t, "row_count": n,
            "columns": [f'{c["column_name"]} {c["data_type"]}' + ("" if c["is_nullable"] == "YES" else " NOT NULL") for c in cols],
            "primary_key": [r["col"] for r in pk],
            "foreign_keys": [f'{r["col"]} -> {r["ref_table"]}.{r["ref_col"]}' for r in fk],
        })
    return {"tables": tables, "hints": SCHEMA_HINTS}


# --------------------------------------------------------------------------
# 2. search_metadata
# --------------------------------------------------------------------------

_SEGMENTS = {"diffusion": "Diffusion", "implantation": "Implantation", "lithography": "Lithography",
             "litho": "Lithography", "implant": "Implantation"}


def search_metadata(ctx: ToolContext, keywords: str) -> dict:
    """Resolve free text (machine letters, stage, segment, demand profile, folder names)
    to exact experiment_id and component_id values."""
    text = keywords or ""
    low = text.lower()
    notes, interp = [], {}

    # ---- experiments --------------------------------------------------
    exp_where, exp_params = [], {}
    folders = re.findall(r"\b\d+-\d+-\d+-\d+\b", text)
    if folders:
        exp_where.append("folder_name = ANY(%(folders)s)")
        exp_params["folders"] = folders
        interp["experiment_folders"] = folders
    m = re.search(r"\(?\s*(\d+)\s*[,\-]\s*(\d+)\s*[,\-]\s*(\d+)\s*\)?(?!\s*[,\-]\s*\d)", text)
    if m and not folders:
        pa, pb, tw = map(int, m.groups())
        exp_where.append("(demand_pa=%(pa)s AND demand_pb=%(pb)s AND demand_tw=%(tw)s)")
        exp_params.update(pa=pa, pb=pb, tw=tw)
        interp["demand_profile (Pa,Pb,Tw)"] = [pa, pb, tw]
    m = re.search(r"(?:more than|greater than|over|above|>)\s*(\d+)\s*(?:simulation\s*)?steps", low)
    if m:
        exp_where.append("total_steps > %(minsteps)s")
        exp_params["minsteps"] = int(m.group(1))
        interp["total_steps >"] = int(m.group(1))
    m = re.search(r"(?:fewer than|less than|under|below|<)\s*(\d+)\s*(?:simulation\s*)?steps", low)
    if m:
        exp_where.append("total_steps < %(maxsteps)s")
        exp_params["maxsteps"] = int(m.group(1))
        interp["total_steps <"] = int(m.group(1))
    if re.search(r"\b(run ?log|log\.txt|with a log)\b", low):
        exp_where.append("has_runlog")
        interp["has_runlog"] = True
    experiments = []
    if exp_where:
        experiments = db.run_query(
            "SELECT experiment_id, folder_name, demand_pa, demand_pb, demand_tw, total_steps, has_runlog "
            "FROM experiment WHERE " + " AND ".join(exp_where) + " ORDER BY experiment_id",
            exp_params, validate=False)["rows"]

    # ---- components ---------------------------------------------------
    comp_where, comp_params = [], {}
    letters = []
    for mm in re.finditer(r"\bmachines?\s+([A-Ga-g](?:\s*(?:,|and|&|or|vs\.?|versus)\s*[A-Ga-g]\b)*)", text):
        letters += re.findall(r"\b([A-Ga-g])\b", mm.group(1))
    # bare capital letters such as "between A and B"
    for mm in re.finditer(r"\b[A-G]\b", text):
        # a capital "A" opening the sentence is the article, not machine A
        if mm.start() == 0 and not re.match(r"[A-G]\s*(,|and\b|&|or\b|vs\b|versus\b)", text):
            continue
        letters.append(mm.group(0))
    letters = sorted({l.upper() for l in letters})
    if letters:
        comp_where.append("m.machine_letter = ANY(%(letters)s)")
        comp_params["letters"] = letters
        interp["machine_letters"] = letters
    sm = re.search(r"stage\s*([12])\b|\b([12])(?:st|nd)\s+stage|\bstage\s+(one|two)\b", low)
    if sm:
        g = sm.group(1) or sm.group(2) or ("1" if sm.group(3) == "one" else "2")
        comp_where.append("c.stage = %(stage)s")
        comp_params["stage"] = int(g)
        interp["stage"] = int(g)
    for word, seg in _SEGMENTS.items():
        if word in low:
            comp_where.append("c.segment = %(segment)s")
            comp_params["segment"] = seg
            interp["segment"] = seg
            break
    kind_filters = []
    if re.search(r"\b(coordinator|station)s?\b", low):
        kind_filters.append("s.component_id IS NOT NULL")
    if re.search(r"\btransducers?\b", low):
        kind_filters.append("t.component_id IS NOT NULL")
    if re.search(r"\bmachines?\b", low) or letters:
        kind_filters.append("m.component_id IS NOT NULL")
    components = []
    if comp_where or kind_filters:
        where = comp_where[:]
        if kind_filters:
            where.append("(" + " OR ".join(kind_filters) + ")")
        components = db.run_query(
            "SELECT c.component_id, c.component_code, c.display_name, c.segment, c.stage, "
            "CASE WHEN m.component_id IS NOT NULL THEN 'machine' WHEN s.component_id IS NOT NULL "
            "THEN 'station' ELSE 'transducer' END AS kind, m.machine_letter "
            "FROM component c LEFT JOIN machine m ON m.component_id=c.component_id "
            "LEFT JOIN station s ON s.component_id=c.component_id "
            "LEFT JOIN transducer t ON t.component_id=c.component_id "
            "WHERE " + " AND ".join(where) + " ORDER BY c.component_id",
            comp_params, validate=False)["rows"]

    if not experiments and not components:
        # fuzzy fallback on each word
        words = [w for w in re.findall(r"[A-Za-z0-9\-]{3,}", text)][:5]
        if words:
            like = ["%" + w + "%" for w in words]
            components = db.run_query(
                "SELECT component_id, component_code, display_name, segment, stage FROM component "
                "WHERE display_name ILIKE ANY(%s) OR component_code ILIKE ANY(%s) ORDER BY component_id",
                (like, like), validate=False)["rows"]
            experiments = db.run_query(
                "SELECT experiment_id, folder_name, demand_pa, demand_pb, demand_tw, total_steps, has_runlog "
                "FROM experiment WHERE folder_name ILIKE ANY(%s) ORDER BY experiment_id",
                (like,), validate=False)["rows"]
        if not experiments and not components:
            notes.append("Nothing matched. Try a machine letter (A-G), stage (1 or 2), a segment "
                         "(Diffusion, Implantation, Lithography) or an experiment folder like 12-18-6-1541.")
    if "stage" not in interp and any(c.get("stage") is None for c in components):
        notes.append("Machines F and G are shared between stages (stage is NULL).")
    return {"interpreted_as": interp, "experiments": experiments, "components": components, "notes": notes}


# --------------------------------------------------------------------------
# 3. execute_sql
# --------------------------------------------------------------------------

def execute_sql(ctx: ToolContext, query: str) -> dict:
    try:
        res = db.run_query(query)
    except Exception as e:  # validation or database error -> return to the LLM so it can fix it
        return {"error": str(e).strip().split("\n")[0]}
    res["sql"] = query.strip()
    rid = ctx.store(res)
    return _llm_view(res, rid)


# --------------------------------------------------------------------------
# 4. compute_metric  (derived analytics that are not stored as columns)
# --------------------------------------------------------------------------

def _render_sql(sql: str, params) -> str:
    """Show the SQL with its parameters filled in, so the user can read and re-run it."""
    params = params or {}

    def lit(v):
        if isinstance(v, (list, tuple)):
            return "ARRAY[" + ", ".join(lit(x) for x in v) + "]"
        if isinstance(v, str):
            return "'" + v.replace("'", "''") + "'"
        return str(v)
    out = re.sub(r"%\((\w+)\)s", lambda m: lit(params[m.group(1)]) if m.group(1) in params else m.group(0), sql)
    return out.replace("%%", "%").strip()


METRICS = {
    "idle_pct": "Percent of recorded time steps a machine spent in the idle phase.",
    "avg_turnaround": "Average turnaround time per machine, experiment or segment (from transducer readings).",
    "avg_throughput": "Average throughput per machine, experiment or segment (from transducer readings).",
    "throughput_trend": "Throughput over time for one machine in one experiment (sampled).",
    "turnaround_trend": "Turnaround over time for one machine in one experiment (sampled).",
    "bottleneck_score": "Average throughput divided by average queue length, per machine. The LOWEST score is the bottleneck.",
    "jobs_summary": "Arrived vs solved jobs for the whole factory per experiment (needs run_log).",
    "cross_check": "Compare transducer-reported turnaround against the run_log summary (needs run_log).",
}

_GROUPS = {
    "machine": ("m.machine_letter", "m.machine_letter AS machine"),
    "machine_stage": ("c.display_name", "c.display_name AS machine"),
    "experiment": ("e.folder_name", "e.folder_name AS experiment"),
    "segment": ("c.segment", "c.segment AS segment"),
}


def _filters(args, need_machine=True):
    where, p = [], {}
    if args.get("experiment") not in (None, ""):
        ex = args["experiment"]
        if str(ex).isdigit() and "-" not in str(ex):
            where.append("e.experiment_id = %(exp)s"); p["exp"] = int(ex)
        else:
            where.append("e.folder_name = %(exp)s"); p["exp"] = str(ex)
    if args.get("machines"):
        ms = args["machines"]
        if isinstance(ms, str):
            ms = re.findall(r"[A-Ga-g]", ms)
        where.append("m.machine_letter = ANY(%(machines)s)"); p["machines"] = [x.upper() for x in ms]
    if args.get("stage") not in (None, ""):
        where.append("c.stage = %(stage)s"); p["stage"] = int(args["stage"])
    if args.get("segment"):
        where.append("c.segment ILIKE %(segment)s"); p["segment"] = str(args["segment"])
    if args.get("min_total_steps") not in (None, ""):
        where.append("e.total_steps > %(mints)s"); p["mints"] = int(args["min_total_steps"])
    return where, p


def compute_metric(ctx: ToolContext, metric: str, experiment=None, machines=None, stage=None,
                   segment=None, min_total_steps=None, group_by: str = "machine", limit: int = 50) -> dict:
    if metric not in METRICS:
        return {"error": f"Unknown metric '{metric}'. Available: {METRICS}"}
    args = dict(experiment=experiment, machines=machines, stage=stage, segment=segment,
                min_total_steps=min_total_steps)
    gb = group_by if group_by in _GROUPS else "machine"
    gkey, gsel = _GROUPS[gb]
    where, p = _filters(args)
    limit = max(1, min(int(limit or 50), 200))
    try:
        if metric == "idle_pct":
            sql = f"""
SELECT {gsel},
       COUNT(*) FILTER (WHERE pus.phase = 'idle') AS idle_steps,
       COUNT(*) AS total_steps,
       ROUND(100.0 * COUNT(*) FILTER (WHERE pus.phase = 'idle') / COUNT(*), 1) AS idle_pct
FROM process_unit_state pus
JOIN machine m    ON m.component_id = pus.component_id
JOIN component c  ON c.component_id = m.component_id
JOIN experiment e ON e.experiment_id = pus.experiment_id
{('WHERE ' + ' AND '.join(where)) if where else ''}
GROUP BY {gkey}
ORDER BY idle_pct DESC
LIMIT {limit}"""
        elif metric in ("avg_turnaround", "avg_throughput"):
            col = "turnaround" if metric == "avg_turnaround" else "throughput"
            if gb == "experiment" and not machines and stage is None and not segment:
                # factory level: use the whole-fab transducer rows
                w2 = [w for w in where if "m." not in w and "c." not in w] + [f"tr.about_label = 'fab'", f"tr.{col} IS NOT NULL"]
                sql = f"""
SELECT e.folder_name AS experiment, ROUND(AVG(tr.{col})::numeric, 6) AS avg_{col}
FROM transducer_reading tr
JOIN experiment e ON e.experiment_id = tr.experiment_id
WHERE {' AND '.join(w2)}
GROUP BY e.folder_name
ORDER BY avg_{col} DESC
LIMIT {limit}"""
            else:
                where2 = where + [f"tr.{col} IS NOT NULL"]
                sql = f"""
SELECT {gsel}, ROUND(AVG(tr.{col})::numeric, 6) AS avg_{col}, COUNT(*) AS readings
FROM transducer_reading tr
JOIN machine m    ON m.component_id = tr.about_component_id
JOIN component c  ON c.component_id = m.component_id
JOIN experiment e ON e.experiment_id = tr.experiment_id
WHERE {' AND '.join(where2)}
GROUP BY {gkey}
ORDER BY avg_{col} DESC
LIMIT {limit}"""
        elif metric in ("throughput_trend", "turnaround_trend"):
            if experiment in (None, ""):
                return {"error": "A trend needs an experiment (folder name like 12-18-6-1541)."}
            if not machines:
                return {"error": "A trend needs a machine letter, e.g. machines=['E']."}
            col = "throughput" if metric == "throughput_trend" else "turnaround"
            ts = db.run_query(
                "SELECT total_steps FROM experiment WHERE " +
                ("experiment_id=%(exp)s" if "exp" in p and isinstance(p["exp"], int) else "folder_name=%(exp)s"),
                {"exp": p["exp"]}, validate=False)["rows"]
            if not ts:
                return {"error": f"Experiment '{experiment}' not found. Use search_metadata first."}
            step = max(1, math.ceil(ts[0]["total_steps"] / 60))
            where2 = where + [f"tr.{col} IS NOT NULL", "tr.about_label = m.machine_letter", f"tr.time_step %% {step} = 0"]
            sql = f"""
SELECT tr.time_step, c.display_name AS machine, ROUND(tr.{col}::numeric, 6) AS {col}
FROM transducer_reading tr
JOIN machine m    ON m.component_id = tr.about_component_id
JOIN component c  ON c.component_id = m.component_id
JOIN experiment e ON e.experiment_id = tr.experiment_id
WHERE {' AND '.join(where2)}
ORDER BY c.display_name, tr.time_step"""
        elif metric == "bottleneck_score":
            w = [x for x in where if "tr." not in x]
            sql = f"""
WITH tp AS (
  SELECT tr.about_component_id AS component_id, AVG(tr.throughput) AS avg_throughput
  FROM transducer_reading tr JOIN experiment e ON e.experiment_id = tr.experiment_id
  WHERE tr.throughput IS NOT NULL {('AND ' + ' AND '.join(x for x in w if x.startswith('e.'))) if any(x.startswith('e.') for x in w) else ''}
  GROUP BY tr.about_component_id),
q AS (
  SELECT pus.component_id, AVG(pus.queue_count_1 + pus.queue_count_2) AS avg_queue_len
  FROM process_unit_state pus JOIN experiment e ON e.experiment_id = pus.experiment_id
  {('WHERE ' + ' AND '.join(x for x in w if x.startswith('e.'))) if any(x.startswith('e.') for x in w) else ''}
  GROUP BY pus.component_id)
SELECT c.display_name AS machine,
       ROUND(tp.avg_throughput::numeric, 6) AS avg_throughput,
       ROUND(q.avg_queue_len::numeric, 3) AS avg_queue_len,
       ROUND((tp.avg_throughput / NULLIF(q.avg_queue_len, 0))::numeric, 6) AS bottleneck_score
FROM machine m
JOIN component c ON c.component_id = m.component_id
JOIN tp ON tp.component_id = m.component_id
JOIN q  ON q.component_id  = m.component_id
{('WHERE ' + ' AND '.join(x for x in w if x.startswith(('c.', 'm.')))) if any(x.startswith(('c.', 'm.')) for x in w) else ''}
ORDER BY bottleneck_score ASC NULLS LAST
LIMIT {limit}"""
        elif metric == "jobs_summary":
            w = [x for x in where if x.startswith("e.")]
            sql = f"""
SELECT e.folder_name AS experiment, e.demand_pa, e.demand_pb, e.demand_tw,
       rl.arrived_jobs, rl.solved_jobs,
       ROUND(100.0 * rl.solved_jobs / NULLIF(rl.arrived_jobs, 0), 1) AS solved_pct
FROM run_log rl
JOIN experiment e ON e.experiment_id = rl.experiment_id
WHERE rl.section = 'MINIFAB TRANSDUCER' {('AND ' + ' AND '.join(w)) if w else ''}
ORDER BY rl.solved_jobs DESC, e.folder_name
LIMIT {limit}"""
        else:  # cross_check
            w = [x for x in where if x.startswith("e.")]
            sql = f"""
SELECT e.folder_name AS experiment, 'whole factory' AS item,
       (SELECT ROUND(tr.turnaround::numeric, 2) FROM transducer_reading tr
         WHERE tr.experiment_id = e.experiment_id AND tr.about_label = 'fab' AND tr.turnaround IS NOT NULL
         ORDER BY tr.time_step DESC LIMIT 1) AS transducer_turnaround,
       ROUND(rl.avg_turnaround::numeric, 2) AS run_log_turnaround
FROM run_log rl JOIN experiment e ON e.experiment_id = rl.experiment_id
WHERE rl.section = 'MINIFAB TRANSDUCER' {('AND ' + ' AND '.join(w)) if w else ''}
ORDER BY e.folder_name"""
        res = db.run_query(sql, p)
    except Exception as e:
        return {"error": str(e).strip().split("\n")[0]}
    shown = _render_sql(sql, p)
    res["sql"] = shown
    res["metric"] = metric
    rid = ctx.store(res)
    return _llm_view(res, rid, {"metric": metric, "meaning": METRICS[metric], "sql_used": shown},
                     preview=130 if metric.endswith("trend") else 25)


# --------------------------------------------------------------------------
# 5. verify_result
# --------------------------------------------------------------------------

_NONNEG = re.compile(r"(turnaround|throughput|queue|steps|jobs|solved|arrived|count|readings|demand)", re.I)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def verify_result(ctx: ToolContext, result_id: str = "last", constraints: list = None) -> dict:
    """Sanity-check a stored result. Built-in domain rules always run; extra rules can be
    passed as strings: 'non_negative:col', 'range:col:lo:hi', 'le:colA:colB', 'no_nulls:col'."""
    try:
        rid, res = ctx.get(result_id)
    except ValueError as e:
        return {"error": str(e)}
    rows, cols = res["rows"], res["columns"]
    checks = []

    def add(rule, ok, detail=""):
        checks.append({"rule": rule, "status": "pass" if ok else "FAIL", "detail": detail})

    add("result is not empty", len(rows) > 0, f"{len(rows)} rows")
    if rows:
        for c in cols:
            vals = [r.get(c) for r in rows]
            nums = [v for v in vals if _num(v)]
            if _NONNEG.search(c) and nums:
                bad = [v for v in nums if v < 0]
                add(f"{c} is never negative", not bad, f"{len(bad)} negative values" if bad else "")
            if c.endswith("_pct") or c in ("percent", "pct") or c.endswith("percentage"):
                bad = [v for v in nums if v < 0 or v > 100]
                add(f"{c} is between 0 and 100", not bad, f"{len(bad)} out of range" if bad else "")
            if nums and any(isinstance(v, float) and (math.isnan(v) or math.isinf(v)) for v in nums):
                add(f"{c} has no NaN/Infinity", False)
        if "solved_jobs" in cols and "arrived_jobs" in cols:
            bad = [r for r in rows if _num(r["solved_jobs"]) and _num(r["arrived_jobs"]) and r["solved_jobs"] > r["arrived_jobs"]]
            add("solved_jobs <= arrived_jobs", not bad, f"{len(bad)} rows violate it" if bad else "")
        if "idle_steps" in cols and "total_steps" in cols:
            bad = [r for r in rows if _num(r["idle_steps"]) and _num(r["total_steps"]) and r["idle_steps"] > r["total_steps"]]
            add("idle_steps <= total_steps", not bad)
        if "transducer_turnaround" in cols and "run_log_turnaround" in cols:
            diffs = [abs(r["transducer_turnaround"] - r["run_log_turnaround"]) for r in rows
                     if _num(r["transducer_turnaround"]) and _num(r["run_log_turnaround"])]
            add("transducer matches run_log (within 1%)", bool(diffs) and all(
                d <= 0.01 * max(abs(r["run_log_turnaround"]), 1) for d, r in zip(diffs, rows)),
                f"max difference {max(diffs):.4f}" if diffs else "nothing to compare")
        nulls = {c: sum(1 for r in rows if r.get(c) is None) for c in cols}
        nulls = {c: n for c, n in nulls.items() if n}
        if nulls:
            checks.append({"rule": "NULL values present", "status": "note",
                           "detail": ", ".join(f"{c}: {n}" for c, n in nulls.items())})
    for rule in constraints or []:
        parts = str(rule).split(":")
        kind = parts[0].strip().lower()
        try:
            if kind == "non_negative":
                col = parts[1]; bad = [r for r in rows if _num(r.get(col)) and r[col] < 0]
                add(f"{col} >= 0", not bad)
            elif kind == "range":
                col, lo, hi = parts[1], float(parts[2]), float(parts[3])
                bad = [r for r in rows if _num(r.get(col)) and not lo <= r[col] <= hi]
                add(f"{lo} <= {col} <= {hi}", not bad, f"{len(bad)} out of range" if bad else "")
            elif kind == "le":
                a, b = parts[1], parts[2]
                bad = [r for r in rows if _num(r.get(a)) and _num(r.get(b)) and r[a] > r[b]]
                add(f"{a} <= {b}", not bad)
            elif kind == "no_nulls":
                col = parts[1]; bad = [r for r in rows if r.get(col) is None]
                add(f"{col} has no NULLs", not bad)
            else:
                checks.append({"rule": str(rule), "status": "note", "detail": "unknown rule, skipped"})
        except Exception as e:
            checks.append({"rule": str(rule), "status": "note", "detail": f"could not evaluate: {e}"})
    passed = all(c["status"] != "FAIL" for c in checks)
    out = {"result_id": rid, "passed": passed, "checks": checks,
           "flags": [f'{c["rule"]}: {c["detail"]}'.strip(": ") for c in checks if c["status"] == "FAIL"]}
    ctx.verifications.append(out)
    return out


# --------------------------------------------------------------------------
# 6. visualize_result
# --------------------------------------------------------------------------

def visualize_result(ctx: ToolContext, result_id: str = "last", chart_type: str = "bar",
                     x: str = None, y: str = None, color: str = None, title: str = None) -> dict:
    import plotly.express as px
    import pandas as pd
    try:
        rid, res = ctx.get(result_id)
    except ValueError as e:
        return {"error": str(e)}
    cols = res["columns"]
    if not res["rows"]:
        return {"error": "Result is empty, nothing to plot."}
    df = pd.DataFrame(res["rows"])
    x = x if x in cols else cols[0]
    numeric = [c for c in cols if pd.api.types.is_numeric_dtype(df[c]) and c != x]
    if y not in cols:
        if not numeric:
            return {"error": "No numeric column to plot. Pass y= with a numeric column."}
        y = numeric[-1]
    df[y] = pd.to_numeric(df[y], errors="coerce")
    df = df.dropna(subset=[y])
    if df.empty:
        return {"error": f"Column {y} has no numeric values."}
    color = color if color in cols else None
    title = title or f"{y} by {x}"
    ct = (chart_type or "bar").lower()
    pal = ["#0E7C86", "#D9822B", "#6A5ACD", "#9AA8B2", "#C2445B", "#4C9F38"]
    if ct == "line":
        fig = px.line(df, x=x, y=y, color=color, title=title, markers=len(df) < 80, color_discrete_sequence=pal)
    elif ct == "scatter":
        fig = px.scatter(df, x=x, y=y, color=color, title=title, color_discrete_sequence=pal)
    else:
        ct = "bar"
        fig = px.bar(df, x=x, y=y, color=color, title=title, barmode="group", color_discrete_sequence=pal)
    fig.update_layout(template="plotly_white", margin=dict(l=40, r=20, t=60, b=40), legend_title_text="")
    fig.update_yaxes(exponentformat="none")
    cid = f"c{len(ctx.figures) + 1}"
    ctx.figures.append({"id": cid, "title": title, "figure": fig.to_json()})
    return {"chart_id": cid, "chart_type": ct, "x": x, "y": y, "points": int(len(df)),
            "status": "Chart created and shown to the user."}


# --------------------------------------------------------------------------
# Registry + JSON schemas (shared by the Claude and Gemini adapters)
# --------------------------------------------------------------------------

TOOL_FUNCS = {
    "get_database_schema": get_database_schema,
    "search_metadata": search_metadata,
    "execute_sql": execute_sql,
    "compute_metric": compute_metric,
    "verify_result": verify_result,
    "visualize_result": visualize_result,
}

TOOL_SPECS = [
    {"name": "get_database_schema",
     "description": "Return table and column names, types, keys and row counts for the FabInsight PostgreSQL database, plus notes about how the data is organised. Call this before writing SQL.",
     "parameters": {"type": "object", "properties": {
         "table_name": {"type": "string", "description": "Optional. A single table to describe."}}}},
    {"name": "search_metadata",
     "description": "Resolve plain-English references (machine letters, stage 1/2, segment, a demand profile like (0,6,0), an experiment folder name, 'more than 500 steps') to exact experiment_id and component_id values.",
     "parameters": {"type": "object", "properties": {
         "keywords": {"type": "string", "description": "Free text, e.g. 'machine E stage 1' or 'experiments with more than 500 steps'."}},
         "required": ["keywords"]}},
    {"name": "execute_sql",
     "description": "Run ONE read-only PostgreSQL SELECT (or WITH ... SELECT) statement. Returns a result_id plus the first rows. Use this for questions the compute_metric presets do not cover.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string", "description": "A single SELECT statement."}},
         "required": ["query"]}},
    {"name": "compute_metric",
     "description": "Derived analytics that are not stored as one column. metric: idle_pct | avg_turnaround | avg_throughput | throughput_trend | turnaround_trend | bottleneck_score (lowest = bottleneck) | jobs_summary (arrived vs solved, needs run_log) | cross_check (transducer vs run_log turnaround). Optional filters narrow the data. Returns a result_id.",
     "parameters": {"type": "object", "properties": {
         "metric": {"type": "string", "enum": list(METRICS)},
         "experiment": {"type": "string", "description": "Experiment folder name such as 12-18-6-1541, or its numeric experiment_id."},
         "machines": {"type": "array", "items": {"type": "string"}, "description": "Machine letters A-G."},
         "stage": {"type": "integer", "description": "1 or 2."},
         "segment": {"type": "string", "description": "Diffusion, Implantation or Lithography."},
         "min_total_steps": {"type": "integer", "description": "Only experiments with total_steps greater than this."},
         "group_by": {"type": "string", "enum": ["machine", "machine_stage", "experiment", "segment"], "description": "Default machine."},
         "limit": {"type": "integer"}},
         "required": ["metric"]}},
    {"name": "verify_result",
     "description": "Sanity-check a stored result (no negative turnaround, percentages within 0-100, solved <= arrived, transducer vs run_log agreement, empty results). Call it before giving the final answer. Returns passed true/false and any flags.",
     "parameters": {"type": "object", "properties": {
         "result_id": {"type": "string", "description": "Id returned by execute_sql or compute_metric. Defaults to the latest."},
         "constraints": {"type": "array", "items": {"type": "string"},
                         "description": "Optional extra rules: non_negative:col, range:col:lo:hi, le:colA:colB, no_nulls:col."}}}},
    {"name": "visualize_result",
     "description": "Draw a chart of a stored result and show it to the user. Use line for trends over time, bar for comparisons.",
     "parameters": {"type": "object", "properties": {
         "result_id": {"type": "string"},
         "chart_type": {"type": "string", "enum": ["line", "bar", "scatter"]},
         "x": {"type": "string"}, "y": {"type": "string"},
         "color": {"type": "string", "description": "Optional column that splits the series."},
         "title": {"type": "string"}}}},
]


def run_tool(ctx: ToolContext, name: str, args: dict) -> dict:
    fn = TOOL_FUNCS.get(name)
    if fn is None:
        return {"error": f"Unknown tool '{name}'."}
    try:
        return fn(ctx, **(args or {}))
    except TypeError as e:
        return {"error": f"Bad arguments for {name}: {e}"}
    except Exception as e:
        return {"error": f"{name} failed: {str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}"}


def to_json(obj) -> str:
    return json.dumps(obj, default=str)
