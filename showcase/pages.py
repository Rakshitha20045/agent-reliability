"""Pages for the Streamlit engineering showcase."""

import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import altair as alt
import pandas as pd
import streamlit as st

from agent_reliability.eval.demo import run_comparison
from showcase.data_access import parse_trace, rate, read_json, read_trace, words
from showcase.flow import graph
from showcase.journal import journal_summary, recorded_result

LINKS = {}
COHORTS = {
    "RetryRealistic": (
        "retryrealistic",
        "rr-enhanced-live",
        "Adapted read-only SQL. Monitor is the baseline; the original write and report tasks are outside scope.",
        {"Archived live": "rr-archived-main", "Offline audit": "rr-offline-main"},
    ),
    "ToolMisuseBench": (
        "toolmisusebench",
        "toolmisuse-enhanced-live",
        "The official grader scores retrieval tasks in the simulator. The native retrieval agent is the baseline.",
        {
            "Fixed policies": "toolmisuse-deterministic",
            "Historical live pilot": "toolmisuse-historical-pilot",
            "Historical live batch 1": "toolmisuse-historical-batch1",
            "Historical live batch 2": "toolmisuse-historical-batch2",
        },
    ),
}
SCENARIOS = {
    "Missing rows": ("omit_30", "REST returns 14 of 20 records with a success status."),
    "Clean read": ("clean", "REST returns all 20 records."),
    "Wrong value": ("wrong_value", "REST returns 20 records, but one quantity changes."),
    "Transient timeout": ("timeout", "The first REST page request times out."),
    "Invalid response": ("invalid_schema", "A REST row fails schema validation."),
    "Persistent outage": ("persistent", "Both page retrieval paths time out."),
}
SAVED = {
    "Missing records": ("results/validation/examples.jsonl", 1),
    "Clean read": ("results/validation/examples.jsonl", 2),
    "Persistent outage": ("results/validation/examples.jsonl", 3),
    "Wrong answer": ("results/validation/examples.jsonl", 4),
    "Pagination fault": ("results/validation/examples.jsonl", 5),
    "Replanning after an unsuccessful attempt": ("examples/traces/dynamic-recovery.jsonl", 1),
    "Saved GPT-OSS-120B execution": ("examples/traces/live-llm-execution.jsonl", 1),
}


def source(name):
    return read_json(f"evidence/summaries/{name}.json")


def overview():
    st.html("""
    <style>
    [class*="st-key-overview-"] h2 { font-size:1.48rem; }
    [class*="st-key-overview-"] [data-testid="stCaptionContainer"] { opacity:1 !important; }
    [class*="st-key-overview-"] [data-testid="stCaptionContainer"] p {
        color:#61554e; font-size:.93rem;
    }
    .st-key-overview-recovery h3 { font-size:1.2rem; }
    .st-key-overview-evaluation h3 { font-size:clamp(1.12rem,2vw,1.45rem); }
    .st-key-overview-evaluation [data-testid="stColumn"] {
        background:#FFFDFA; border-color:#E2DAD2; border-radius:.5rem;
    }
    .st-key-overview-capabilities [data-testid="stMarkdownContainer"] p {
        font-size:1.06rem;
    }
    .arl-recovery-flow {
        display:grid; grid-template-columns:minmax(0,1fr) auto minmax(0,1fr) auto minmax(0,1fr);
        align-items:center; gap:.7rem;
    }
    .arl-recovery-flow .stage { min-width:0; background:#FFFDFA; padding:.55rem .65rem; }
    .arl-recovery-flow .label { display:block; font-size:.95rem; color:#332E2B; }
    .arl-recovery-flow strong { font-size:1.9rem; line-height:1.25; color:#694A47; }
    .arl-recovery-flow .missing { border-inline-start:3px solid #A66B21; }
    .arl-recovery-flow .verified { border-inline-start:3px solid #347153; }
    .arl-recovery-flow .missing strong { color:#865214; }
    .arl-recovery-flow .verified strong { color:#286145; }
    .arl-recovery-flow .arrow { color:#694A47; font-size:1.25rem; text-align:center; }
    @media(max-width:600px) {
        .arl-recovery-flow { grid-template-columns:minmax(0,1fr); gap:.15rem; }
        .arl-recovery-flow .arrow { justify-self:start; margin-inline-start:.7rem; rotate:90deg; }
    }
    </style>
    """)
    st.title("Verify tool results before answering")
    st.write(
        "A tool can report success and still return incomplete data. The framework checks the result, "
        "recovers missing records when possible, and withholds unverifiable answers."
    )
    with st.container(horizontal=True, gap="small"):
        if st.button("Watch a saved recovery", type="primary", icon=":material/play_arrow:"):
            st.switch_page(LINKS["execution"])
        if st.button("Explore benchmarks", icon=":material/arrow_forward:", icon_position="right"):
            st.switch_page(LINKS["benchmarks"])

    path, index = SAVED["Missing records"]
    trace = read_trace(path)[index]["trace"]
    first = next(
        e["rows"] for e in trace if e["event"] == "tool" and e.get("purpose") == "retrieve"
    )
    verified = next(e["after_rows"] for e in trace if e["event"] == "reconciled")
    with st.container(key="overview-recovery", border=True):
        st.subheader(f"A successful read missed {verified - first:,} records")
        st.caption("Saved controlled retail execution · France, January 2011")
        st.html(f"""
        <div class="arl-recovery-flow" role="group" aria-label="Saved recovery sequence">
          <div class="stage"><span class="label">First REST response</span><strong>{first:,}</strong></div>
          <span class="arrow" aria-hidden="true">→</span>
          <div class="stage missing"><span class="label">Missing records</span>
            <strong>{verified - first:,}</strong></div>
          <span class="arrow" aria-hidden="true">→</span>
          <div class="stage verified"><span class="label">Verified after recovery</span>
            <strong>{verified:,}</strong></div>
        </div>
        """)

    with st.container(key="overview-evaluation"):
        st.subheader("Evaluation at a glance")
        dataset, retry, misuse = st.columns(3, gap="small", border=True)
        with dataset:
            st.caption("Source dataset")
            st.markdown(f"### {read_json('data/profile.json')['rows']['count']:,} records")
            st.caption("UCI Online Retail II workbook")
        for column, benchmark, name, scope in (
            (retry, "RetryRealistic", "rr-enhanced-live", "Adapted read-only SQL · 60 pairs"),
            (
                misuse,
                "ToolMisuseBench",
                "toolmisuse-enhanced-live",
                "Live retrieval · 98 of 324 eligible pairs",
            ),
        ):
            comparison = source(name)["comparisons"][0]
            baseline, framework = (
                comparison[f"{policy}_metrics"]["accuracy"] for policy in ("baseline", "framework")
            )
            increase = framework["value"] - baseline["value"]
            with column:
                st.caption(f"{benchmark} · Baseline → Framework")
                st.markdown(
                    f"### {baseline['numerator']}/{baseline['denominator']} "
                    f"→ {framework['numerator']}/{framework['denominator']}"
                )
                st.caption(f"**+{increase * 100:.1f} percentage points** in task completion")
                st.caption(scope)

    with st.container(key="overview-capabilities"):
        st.subheader("What the framework does")
        capabilities = (
            (
                ":material/shield:",
                "Interception and monitoring",
                "Check each tool call and record what the tool returns.",
            ),
            (
                ":material/troubleshoot:",
                "Detection and diagnosis",
                "Check for missing or inconsistent data and identify the likely cause.",
            ),
            (
                ":material/alt_route:",
                "Dynamic recovery",
                "Retry, fetch missing records, or switch tools when the evidence supports it.",
            ),
            (
                ":material/task_alt:",
                "Response validation",
                "Check the final answer against the verified records.",
            ),
            (
                ":material/timer:",
                "Execution control",
                "Limit tool calls, retries, and time so a run can stop safely.",
            ),
            (
                ":material/receipt_long:",
                "Evaluation and observability",
                "Record what happened and grade the results of test runs.",
            ),
        )
        for offset in (0, 3):
            for col, (icon, title, description) in zip(
                st.columns(3, gap="medium"), capabilities[offset : offset + 3], strict=True
            ):
                col.markdown(f"**{icon} {title}**")
                col.caption(description)
        st.page_link(
            LINKS["architecture"],
            label="See the system architecture",
            icon=":material/arrow_forward:",
        )


def architecture():
    st.title("System Architecture")
    st.write("Select a component to see what it receives, what it does, and where the data goes.")
    graph()
    st.caption(
        "In model-enabled runs, the LLM proposes the first tool and drafts an answer. "
        "The framework enforces scope, chooses recovery actions, and verifies the result."
    )
    st.page_link(LINKS["execution"], label="See these components in an execution")


def saved_runs():
    chosen = st.selectbox(
        "Saved execution", SAVED.keys(), help="Playing back a saved run does not call a model."
    )
    path, index = SAVED[chosen]
    records = read_trace(path)
    manifest, record = records[0], records[index]
    st.caption(
        f"{manifest.get('model', manifest.get('execution', 'Recorded execution'))} · {record['case']} · {words(record['fault'])} · {record['policy']}"
    )
    if chosen == "Missing records":
        st.write(
            "List retail records for France in January 2011. REST returned 473 of 675 rows and reported success. Trusting it would silently omit 202 rows."
        )
    elif chosen.startswith("Replanning"):
        st.write(
            "Watch how an unsuccessful first recovery attempt produces a new diagnosis and another plan."
        )
    with st.expander("Recorded result"):
        st.write(
            f"**{words(record.get('verdict')).capitalize()}** · {words(record.get('reason', 'Reason unavailable'))}"
        )
        if record.get("answer"):
            st.json(record["answer"])
    graph(record["trace"], label="Recorded retail execution", selection=(path, index))


def controlled():
    scenario = st.selectbox(
        "Test scenario", SCENARIOS.keys(), on_change=st.session_state.pop, args=("comparison", None)
    )
    fault, description = SCENARIOS[scenario]
    st.write(description)
    st.caption("Synthetic fixture · No API key or PostgreSQL")
    if st.button("Run comparison", type="primary"):
        with st.spinner("Running both policies…"):
            st.session_state.comparison = (scenario, run_comparison(fault))
            st.session_state.comparison_id = uuid4().hex
    current, results = st.session_state.get("comparison", (None, None))
    if current != scenario:
        return
    names = ["Accept the tool result (B1)", "Check and recover (B5)"]
    for col, name, run in zip(st.columns(2), names, results, strict=True):
        value = run["answer"]
        col.metric(
            name,
            "No answer" if value is None else f"{value} records",
            help="The expected outcome is 20 records with unchanged values.",
        )
        grade = (
            "Exact match"
            if run["exact"]
            else "Incomplete task"
            if value is None
            else "Wrong result"
        )
        col.caption(f"{grade} · {words(run['reason'])} · {run['calls'].get('tool', 0)} tool calls")
    choice = st.radio("Trace to visualize", names, index=1, horizontal=True)
    graph(
        results[names.index(choice)]["trace"],
        label="Fresh controlled execution",
        selection=(st.session_state.get("comparison_id"), scenario, choice),
    )


def uploaded():
    file = st.file_uploader("Saved JSONL", type=["jsonl"])
    configured = os.environ.get("RELIABILITY_DEMO_RESULTS")
    if not file and not configured:
        st.info("Upload saved execution events or a JSONL run journal.")
        return
    try:
        content = file.getvalue() if file else Path(configured).read_bytes()
        rows = parse_trace(content)
    except (OSError, ValueError):
        st.error("The selected input is not a readable JSONL trace.")
        return
    manifest = next((r for r in rows if r.get("kind") == "manifest"), {})
    provenance = manifest.get("model") or manifest.get("execution")
    if isinstance(provenance, str):
        st.caption(provenance)
    summary = journal_summary(rows)
    if summary:
        st.subheader("Journal summary")
        st.dataframe(pd.DataFrame(summary), hide_index=True, placeholder="—")
        st.caption(
            "Token totals sum recorded values. Coverage columns show how many executions reported tokens."
        )
    runs = [r for r in rows if isinstance(r.get("trace"), list)]
    index = None
    if runs:
        index = st.selectbox(
            "Run",
            range(len(runs)),
            format_func=lambda i: (
                f"{runs[i].get('case', runs[i].get('scenario', f'Run {i + 1}'))} · "
                f"{runs[i].get('policy') or runs[i].get('arm') or 'Policy unavailable'}"
            ),
        )
        selected = recorded_result(runs[index])
        if selected:
            with st.expander("Selected run result", expanded=True):
                status = selected.get("verdict") or selected.get("status")
                if status is not None:
                    st.write(f"**{words(status).capitalize()}**")
                st.json(selected, expanded=1)
        rows = [row for row in runs[index]["trace"] if isinstance(row, dict)]
    else:
        rows = [row for row in rows if "event" in row]
    if rows:
        graph(rows, label="Uploaded event trace", selection=(sha256(content).hexdigest(), index))
    else:
        st.info("No execution events were found.")


def execution():
    st.title("Interactive Execution Lab")
    st.write(
        "Play a saved run, run a controlled test, or upload a JSONL trace. Use Next to step through decisions and Technical Details to see recorded inputs."
    )
    modes = ["Explore a saved run", "Run a new controlled test", "Open a trace file"]
    mode = st.radio(
        "Execution mode",
        modes,
        horizontal=True,
        index=2 if os.environ.get("RELIABILITY_DEMO_RESULTS") else 0,
    )
    [saved_runs, controlled, uploaded][modes.index(mode)]()
    st.page_link(LINKS["benchmarks"], label="Compare external benchmark results")


def playback(benchmark, rows):
    indexed = {(r["scenario"], r["condition"], r["seed"], r["policy"]): r for r in rows}
    selected = []
    for case in read_json("showcase/data/external-playback.json")[benchmark]:
        key = (case["scenario"], case["condition"], case["seed"])
        if all(
            (*key, a["policy"]) in indexed
            and indexed[(*key, a["policy"])]["correct"] == a["correct"]
            for a in case["arms"]
        ):
            selected.append(case)
    if not selected:
        st.info("No published trace is available for this selection.")
        return

    def label(i):
        c = selected[i]
        grades = " → ".join("passed" if a["correct"] else "unsuccessful" for a in c["arms"])
        return f"{condition_label(c['condition'])} · {grades} · case {i + 1}"

    index = st.selectbox("Recorded comparison", range(len(selected)), format_func=label)
    case = selected[index]
    st.caption(f"{case['scenario']} · seed {case['seed']} · sanitized saved evidence")
    labels = []
    for col, arm, role in zip(
        st.columns(2, border=True), case["arms"], ("Baseline", "Framework"), strict=True
    ):
        labels.append(f"{words(arm['policy']).capitalize()} · {words(arm['provenance'])}")
        col.metric(
            f"{role} · {labels[-1]}",
            "Passed" if arm["correct"] else "Unsuccessful",
            help=words(arm["outcome_reason_code"] or "Outcome reason not recorded"),
        )
    arm = case["arms"][labels.index(st.radio("Playback arm", labels, horizontal=True))]
    streams = {"Executed actions": arm["trace"]}
    if arm["framework_events"]:
        streams["Framework decisions"] = arm["framework_events"]
    stream = (
        st.radio("Recorded stream", streams.keys(), horizontal=True)
        if len(streams) > 1
        else next(iter(streams))
    )
    st.caption(
        "The benchmark diagram highlights the role responsible for each recorded event. Separately captured streams keep their own order."
    )
    graph(
        streams[stream],
        profile=benchmark,
        label=f"Recorded {stream.lower()}",
        selection=(
            benchmark,
            case["scenario"],
            case["condition"],
            case["seed"],
            arm["policy"],
            stream,
        ),
    )


def benchmark_scores(summary):
    coverage = summary["coverage"]
    st.write(
        f"**Coverage:** {coverage['observed_scenarios']} of {coverage['target_scenarios']} planned pairs."
    )
    if not summary.get("comparisons"):
        st.info("This cohort does not provide a paired comparison.")
        return
    comparison = summary["comparisons"][0]
    keys = ("baseline_metrics", "framework_metrics")
    for col, key, policy in zip(
        st.columns(2, border=True), keys, ("baseline", "framework"), strict=True
    ):
        arm = comparison[key]
        col.metric(
            f"{policy.capitalize()} · {words(comparison[policy]).capitalize()}",
            rate(arm["accuracy"]),
        )
        col.caption(f"Observed fault detection: {rate(arm['detection_recall'])}")
    recovery = comparison.get("matched_recovery") or {}
    st.write(
        f"**Matched recovery:** {rate(recovery.get('baseline'))} → {rate(recovery.get('framework'))}"
    )
    outcome_options = {
        "Task completion": [comparison[k]["accuracy"] for k in keys],
        "Observed fault detection": [comparison[k]["detection_recall"] for k in keys],
        "Matched recovery": [recovery.get("baseline"), recovery.get("framework")],
    }
    outcome = st.selectbox(
        "Outcome measure",
        outcome_options.keys(),
        help="Matched recovery counts only executed pairs that experienced the same fault.",
    )
    rates = outcome_options[outcome]
    if all(r is not None for r in rates):
        names = [words(comparison[k]).capitalize() for k in ("baseline", "framework")]
        bars(names, [r["value"] * 100 for r in rates], f"{outcome} (%)")
        st.caption(" · ".join(f"{name}: {rate(r)}" for name, r in zip(names, rates, strict=True)))
    else:
        st.caption("This outcome is unavailable for one or both arms.")


def benchmark_resources(summary, benchmark, latest):
    if not summary.get("comparisons"):
        st.info("This cohort does not provide paired resource measurements.")
        return
    comparison = summary["comparisons"][0]
    keys = ("baseline_metrics", "framework_metrics")
    if latest and benchmark == "ToolMisuseBench":
        usage = summary["fresh_comparison"]
        st.caption(
            "Resource comparison uses 79 fresh pairs. The 98-pair accuracy panel includes 19 reused native arms."
        )
    elif latest:
        usage = summary["historical_execution_usage_comparison"][0]
        st.caption(
            "Resource comparison uses recorded historical Monitor consumption and the enhanced runs."
        )
    else:
        usage = comparison
    options = {
        "Model requests": "api_requests",
        "Tokens processed": "total_tokens",
        "Estimated cost (USD)": "estimated_usd",
        "Active median (ms)": "latency_ms",
        "Paced median (ms)": "paced_latency_ms",
    }
    metric = st.selectbox(
        "Resource measure",
        options.keys(),
        help="Active timing excludes deliberate pacing; paced timing includes it. Cost is a usage estimate.",
    )
    field = options[metric]
    measures = []
    for key in keys:
        arm = usage[key]
        if field.endswith("_ms"):
            measure = (arm.get("latency", {}).get(field) or {}).get("median") or {}
        else:
            measure = arm.get("estimated_usage", {}).get(field) or {}
        measures.append(measure)
    if all(m.get("value") is not None for m in measures):
        names = [words(usage[k]).capitalize() for k in ("baseline", "framework")]
        bars(names, [m["value"] for m in measures], metric)
        st.caption(
            " · ".join(
                f"{n}: {m['value']} across {m['observed_arms']} observed arms"
                for n, m in zip(names, measures, strict=True)
            )
        )
    else:
        st.info("This measure is unavailable for one or both arms.")


def bars(labels, values, name, *, show_values=False):
    chart = alt.Chart(
        alt.Data(
            values=[
                {
                    "group": label,
                    "value": value,
                    "display": str(value) if show_values else f"{value:.5g}",
                }
                for label, value in zip(labels, values, strict=True)
            ]
        )
    )
    scale = alt.Scale(domain=[0, 100]) if name.endswith("(%)") else alt.Scale(zero=True)
    height = 60 + len(labels) * 35
    st.altair_chart(
        chart.mark_bar(cornerRadiusEnd=5, size=23)
        .encode(
            y=alt.Y("group:N", sort=labels, title=None, axis=alt.Axis(labelLimit=230)),
            x=alt.X("value:Q", title=name, scale=scale, axis=alt.Axis(tickCount=5)),
            color=alt.Color(
                "group:N",
                scale=alt.Scale(
                    domain=labels,
                    range=(
                        ["#AE9387", "#694A47"]
                        if len(labels) == 2
                        else ["#AE9387", "#694A47"] * ((len(labels) + 1) // 2)
                    ),
                ),
                legend=None,
            ),
            tooltip=[
                alt.Tooltip("group:N", title="Group"),
                alt.Tooltip("display:N", title=name),
            ],
        )
        .properties(height=height)
        .configure_view(stroke=None),
        width="stretch",
        height=height,
        theme=None,
    )
    if show_values:
        st.caption(
            " · ".join(f"{label}: {value}" for label, value in zip(labels, values, strict=True))
        )


def benchmarks():
    st.title("Benchmark Explorer")
    st.write("Choose a study to compare results and open recorded examples.")
    benchmark = st.radio("Benchmark", COHORTS.keys(), horizontal=True)
    folder, latest, scope, history = COHORTS[benchmark]
    st.write(scope)
    st.caption("Comparisons read Baseline → Framework.")
    cohorts = {"Latest live comparison": latest, **history}
    selected = st.selectbox("Evaluation cohort", cohorts.keys())
    name = cohorts[selected]
    rows = read_json(f"evidence/outcomes/{folder}/{name}.json")
    results, resources, scenarios = st.tabs(
        ["Results", "Resource efficiency", "Scenario playback"], on_change="rerun"
    )
    if results.open:
        with results:
            benchmark_scores(source(name))
            case_grades(rows)
    if resources.open:
        with resources:
            benchmark_resources(source(name), benchmark, name == latest)
    if scenarios.open:
        with scenarios:
            if name == latest:
                playback(benchmark, rows)
            else:
                st.caption("Curated playback is available in the latest live comparison.")


def condition_label(condition):
    return "Authorization" if condition == "authz" else words(condition)


def case_grades(rows):
    with st.expander("Case grades"):
        condition = st.selectbox(
            "Failure category",
            ["All", *sorted({r["condition"] for r in rows})],
            format_func=condition_label,
        )
        grade = st.selectbox("Grade", ["All", "Passed", "Unsuccessful", "Unavailable"])
        grades = {"Passed": True, "Unsuccessful": False, "Unavailable": None}
        matched = [
            r
            for r in rows
            if (condition == "All" or r["condition"] == condition)
            and (grade == "All" or r["correct"] is grades[grade])
        ]
        st.caption(f"{len(matched)} policy-arm records. A pair contains two arms.")
        if matched:
            st.dataframe(
                [
                    {
                        k: r[k]
                        for k in (
                            "scenario",
                            "condition",
                            "seed",
                            "policy",
                            "verdict",
                            "provenance",
                        )
                    }
                    for r in matched
                ],
                hide_index=True,
            )


def integrity():
    st.title("Independent Source Integrity")
    st.write(
        "REST and SQL can agree because both read the same database. An independent workbook reference can expose an error shared by both."
    )
    graph(profile="integrity", label="Shared database and independent workbook paths")
    comp = source("source-integrity")["comparisons"][0]
    for col, key, label in zip(
        st.columns(2),
        ("baseline_metrics", "framework_metrics"),
        ("Without source verification", "With source verification"),
        strict=True,
    ):
        col.metric(f"{label} · unsafe cases detected", rate(comp[key]["detection_recall"]))
        col.caption(f"Clean false flags: {rate(comp[key]['clean_false_positive_rate'])}")
    cases = read_json("evidence/outcomes/source-integrity/source-integrity.json")
    st.subheader("Evaluated cases")
    chosen = st.selectbox(
        "Evaluated integrity case",
        list(dict.fromkeys(r["scenario"] for r in cases)),
        format_func=words,
    )
    matched = [row for row in cases if row["scenario"] == chosen]
    for col, row in zip(st.columns(2, border=True), matched, strict=True):
        col.metric(
            "With source verification"
            if row["policy"] == "source_on"
            else "Without source verification",
            words(row["verdict"]).capitalize(),
        )
        if row["outcome_reason_code"]:
            col.caption(words(row["outcome_reason_code"]))
    st.subheader("Verification overhead")
    campaigns = source("source-integrity-overhead")["campaigns"]
    campaign = st.selectbox("Measurement run", campaigns, format_func=lambda c: c["campaign"])
    bars(
        ["Without source verification", "With source verification"],
        campaign["healthy_ms"],
        "Healthy check median (ms)",
        show_values=True,
    )
    st.caption(
        "When the workbook reference reveals a discrepancy, the framework can withhold "
        "the answer. The database is left as recorded."
    )


def engineering():
    st.title("Engineering & Performance")
    st.write("Follow the issue, implemented response, and evidence used to validate it.")
    challenges = {
        "Silent omissions": (
            "A successful page can silently omit rows.",
            "Scoped evidence, diagnosis, targeted reads or fallback.",
            "Saved retail recovery and fixture regression tests.",
        ),
        "Repeated or unavailable actions": (
            "Retries may repeat a failure or exceed call limits.",
            "Gateway budgets and eligibility checks for recovery.",
            "Persistent-outage and budget-limit tests.",
        ),
        "Shared snapshot errors": (
            "Two retrieval paths can agree on incomplete data.",
            "Independent workbook comparison and safe withholding.",
            "Controlled integrity cases and separate overhead measurements.",
        ),
    }
    challenge = st.selectbox("Engineering challenge", challenges.keys())
    for col, label, detail in zip(
        st.columns(3, border=True),
        ("Root cause", "Implemented change", "Regression evidence"),
        challenges[challenge],
        strict=True,
    ):
        col.markdown(f"**{label}**")
        col.caption(detail)
    st.page_link(LINKS["integrity"], label="Inspect integrity cases and overhead")
    profile = read_json("showcase/data/profiling.json")
    st.subheader("Offline profiling")
    st.caption(profile["environment"])
    choice = st.selectbox(
        "Measured workload", profile["workloads"], format_func=lambda r: r["title"]
    )
    bars(choice["settings"], choice["values"], choice["unit"], show_values=True)
    st.write(choice["note"])
    st.subheader("Live Execution Resource Usage")
    sample = profile["live_sample"]
    cpu, memory = st.columns(2, border=True)
    cpu.metric("Sampled CPU time", f"{sample['cpu_seconds']:.2f} s")
    memory.metric("Peak sampled working set", f"{sample['peak_working_set_mib']:.2f} MiB")
    st.caption(
        f"ToolMisuseBench monitoring window · {sample['fresh_arms']} fresh arms, including "
        f"{sample['matched_pairs']} matched pairs. Counters omit unsampled boundaries "
        "and cannot establish full-arm CPU savings."
    )
