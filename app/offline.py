"""Offline demo planner.

A rule-based stand-in for the LLM. It recognises the seven request types from the
Phase 1 proposal (Section 1.5), runs the same tools the real agent uses, and
writes the answer from the tool results. It exists so the application keeps
working when there is no API key, no internet or the free quota is used up.
It is NOT a language model: questions outside those request types get a polite
"I can't do that offline" message.
"""
import re
from .providers import ToolCall, Reply

_LETTER = r"[A-Ga-g]"


def _letters(q):
    out = []
    for m in re.finditer(r"\bmachines?\s+(" + _LETTER + r"(?:\s*(?:,|and|&|or|vs\.?|versus)\s*" + _LETTER + r"\b)*)", q, re.I):
        out += re.findall(r"\b(" + _LETTER + r")\b", m.group(1))
    for m in re.finditer(r"\b[A-G]\b", q):
        if m.start() == 0 and not re.match(r"[A-G]\s*(,|and\b|&|or\b|vs\b|versus\b)", q):
            continue
        out.append(m.group(0))
    seen = []
    for l in out:
        if l.upper() not in seen:
            seen.append(l.upper())
    return seen


def _stage(q):
    m = re.search(r"stage\s*([12])\b", q, re.I)
    return int(m.group(1)) if m else None


def _first(results, tool):
    for call, res in results:
        if call.name == tool and isinstance(res, dict) and "error" not in res:
            return res
    return None


def _fmt(x, nd=2):
    if isinstance(x, (int, float)):
        return f"{x:,.{nd}f}".rstrip("0").rstrip(".") if nd else f"{x:,.0f}"
    return str(x)


class OfflineProvider:
    label = "Offline demo planner"

    # ---- provider interface -------------------------------------------
    def start(self, history, question):
        return {"q": question, "steps": None, "i": 0, "results": []}

    def complete(self, convo):
        if convo["steps"] is None:
            convo["steps"], convo["compose"] = self._plan(convo["q"])
        if convo["i"] < len(convo["steps"]):
            step = convo["steps"][convo["i"]]
            convo["i"] += 1
            call = step(convo) if callable(step) else step
            if call is None:          # step decided it is not needed
                return self.complete(convo)
            return Reply("", [call])
        return Reply(convo["compose"](convo["results"]), [])

    def add_results(self, convo, calls, results):
        convo["results"] += list(zip(calls, results))

    # ---- planning -------------------------------------------------------
    def _plan(self, q):
        low = q.lower()
        folder = re.search(r"\b\d+-\d+-\d+-\d+\b", q)
        profile = re.search(r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", q)
        letters = _letters(q)
        stage = _stage(q)
        minsteps = re.search(r"(?:more than|over|above|greater than|>)\s*(\d+)\s*(?:simulation\s*)?steps", low)
        pct = re.search(r"(?:more than|over|above|greater than|>)\s*(\d+(?:\.\d+)?)\s*%", low)
        steps_n = int(minsteps.group(1)) if minsteps else None

        n = [0]
        def tc(name, args):
            n[0] += 1
            return ToolCall(f"off{n[0]}", name, args)

        def verify(convo):
            return tc("verify_result", {"result_id": "last"}) if _first(convo["results"], "compute_metric") else None
        # 7: transducer vs run log
        if ("run log" in low or "runlog" in low or "log" in low) and ("transducer" in low or "match" in low):
            def metric(convo):
                s = _first(convo["results"], "search_metadata")
                exps = (s or {}).get("experiments", [])
                folder_name = folder.group(0) if folder else (exps[0]["folder_name"] if exps else None)
                if profile and not folder_name:
                    return None            # nothing to compare: the profile matched no experiment
                args = {"metric": "cross_check"}
                if folder_name:
                    args["experiment"] = folder_name
                return tc("compute_metric", args)
            key = f"({profile.group(1)},{profile.group(2)},{profile.group(3)})" if profile else q
            steps = [tc("search_metadata", {"keywords": key}), metric, verify]
            return steps, (lambda r: self._c_crosscheck(r, profile.group(0) if profile else None))
        # 2: trends
        if ("trend" in low or "over time" in low) and ("throughput" in low or "turnaround" in low):
            name = "throughput_trend" if "throughput" in low else "turnaround_trend"
            args = {"metric": name}
            if folder:
                args["experiment"] = folder.group(0)
            if letters:
                args["machines"] = letters[:1]
            if stage:
                args["stage"] = stage
            if "experiment" not in args or "machines" not in args:
                return [], lambda r: ("For a trend I need a machine letter and an experiment folder, "
                                      "for example: show the throughput trend over time for machine E in experiment 12-18-6-1541.")
            steps = [tc("search_metadata", {"keywords": q}), tc("compute_metric", args), verify,
                     tc("visualize_result", {"result_id": "last", "chart_type": "line", "x": "time_step",
                                             "y": name.split("_")[0], "color": "machine"})]
            return steps, self._c_trend
        # 6 / 3: idle time
        if "idle" in low:
            args = {"metric": "idle_pct"}
            if letters and not pct:
                args["machines"] = letters
            if steps_n:
                args["min_total_steps"] = steps_n
            if stage:
                args["stage"] = stage
            steps = [tc("search_metadata", {"keywords": q}), tc("compute_metric", args), verify,
                     tc("visualize_result", {"result_id": "last", "chart_type": "bar", "x": "machine", "y": "idle_pct"})]
            thr = float(pct.group(1)) if pct else None
            return steps, (lambda r: self._c_idle(r, thr, letters, steps_n))
        # 5: bottleneck
        if "bottleneck" in low:
            args = {"metric": "bottleneck_score"}
            if stage:
                args["stage"] = stage
            steps = [tc("compute_metric", args), verify,
                     tc("visualize_result", {"result_id": "last", "chart_type": "bar", "x": "machine", "y": "bottleneck_score"})]
            return steps, (lambda r: self._c_bottleneck(r, stage))
        # 4: solved vs arrived
        if "solved" in low or "arrived" in low:
            steps = [tc("compute_metric", {"metric": "jobs_summary"}), verify,
                     tc("visualize_result", {"result_id": "last", "chart_type": "bar", "x": "experiment", "y": "solved_jobs"})]
            return steps, self._c_jobs
        # 1: turnaround / throughput by machine
        if "turnaround" in low or "throughput" in low:
            col = "turnaround" if "turnaround" in low else "throughput"
            steps = [tc("compute_metric", {"metric": f"avg_{col}", "limit": 7}), verify,
                     tc("visualize_result", {"result_id": "last", "chart_type": "bar", "x": "machine", "y": f"avg_{col}"})]
            return steps, (lambda r: self._c_top_machine(r, col))
        return [], lambda r: ("I'm running in offline demo mode, so I can only answer the seven example question types "
                              "(highest turnaround, throughput trend, idle comparison, most solved jobs, bottleneck, "
                              "machines idle above a percentage, and transducer vs run-log cross check). "
                              "Add a Claude or Gemini API key in the sidebar to ask anything.")

    # ---- answer writers ---------------------------------------------------
    def _verdict(self, results):
        v = _first(results, "verify_result")
        if not v:
            return ""
        return "" if v.get("passed") else " Warning: verification flagged " + "; ".join(v.get("flags", [])) + "."

    def _c_top_machine(self, results, col):
        m = _first(results, "compute_metric")
        if not m or not m["rows"]:
            return "No data came back for that question."
        key = f"avg_{col}"
        rows = m["rows"]
        top = rows[0]
        rest = ", ".join(f"{r['machine']} ({_fmt(r[key], 4 if col == 'throughput' else 1)})" for r in rows[1:4])
        return (f"Machine {top['machine']} has the highest average {col} across all 18 experiments: "
                f"{_fmt(top[key], 4 if col == 'throughput' else 1)} simulation time units"
                f"{'' if col == 'turnaround' else ' (jobs per time unit)'}. Next are {rest}."
                f"{self._verdict(results)}")

    def _c_trend(self, results):
        m = _first(results, "compute_metric")
        if not m or not m["rows"]:
            return "No readings came back for that machine and experiment."
        col = "throughput" if "throughput" in m["columns"] else "turnaround"
        series = {}
        for r in m["rows"]:
            series.setdefault(r["machine"], []).append(r)
        parts = []
        for name, rows in series.items():
            first, last = rows[0], rows[-1]
            peak = max(rows, key=lambda r: r[col] or 0)
            parts.append(f"{name}: {col} goes from {_fmt(first[col], 4)} at step {first['time_step']} to "
                         f"{_fmt(last[col], 4)} at step {last['time_step']} (peak {_fmt(peak[col], 4)})")
        return ("Here is the " + col + " trend, sampled about every " +
                f"{(series[next(iter(series))][1]['time_step'] - series[next(iter(series))][0]['time_step']) if len(next(iter(series.values()))) > 1 else 1}"
                " time steps. " + "; ".join(parts) + "." + self._verdict(results))

    def _c_idle(self, results, thr, letters, steps_n):
        m = _first(results, "compute_metric")
        if not m or not m["rows"]:
            return "No idle-time data came back for that question."
        rows = m["rows"]
        s = _first(results, "search_metadata")
        n_exp = len((s or {}).get("experiments", [])) if steps_n else None
        if thr is not None:
            hit = [r for r in rows if r["idle_pct"] > thr]
            if not hit:
                return f"No machine was idle more than {thr:g}% of the time."
            lst = ", ".join(f"{r['machine']} ({r['idle_pct']}%)" for r in hit)
            return (f"{len(hit)} of {len(rows)} machine letters were idle more than {thr:g}% of their recorded time steps, "
                    f"ranked from most to least idle: {lst}." + self._verdict(results))
        lst = " versus ".join(f"Machine {r['machine']} {r['idle_pct']}%" for r in rows)
        extra = f" across the {n_exp} experiments with more than {steps_n} simulation steps" if n_exp else ""
        top = rows[0]
        return (f"Idle time{extra}: {lst}. Machine {top['machine']} is idle the most "
                f"({top['idle_pct']}% of {_fmt(top['total_steps'], 0)} recorded time steps)." + self._verdict(results))

    def _c_bottleneck(self, results, stage):
        m = _first(results, "compute_metric")
        if not m or not m["rows"]:
            return "No bottleneck data came back."
        rows = m["rows"]
        b = rows[0]
        where = f" in Stage {stage}" if stage else ""
        others = ", ".join(f"{r['machine']} ({_fmt(r['bottleneck_score'], 6)})" for r in rows[1:3])
        return (f"The bottleneck{where} is {b['machine']}: average throughput {_fmt(b['avg_throughput'], 5)} against an average "
                f"queue of {_fmt(b['avg_queue_len'], 1)} jobs, a score of {_fmt(b['bottleneck_score'], 6)}, the lowest of the group. "
                f"Next lowest: {others}." + self._verdict(results))

    def _c_jobs(self, results):
        m = _first(results, "compute_metric")
        if not m or not m["rows"]:
            return "No run-log data came back."
        rows = m["rows"]
        best = rows[0]["solved_jobs"]
        tied = [r for r in rows if r["solved_jobs"] == best]
        names = ", ".join(r["experiment"] for r in tied)
        txt = (f"{names} {'tie' if len(tied) > 1 else 'produced the most solved jobs'} at {best} solved out of "
               f"{tied[0]['arrived_jobs']} arrived ({tied[0]['solved_pct']}%).")
        rest = [r for r in rows if r["solved_jobs"] != best]
        if rest:
            txt += " Others: " + ", ".join(f"{r['experiment']} solved {r['solved_jobs']} of {r['arrived_jobs']}" for r in rest) + "."
        return txt + " Only 5 experiments have a run log." + self._verdict(results)

    def _c_crosscheck(self, results, profile=None):
        m = _first(results, "compute_metric")
        if not m and profile:
            return f"No experiment has the demand profile {profile} (Pa, Pb, Tw)."
        if not m or not m["rows"]:
            return "That experiment has no run log, so there is nothing to compare (only 5 of 18 experiments have one)."
        lines = []
        for r in m["rows"]:
            same = r["transducer_turnaround"] == r["run_log_turnaround"]
            lines.append(f"{r['experiment']}: transducers {_fmt(r['transducer_turnaround'])}, run log {_fmt(r['run_log_turnaround'])} "
                         f"({'match' if same else 'differ'})")
        return "Average whole-factory turnaround, transducer readings vs the run log: " + "; ".join(lines) + "." + self._verdict(results)
