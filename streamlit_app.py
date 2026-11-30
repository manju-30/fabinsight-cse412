"""FabInsight: natural-language analytics over the ACIMS Two-Stage Mini-Fab database.

Run with:  streamlit run streamlit_app.py
"""
import os
import pandas as pd
import plotly.io as pio
import streamlit as st

from app import config, db, tools
from app.agent import run_agent, SYSTEM_PROMPT
from app.providers import make_provider

st.set_page_config(page_title="FabInsight", page_icon="assets/icon.png" if os.path.exists("assets/icon.png") else None,
                   layout="wide", initial_sidebar_state="expanded")

st.markdown("""
<style>
.block-container {padding-top: 1.6rem; max-width: 1250px;}
h1 {margin-bottom: 0;}
.subtitle {color:#5B6B76; margin: 0 0 1rem 0; font-size: 1.02rem;}
.pill {display:inline-block; padding:2px 10px; border-radius:999px; font-size:0.8rem; font-weight:600;}
.pill-ok {background:#E3F4EA; color:#146C3A;}
.pill-bad {background:#FDE8E6; color:#A12A1F;}
.pill-info {background:#E6F1F3; color:#0B5F68;}
.small {color:#5B6B76; font-size:0.85rem;}
div[data-testid="stMetric"] {background:#F3F6F8; border-radius:10px; padding:10px 14px;}
</style>""", unsafe_allow_html=True)

EXAMPLES = [
    "Which machine has the highest average turnaround time across all 18 experiments?",
    "Show the throughput trend over time for machine E in experiment 12-18-6-1541.",
    "Compare the percentage of idle time between machines A and B for experiments with more than 500 simulation steps.",
    "Which experiment configuration produced the most solved jobs in the cascade factory, and how does that compare to its arrived-job count?",
    "Find the bottleneck machine in Stage 2 of the two-stage cascade model, the one with the lowest throughput relative to its queue length.",
    "List all machines that spent more than 50% of their recorded time steps in the idle phase, ranked by idle percentage.",
    "For the (6,0,0) demand profile, what was the average turnaround time reported by each transducer, and does it match the summary in that experiment's run log?",
]
SHORT = ["Highest turnaround", "Throughput trend, machine E", "Idle time: A vs B", "Most solved jobs",
         "Stage 2 bottleneck", "Machines idle over 50%", "Transducer vs run log"]

ss = st.session_state
ss.setdefault("messages", [])
ss.setdefault("pending", None)
VIEWS = ["Ask FabInsight", "Dashboard", "Data Explorer", "Schema and Tools"]
ss.setdefault("view", VIEWS[0])


# ---------------------------------------------------------------- helpers
@st.cache_data(ttl=600, show_spinner=False)
def db_overview():
    out = {}
    for t in ["experiment", "component", "process_unit_state", "transducer_reading", "run_log"]:
        out[t] = db.run_query(f'SELECT COUNT(*) AS n FROM "{t}"', validate=False)["rows"][0]["n"]
    return out


@st.cache_data(ttl=600, show_spinner=False)
def metric_df(metric, **kw):
    ctx = tools.ToolContext()
    res = tools.compute_metric(ctx, metric, **kw)
    if "error" in res:
        return pd.DataFrame()
    return pd.DataFrame(ctx.results[res["result_id"]]["rows"])


@st.cache_data(ttl=600, show_spinner=False)
def table_names():
    return [r["table_name"] for r in db.run_query(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='public' "
        "AND table_type='BASE TABLE' ORDER BY table_name", validate=False)["rows"]]


@st.cache_data(ttl=600, show_spinner=False)
def experiment_list():
    return db.run_query("SELECT folder_name, total_steps FROM experiment ORDER BY folder_name", validate=False)["rows"]


def show_figure(fig_json, key):
    st.plotly_chart(pio.from_json(fig_json), width="stretch", key=key)


def show_turn(turn, idx):
    """Render one assistant answer: text, verification, charts, table, SQL, trace."""
    if turn.error:
        st.error(turn.error)
        return
    st.markdown(turn.answer)
    if turn.verification is not None:
        v = turn.verification
        n_ok = sum(1 for c in v["checks"] if c["status"] == "pass")
        if v["passed"]:
            st.markdown(f'<span class="pill pill-ok">Verified</span> <span class="small">{n_ok} sanity checks passed</span>',
                        unsafe_allow_html=True)
        else:
            st.markdown('<span class="pill pill-bad">Check failed</span> <span class="small">'
                        + "; ".join(v["flags"]) + "</span>", unsafe_allow_html=True)
    for i, fj in enumerate(turn.figures):
        show_figure(fj, f"fig_{idx}_{i}")
    data_tables = [t for t in turn.tables if t["rows"]]
    if data_tables:
        t = data_tables[-1]
        with st.expander(f"Data behind the answer ({len(t['rows'])} rows)", expanded=False):
            st.dataframe(pd.DataFrame(t["rows"]), width="stretch", hide_index=True)
            if t["truncated"]:
                st.caption(f"Only the first {config.MAX_ROWS} rows are shown.")
    if turn.tables:
        with st.expander("SQL that was run", expanded=False):
            for t in turn.tables:
                st.code(t["sql"], language="sql")
    if turn.trace:
        with st.expander(f"Agent steps ({len(turn.trace)} tool calls)", expanded=False):
            for n, s in enumerate(turn.trace, 1):
                flag = "x" if s["error"] else "ok"
                args = ", ".join(f"{k}={v!r}" for k, v in s["args"].items()) if s["args"] else ""
                st.markdown(f"**{n}. `{s['tool']}`** ({s['seconds']}s)  \n"
                            f"<span class='small'>{args[:300]}</span>  \n"
                            f"{'⚠️ ' if s['error'] else ''}{s['summary']}", unsafe_allow_html=True)


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.markdown("### FabInsight")
    st.caption("Ask questions about the Two-Stage Mini-Fab simulation in plain English.")
    st.markdown("**Answer engine**")
    engine = st.radio("Answer engine", ["Offline demo planner", "Claude", "Gemini"], label_visibility="collapsed",
                      help="Claude and Gemini need an API key. The offline planner needs none but only "
                           "understands the seven example question types.")
    api_key, model = "", ""
    if engine != "Offline demo planner":
        env_name = "ANTHROPIC_API_KEY" if engine == "Claude" else "GEMINI_API_KEY"
        default_key = os.getenv(env_name, "") or (os.getenv("GOOGLE_API_KEY", "") if engine == "Gemini" else "")
        api_key = st.text_input(f"{engine} API key", value=default_key, type="password",
                                help=f"Or set the {env_name} environment variable before starting the app.")
        model = st.text_input("Model", value=config.DEFAULT_MODELS[engine])
        if not api_key:
            st.warning("Enter an API key, or switch to the offline planner.")
    else:
        st.caption("No LLM is used in this mode. Rules pick the tools and write the answer.")

    st.markdown("**Example questions**")
    for label, q in zip(SHORT, EXAMPLES):
        if st.button(label, key="ex_" + label, width="stretch"):
            ss.pending = q
            ss.view = VIEWS[0]
    if st.button("Clear conversation", width="stretch"):
        ss.messages = []
        st.rerun()

    st.divider()
    try:
        ov = db_overview()
        db.get_conn()
        st.markdown(f'<span class="pill pill-ok">Database connected</span>', unsafe_allow_html=True)
        st.caption(f"{ov['experiment']} experiments, {ov['process_unit_state'] + ov['transducer_reading'] + ov['run_log']:,} data rows. "
                   f"Role: {db.role_in_use} (read-only session).")
    except Exception as e:
        st.markdown('<span class="pill pill-bad">Database unavailable</span>', unsafe_allow_html=True)
        st.caption(str(e).splitlines()[0][:160])
        st.stop()
    st.caption(config.ATTRIBUTION)

# ---------------------------------------------------------------- header
st.markdown("# FabInsight")
st.markdown('<p class="subtitle">Natural-language analytics for the ACIMS Two-Stage Cascade Mini-Fab simulation data</p>',
            unsafe_allow_html=True)

view = st.segmented_control("View", VIEWS, key="view", label_visibility="collapsed", selection_mode="single") or VIEWS[0]

# ---------------------------------------------------------------- chat tab
if view == VIEWS[0]:
    typed = st.chat_input("Ask about machines, idle time, turnaround, throughput, bottlenecks...")
    question = typed or ss.pending
    ss.pending = None
    if not ss.messages and not question:
        st.markdown("##### Try a question")
        st.markdown("Type below, or click one of the example questions in the sidebar. The agent picks the tools, "
                    "queries the PostgreSQL database, verifies the numbers and explains the result.")
        c1, c2, c3 = st.columns(3)
        c1.metric("Experiments", ov["experiment"])
        c2.metric("Components", ov["component"])
        c3.metric("Data rows", f"{ov['process_unit_state'] + ov['transducer_reading'] + ov['run_log']:,}")

    for i, m in enumerate(ss.messages):
        with st.chat_message(m["role"]):
            if m["role"] == "user":
                st.markdown(m["content"])
            else:
                show_turn(m["turn"], i)
                st.caption(f"Answered by: {m['turn'].provider}")

    if question:
        with st.chat_message("user"):
            st.markdown(question)
        history = [{"role": m["role"], "content": m["content"] if m["role"] == "user" else m["turn"].answer}
                   for m in ss.messages[-6:]]
        ss.messages.append({"role": "user", "content": question})
        with st.chat_message("assistant"):
            if engine != "Offline demo planner" and not api_key:
                st.error("Enter an API key in the sidebar, or switch to the offline planner.")
                ss.messages.pop()
            else:
                provider = make_provider("Offline" if engine == "Offline demo planner" else engine,
                                         api_key, model, SYSTEM_PROMPT)
                with st.status("Agent is working...", expanded=True) as status:
                    def on_step(s):
                        st.write(f"{'⚠️' if s['error'] else '✔'} `{s['tool']}`: {s['summary']}")
                    turn = run_agent(question, provider, history, on_step)
                    status.update(label="Done" if not turn.error else "Stopped", state="complete" if not turn.error else "error",
                                  expanded=False)
                show_turn(turn, len(ss.messages))
                st.caption(f"Answered by: {turn.provider}")
                ss.messages.append({"role": "assistant", "turn": turn})

# ---------------------------------------------------------------- dashboard tab
if view == VIEWS[1]:
    import plotly.express as px
    st.markdown("##### Factory overview")
    st.caption("Computed live from the database with the same tools the agent uses.")
    c1, c2 = st.columns(2)
    idle = metric_df("idle_pct")
    if not idle.empty:
        fig = px.bar(idle, x="machine", y="idle_pct", title="Idle time by machine (% of time steps)",
                     color_discrete_sequence=["#0E7C86"], text="idle_pct")
        fig.update_layout(template="plotly_white", margin=dict(l=30, r=10, t=50, b=30), yaxis_exponentformat="none", yaxis_range=[0, 100])
        c1.plotly_chart(fig, width="stretch", key="dash_idle")
    ta = metric_df("avg_turnaround", limit=12)
    if not ta.empty:
        fig = px.bar(ta, x="machine", y="avg_turnaround", title="Average turnaround by machine",
                     color_discrete_sequence=["#D9822B"])
        fig.update_layout(template="plotly_white", margin=dict(l=30, r=10, t=50, b=30), yaxis_exponentformat="none")
        c2.plotly_chart(fig, width="stretch", key="dash_ta")
    c3, c4 = st.columns(2)
    bn = metric_df("bottleneck_score", stage=2)
    if not bn.empty:
        fig = px.bar(bn, x="machine", y="bottleneck_score", title="Stage 2 bottleneck score (lowest = bottleneck)",
                     color_discrete_sequence=["#6A5ACD"])
        fig.update_layout(template="plotly_white", margin=dict(l=30, r=10, t=50, b=30), yaxis_exponentformat="none")
        c3.plotly_chart(fig, width="stretch", key="dash_bn")
    jobs = metric_df("jobs_summary")
    if not jobs.empty:
        j = jobs.melt(id_vars="experiment", value_vars=["arrived_jobs", "solved_jobs"], var_name="kind", value_name="jobs")
        fig = px.bar(j, x="experiment", y="jobs", color="kind", barmode="group", title="Arrived vs solved jobs (experiments with a run log)",
                     color_discrete_sequence=["#9AA8B2", "#0E7C86"])
        fig.update_layout(template="plotly_white", margin=dict(l=30, r=10, t=50, b=30), yaxis_exponentformat="none", legend_title_text="")
        c4.plotly_chart(fig, width="stretch", key="dash_jobs")

    st.markdown("##### Trend explorer")
    exps = experiment_list()
    t1, t2, t3, t4 = st.columns([2, 1, 1, 1])
    exp_name = t1.selectbox("Experiment", [e["folder_name"] for e in exps],
                            index=[e["folder_name"] for e in exps].index("12-18-6-1541"))
    mach = t2.selectbox("Machine", list("ABCDEFG"), index=4)
    what = t3.radio("Metric", ["throughput", "turnaround"], horizontal=True)
    t4.caption("Sampled to about 60 points.")
    trend = metric_df(f"{what}_trend", experiment=exp_name, machines=[mach])
    if trend.empty:
        st.info("No readings for that machine in this experiment.")
    else:
        fig = px.line(trend, x="time_step", y=what, color="machine", title=f"{what.title()} of machine {mach} in {exp_name}",
                      color_discrete_sequence=["#0E7C86", "#D9822B"])
        fig.update_layout(template="plotly_white", margin=dict(l=30, r=10, t=50, b=30), yaxis_exponentformat="none", legend_title_text="")
        st.plotly_chart(fig, width="stretch", key="dash_trend")

# ---------------------------------------------------------------- data explorer
if view == VIEWS[2]:
    st.markdown("##### Browse the database tables")
    st.caption("Read-only view of the ten tables created in Phase 2.")
    d1, d2, d3 = st.columns([2, 2, 1])
    tbl = d1.selectbox("Table", table_names(), index=table_names().index("experiment"))
    exps = experiment_list()
    exp_filter = None
    if tbl in ("process_unit_state", "transducer_reading", "run_log"):
        exp_filter = d2.selectbox("Experiment", ["All"] + [e["folder_name"] for e in exps])
    limit = d3.number_input("Rows", min_value=10, max_value=500, value=100, step=10)
    sql = f'SELECT t.* FROM "{tbl}" t'
    params = None
    if exp_filter and exp_filter != "All":
        sql += " JOIN experiment e ON e.experiment_id = t.experiment_id WHERE e.folder_name = %s"
        params = (exp_filter,)
    sql += f" ORDER BY 1 LIMIT {int(limit)}"
    res = db.run_query(sql, params, max_rows=int(limit), validate=False)
    n_total = db.run_query(f'SELECT COUNT(*) AS n FROM "{tbl}"', validate=False)["rows"][0]["n"]
    st.caption(f"Showing {res['row_count']} of {n_total:,} rows in `{tbl}`.")
    df = pd.DataFrame(res["rows"])
    st.dataframe(df, width="stretch", hide_index=True, height=420)
    st.download_button("Download these rows as CSV", df.to_csv(index=False), file_name=f"{tbl}.csv", mime="text/csv")

# ---------------------------------------------------------------- schema + tools
if view == VIEWS[3]:
    left, right = st.columns([3, 2])
    with left:
        st.markdown("##### Entity-relationship diagram")
        if os.path.exists("assets/er_diagram.png"):
            st.image("assets/er_diagram.png", caption="ER diagram from the Phase 1 proposal. Phase 2 turned it into 10 PostgreSQL "
                     "tables and refined some column names, so the table list below is the final schema.")
        st.markdown("##### Tables")
        schema = tools.get_database_schema(tools.ToolContext())
        for t in schema["tables"]:
            with st.expander(f"{t['table']}  ({t['row_count']:,} rows)"):
                st.markdown("Primary key: `" + ", ".join(t["primary_key"]) + "`")
                if t["foreign_keys"]:
                    st.markdown("Foreign keys: " + ", ".join(f"`{f}`" for f in t["foreign_keys"]))
                st.code("\n".join(t["columns"]), language="text")
    with right:
        st.markdown("##### How the agent works")
        st.markdown("`User question` → `LLM agent` → `tool call` → `PostgreSQL (read-only)` → `verify_result` → `LLM agent` → `answer + chart`")
        st.markdown("The language model never touches PostgreSQL directly. It can only call these six tools:")
        for s in tools.TOOL_SPECS:
            st.markdown(f"**`{s['name']}`**  \n<span class='small'>{s['description']}</span>", unsafe_allow_html=True)
        st.markdown("<span class='small'>All queries run in a read-only transaction with a "
                    f"{config.STATEMENT_TIMEOUT_MS // 1000}-second timeout, and only a single SELECT statement is accepted.</span>",
                    unsafe_allow_html=True)
