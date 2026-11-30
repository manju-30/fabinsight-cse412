"""Automated checks for the FabInsight tools, safety rules and offline agent.
Run from the project root:   pytest -q
Needs the database from db/setup_db.sh."""
import os, sys
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import db, tools
from app.agent import run_agent
from app.providers import make_provider


@pytest.fixture()
def ctx():
    return tools.ToolContext()


# ---------------- safety: the agent is read-only --------------------------
@pytest.mark.parametrize("bad", [
    "DELETE FROM experiment", "UPDATE experiment SET demand_pa = 1", "DROP TABLE experiment",
    "INSERT INTO experiment VALUES (1)", "SELECT 1; DROP TABLE experiment", "TRUNCATE run_log",
    "SELECT pg_sleep(30)", "COPY experiment TO '/tmp/x'", "WITH x AS (DELETE FROM run_log RETURNING *) SELECT * FROM x"])
def test_validator_blocks_writes(bad):
    with pytest.raises(ValueError):
        db.validate_select(bad)


def test_validator_allows_select_and_cte():
    assert db.validate_select("SELECT 1;") == "SELECT 1"
    assert db.validate_select("WITH a AS (SELECT 1) SELECT * FROM a").startswith("WITH")
    # a forbidden word inside a string literal is fine
    db.validate_select("SELECT * FROM experiment WHERE folder_name = 'update me'")


def test_database_session_is_read_only_even_without_validator():
    conn = db.get_conn()
    with conn.cursor() as cur:
        with pytest.raises(Exception) as e:
            cur.execute("DELETE FROM experiment")
    assert "read-only" in str(e.value).lower()


# ---------------- tool 1: get_database_schema -----------------------------
def test_schema_lists_ten_tables(ctx):
    s = tools.get_database_schema(ctx)
    names = {t["table"] for t in s["tables"]}
    assert len(names) == 10 and {"experiment", "component", "machine", "transducer_reading", "run_log"} <= names
    one = tools.get_database_schema(ctx, "machine")["tables"][0]
    assert one["primary_key"] == ["component_id"] and any("process_unit" in f for f in one["foreign_keys"])


# ---------------- tool 2: search_metadata ----------------------------------
def test_search_folder_and_machine(ctx):
    r = tools.search_metadata(ctx, "machine E in 12-18-6-1541")
    assert [e["folder_name"] for e in r["experiments"]] == ["12-18-6-1541"]
    assert {c["display_name"] for c in r["components"]} == {"Machine E (Stage 1)", "Machine E (Stage 2)"}


def test_search_demand_profile_and_steps(ctx):
    assert [e["folder_name"] for e in tools.search_metadata(ctx, "(6,0,0) demand profile")["experiments"]] == ["6-0-0-235"]
    r = tools.search_metadata(ctx, "experiments with more than 500 simulation steps")
    assert len(r["experiments"]) == 12 and all(e["total_steps"] > 500 for e in r["experiments"])


def test_search_stage_segment(ctx):
    r = tools.search_metadata(ctx, "stage 2 lithography")
    assert {c["stage"] for c in r["components"]} == {2} and {c["segment"] for c in r["components"]} == {"Lithography"}


# ---------------- tool 3: execute_sql --------------------------------------
def test_execute_sql_ok_and_error(ctx):
    r = tools.execute_sql(ctx, "SELECT COUNT(*) AS n FROM experiment")
    assert r["rows"][0]["n"] == 18 and r["result_id"] in ctx.results
    assert "error" in tools.execute_sql(ctx, "DELETE FROM experiment")
    assert "error" in tools.execute_sql(ctx, "SELECT nope FROM experiment")


# ---------------- tool 4: compute_metric (matches the Phase 2 report) ------
def test_idle_pct_matches_phase2(ctx):
    r = tools.compute_metric(ctx, "idle_pct")
    got = {x["machine"]: x["idle_pct"] for x in r["rows"]}
    assert got == {"D": 92.1, "C": 81.2, "G": 69.7, "F": 68.2, "E": 56.7, "B": 56.2, "A": 50.2}


def test_idle_a_vs_b_over_500_steps(ctx):
    r = tools.compute_metric(ctx, "idle_pct", machines=["A", "B"], min_total_steps=500)
    assert {x["machine"]: x["idle_pct"] for x in r["rows"]} == {"A": 45.9, "B": 52.3}


def test_bottleneck_stage2_is_E(ctx):
    r = tools.compute_metric(ctx, "bottleneck_score", stage=2)
    assert r["rows"][0]["machine"] == "Machine E (Stage 2)"


def test_cross_check_matches(ctx):
    r = tools.compute_metric(ctx, "cross_check", experiment="6-0-0-235")
    assert r["rows"][0]["transducer_turnaround"] == r["rows"][0]["run_log_turnaround"] == 2222.09


def test_trend_has_sampled_points(ctx):
    r = tools.compute_metric(ctx, "throughput_trend", experiment="12-18-6-1541", machines=["E"], stage=1)
    assert r["row_count"] == 60 and r["rows"][0]["time_step"] == 0


def test_compute_metric_errors(ctx):
    assert "error" in tools.compute_metric(ctx, "nonsense")
    assert "error" in tools.compute_metric(ctx, "throughput_trend")


# ---------------- tool 5: verify_result -------------------------------------
def test_verify_passes_good_data(ctx):
    tools.compute_metric(ctx, "idle_pct")
    assert tools.verify_result(ctx, "last")["passed"]


def test_verify_catches_bad_data(ctx):
    rid = ctx.store({"columns": ["machine", "avg_turnaround", "idle_pct", "solved_jobs", "arrived_jobs"],
                     "rows": [{"machine": "A", "avg_turnaround": -5, "idle_pct": 140, "solved_jobs": 9, "arrived_jobs": 3}],
                     "row_count": 1})
    v = tools.verify_result(ctx, rid)
    assert not v["passed"] and len(v["flags"]) == 3
    assert not tools.verify_result(ctx, ctx.store({"columns": ["x"], "rows": [], "row_count": 0}))["passed"]


def test_verify_custom_constraint(ctx):
    rid = ctx.store({"columns": ["v"], "rows": [{"v": 5}], "row_count": 1})
    assert not tools.verify_result(ctx, rid, ["range:v:0:3"])["passed"]


# ---------------- tool 6: visualize_result ----------------------------------
def test_visualize(ctx):
    tools.compute_metric(ctx, "idle_pct")
    c = tools.visualize_result(ctx, "last", "bar", x="machine", y="idle_pct")
    assert c["points"] == 7 and len(ctx.figures) == 1
    assert "error" in tools.visualize_result(ToolCtx(), "last")


def ToolCtx():
    return tools.ToolContext()


# ---------------- agent loop with the offline planner ------------------------
QUESTIONS = [
    ("Which machine has the highest average turnaround time across all 18 experiments?", "Machine A", ["compute_metric", "verify_result", "visualize_result"]),
    ("Show the throughput trend over time for machine E in experiment 12-18-6-1541.", "Machine E (Stage 1)", ["search_metadata", "compute_metric", "verify_result", "visualize_result"]),
    ("Compare the percentage of idle time between machines A and B for experiments with more than 500 simulation steps.", "52.3%", ["search_metadata", "compute_metric", "verify_result", "visualize_result"]),
    ("Which experiment configuration produced the most solved jobs in the cascade factory, and how does that compare to its arrived-job count?", "36 solved out of 36", ["compute_metric", "verify_result", "visualize_result"]),
    ("Find the bottleneck machine in Stage 2 of the two-stage cascade model, the one with the lowest throughput relative to its queue length.", "Machine E (Stage 2)", ["compute_metric", "verify_result", "visualize_result"]),
    ("List all machines that spent more than 50% of their recorded time steps in the idle phase, ranked by idle percentage.", "D (92.1%)", ["search_metadata", "compute_metric", "verify_result", "visualize_result"]),
    ("For the (6,0,0) demand profile, what was the average turnaround time reported by each transducer, and does it match the summary in that experiment's run log?", "2,222.09", ["search_metadata", "compute_metric", "verify_result"]),
]


@pytest.mark.parametrize("q,expect,tool_names", QUESTIONS)
def test_offline_agent_answers_proposal_questions(q, expect, tool_names):
    r = run_agent(q, make_provider("Offline"))
    assert not r.error
    assert expect in r.answer
    assert [t["tool"] for t in r.trace] == tool_names
    assert r.verification and r.verification["passed"]


def test_offline_agent_declines_unknown_question():
    r = run_agent("What is the weather in Tempe?", make_provider("Offline"))
    assert "offline demo mode" in r.answer and r.trace == []
