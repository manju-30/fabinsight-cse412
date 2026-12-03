"""The agent loop:  question -> LLM -> tool calls -> results -> LLM -> ... -> answer.

The loop is the same for every provider. It records a trace of every tool call
so the interface can show exactly what the agent did.
"""
import time
from dataclasses import dataclass, field
from . import config
from .tools import ToolContext, run_tool

SYSTEM_PROMPT = """You are FabInsight, an analyst assistant for a semiconductor fab simulation database (ACIMS Two-Stage Cascade Mini-Fab) stored in PostgreSQL. Users ask plain-English questions; you answer using ONLY the tools provided. You cannot see the database any other way and you can never modify it.

How to work:
1. If you are unsure of table or column names, call get_database_schema first. Do not guess column names.
2. Call search_metadata to turn machine letters, stages, segments, demand profiles like (0,6,0) or folder names into exact database identifiers.
3. Prefer compute_metric for idle time, turnaround, throughput, trends, bottlenecks, job counts and run-log cross checks. Use execute_sql (one read-only SELECT) for anything else.
4. ALWAYS call verify_result on the data you plan to report before answering. If it fails, say so and fix or explain the problem instead of presenting bad numbers.
5. Call visualize_result for trends over time (line) and for comparisons across several machines or experiments (bar).
6. Final answer: 2 to 6 plain sentences, or a short bullet list, with the actual numbers and the machine / experiment names. Do not paste long tables, the interface already shows them. State any caveat that matters (for example machines F and G are shared across stages, and run_log exists for only 5 of 18 experiments).

Facts: machines A to E exist in Stage 1 and Stage 2; F and G are shared. Idle percentage = idle time steps / all time steps. A LOW bottleneck_score (throughput per queued job) marks the bottleneck. Never invent numbers; if the data cannot answer the question, say so."""


@dataclass
class TurnResult:
    answer: str = ""
    trace: list = field(default_factory=list)        # [{tool, args, summary, seconds, error}]
    figures: list = field(default_factory=list)      # plotly json strings
    tables: list = field(default_factory=list)       # [{id, sql, columns, rows, truncated}]
    verification: dict = None
    provider: str = ""
    error: str = ""


def _summarize(name, result):
    if isinstance(result, dict) and "error" in result:
        return "Error: " + str(result["error"])[:200]
    if name == "get_database_schema":
        return f"{len(result.get('tables', []))} tables described"
    if name == "search_metadata":
        return (f"{len(result.get('experiments', []))} experiments, "
                f"{len(result.get('components', []))} components matched")
    if name in ("execute_sql", "compute_metric"):
        return f"{result.get('row_count', 0)} rows -> {result.get('result_id')}"
    if name == "verify_result":
        n = len(result.get("checks", []))
        return ("PASSED" if result.get("passed") else "FAILED") + f" ({n} checks)"
    if name == "visualize_result":
        return f"chart with {result.get('points', 0)} points"
    return "ok"


def run_agent(question: str, provider, history=None, on_step=None) -> TurnResult:
    """history: list of {"role": "user"|"assistant", "content": str} from earlier turns."""
    ctx = ToolContext()
    out = TurnResult(provider=getattr(provider, "label", "?"))
    try:
        convo = provider.start(history or [], question)
        final_text = ""
        for _ in range(config.MAX_AGENT_STEPS):
            reply = provider.complete(convo)
            if reply.text:
                final_text = reply.text
            if not reply.calls:
                break
            results = []
            for call in reply.calls:
                t0 = time.time()
                res = run_tool(ctx, call.name, call.args)
                dt = time.time() - t0
                results.append(res)
                step = {"tool": call.name, "args": call.args, "summary": _summarize(call.name, res),
                        "seconds": round(dt, 2), "error": isinstance(res, dict) and "error" in res}
                out.trace.append(step)
                if on_step:
                    on_step(step)
            provider.add_results(convo, reply.calls, results)
        else:
            final_text = (final_text + "\n\n(Stopped after the maximum number of tool steps.)").strip()
        out.answer = final_text or "I could not produce an answer for that question."
    except Exception as e:  # network, quota, bad key ...
        out.error = _friendly(e)
        out.answer = ""
    out.figures = [f["figure"] for f in ctx.figures]
    # show the tables of data-producing steps (latest first is the answer's source)
    for rid, res in ctx.results.items():
        out.tables.append({"id": rid, "sql": res.get("sql", ""), "columns": res["columns"],
                           "rows": res["rows"], "truncated": res.get("truncated", False),
                           "metric": res.get("metric")})
    out.verification = ctx.verifications[-1] if ctx.verifications else None
    return out


def _friendly(e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if "api key" in low or "401" in low or "authentication" in low or ("permission" in low and "denied" in low):
        return "The API key was rejected. Check the key in the sidebar."
    if "429" in low or "quota" in low or ("rate" in low and "limit" in low) or "resource_exhausted" in low:
        return "The model's rate limit or free quota was reached. Wait a minute and try again, or switch to Offline demo mode."
    if "503" in low or "unavailable" in low or "overloaded" in low or "high demand" in low:
        return "The model service is busy right now (the provider reported high demand). Wait a few seconds and ask again, try another model name, or switch to the offline demo planner."
    if "connect" in low or "timeout" in low or "network" in low:
        return "Could not reach the model API. Check your internet connection."
    if ("does not exist" in low or "not found" in low or "not_found" in low or "no longer available" in low or "404" in low) and "model" in low:
        return "That model name was not found. Change the model name in the sidebar."
    return "Something went wrong: " + msg.strip().splitlines()[0][:300]
