"""Map recorded events to the implemented architecture without inventing events."""

import json

import streamlit as st

from showcase.data_access import ROOT, words
from showcase.journal import trace_input
from showcase.layouts import INTEGRITY, RETRY_REALISTIC, TOOL_MISUSE

NODES = {
    "intent": ("Reviewed intent", "The requested operation and filters enter the workflow."),
    "model": (
        "Model / fixture agent",
        "Proposes a tool and can draft a typed answer. The fixture uses a scripted proposal.",
    ),
    "workflow": ("LangGraph workflow", "Coordinates tool choice, retrieval, and finalization."),
    "gateway": ("Tool gateway", "Checks authorized actions, repeated calls and execution budgets."),
    "rest": ("REST", "Returns scoped pages or evidence through the FastAPI path."),
    "sql": ("Direct SQL", "Runs scoped queries through the restricted read-only role."),
    "store": ("PostgreSQL", "Provides the shared snapshot used by both retrieval paths."),
    "verify": (
        "Verify & diagnose",
        "Compares observations with evidence and classifies discrepancies.",
    ),
    "reference": (
        "Workbook reference",
        "Provides independent scoped counts and fingerprints when enabled.",
    ),
    "plan": (
        "Recovery planner",
        "Filters candidate actions against eligibility and budgets, then ranks eligible actions.",
    ),
    "answer": (
        "Validate / finish",
        "Checks the proposed answer against the verified collection or returns a stop verdict.",
    ),
    "events": (
        "Trace & evaluation",
        "Records observable actions and verdicts used to inspect runs and grade evaluations.",
    ),
}
EVENTS = {
    "intent": ("intent", "Review the request", "The request defines what the tool may read."),
    "tool_selection": (
        "workflow",
        "Select the starting tool",
        "The workflow connects the proposal to a registered tool.",
    ),
    "transition": ("workflow", "Enter the next phase", "The runtime records a workflow boundary."),
    "tool": (
        "gateway",
        "Observe a tool response",
        "The result or error is evidence for the next decision.",
    ),
    "monitor_step": (
        "model",
        "Advance the Monitor run",
        "The archived Monitor journal records this checkpoint.",
    ),
    "evidence_accepted": (
        "verify",
        "Accept verification evidence",
        "This observation can be compared with the retrieved collection.",
    ),
    "diagnosis": (
        "verify",
        "Diagnose the collection",
        "The verdict and cause determine whether recovery is needed.",
    ),
    "source_integrity": (
        "reference",
        "Compare source integrity",
        "A workbook reference can reveal errors common to both database paths.",
    ),
    "plan": (
        "plan",
        "Choose a recovery strategy",
        "Only eligible actions enter the ranked list. Rejected candidates appear only when logged.",
    ),
    "strategy_blocked": (
        "plan",
        "Block a recovery strategy",
        "The runtime prevents an unavailable or disallowed action.",
    ),
    "budget_stop": (
        "gateway",
        "Enforce a budget stop",
        "The call would exceed an execution limit.",
    ),
    "blocked_repeat": ("gateway", "Block a repeated call", "Repeated attempts are bounded."),
    "denied": (
        "gateway",
        "Deny the tool action",
        "The tool action did not pass the gateway check.",
    ),
    "recovery": (
        "plan",
        "Record recovery",
        "The adapter logged its recovery decision in a separate event stream.",
    ),
    "validated": (
        "verify",
        "Record validation",
        "The benchmark adapter logged which validation was available.",
    ),
    "backoff": (
        "plan",
        "Wait before retrying",
        "The runtime records a delay before another attempt.",
    ),
    "reconciled": (
        "verify",
        "Recheck the recovered collection",
        "The runtime records how the collection changed after recovery.",
    ),
    "answer_validation": (
        "answer",
        "Validate the final answer",
        "The verified collection is used to check the answer.",
    ),
    "outcome": (
        "answer",
        "Finish the run",
        "The recorded verdict states whether the workflow completed or stopped.",
    ),
}
TRANSITIONS = {
    "choose": "model",
    "retrieve": "gateway",
    "verification": "verify",
    "recovery_planning": "plan",
    "final_answer": "answer",
}


def frames(events: list[dict], *, external: bool = False) -> list[dict]:
    output = []
    state = {}
    latest_diagnosis = None
    for event in events:
        kind = event.get("event")
        kind = kind if isinstance(kind, str) else "record"
        node, title, why = EVENTS.get(
            kind, ("events", words(kind).capitalize(), "This event was recorded by the runner.")
        )
        call = event.get("call")
        call = call if isinstance(call, dict) else {}
        path = []
        if kind == "monitor_step":
            decision = event.get("decision")
            if decision == "answer_vetoed":
                title = "Monitor vetoes the proposed answer"
                why = "The archived record marks the draft as vetoed. The draft itself is private."
            elif decision == "final_answer_submitted":
                title = "Monitor submits its answer"
                why = "The journal records a final answer for grading. Its contents are private."
            elif event.get("action") == "scoped_read":
                title = f"Monitor requests {event.get('operation', 'a scoped read')}"
                why = "Monitor uses the scoped SQL tool to inspect the adapted fixture."
                path = ["model", "gateway"]
        if kind == "transition":
            phase = event.get("node")
            node = TRANSITIONS.get(phase, node)
            title = {
                "choose": "Choose a tool",
                "retrieve": "Read the requested records",
                "verification": "Check the result",
                "recovery_planning": "Consider recovery options",
                "final_answer": "Prepare the final answer",
            }.get(phase, "Continue the workflow")
        if kind == "intent" and not external:
            path = ["intent", "workflow"]
        if kind == "tool":
            tool = call.get("tool")
            if tool in ("rest", "sql") and not external:
                purpose = event.get("purpose")
                origin = {"recovery": ["plan"], "evidence": ["verify"]}.get(purpose, [])
                path = [*origin, "gateway", tool, "gateway", "verify"]
            action = call.get("action") or event.get("action")
            if action:
                title = {
                    "search_docs": "Search for documents",
                    "get_doc": "Retrieve a document",
                }.get(action, f"Tool response · {words(action)}")
            if external:
                path = ["gateway", "store", "gateway"]
        if kind == "tool_selection" and not external:
            path = ["model", "workflow", "gateway"]
        if kind == "plan":
            action = event.get("selected")
            explanation = {
                "fallback": "Switch to the alternate retrieval path, then verify the collection again.",
                "targeted": "Fetch the identified missing records, then verify the collection again.",
                "continue": "Read the remaining pages, then verify the collection again.",
                "retry": "Retry the eligible read, then verify the response.",
            }.get(action)
            if explanation:
                why = explanation
        if not external and kind == "plan":
            path = ["verify", "plan"]
        if not external and kind == "reconciled":
            path = ["gateway", "verify"]
        if not external and kind in {"answer_validation", "outcome"}:
            path = ["verify", "answer", "events"]
        if kind == "tool" and not external:
            if event.get("purpose") == "retrieve" and "First page" not in state:
                if type(event.get("rows")) is int:
                    state["First page"] = f"{event['rows']} records"
            if event.get("purpose") == "evidence" and type(event.get("count")) is int:
                state["Evidence count"] = f"{event['count']} records"
        if kind == "plan":
            state["Recovery"] = words(event.get("selected") or "No eligible action")
        if kind == "diagnosis" and event.get("verdict"):
            state["Verification"] = words(event["verdict"])
            latest_diagnosis = {
                k: event[k] for k in ("verdict", "cause", "rows") if event.get(k) is not None
            }
        if kind == "reconciled" and type(event.get("after_rows")) is int:
            state["Reconciled collection"] = f"{event['after_rows']} records"
            if type(event.get("before_rows")) is int:
                state.setdefault("Initial collection", f"{event['before_rows']} records")
        if kind == "outcome" and event.get("verdict"):
            state["Outcome"] = words(event["verdict"])
        details = {k: v for k, v in event.items() if k != "trace_id"}
        result = {
            k: v
            for k, v in details.items()
            if k
            in {
                "rows",
                "count",
                "status",
                "cause",
                "selected",
                "verdict",
                "reason",
                "before_rows",
                "after_rows",
                "completeness",
                "strategy",
                "error_code",
                "result_count",
                "document_returned",
                "decision",
                "observation_available",
            }
            and v is not None
        }
        evidence = {
            k: v
            for k, v in details.items()
            if k
            in {
                "count",
                "rows",
                "digest",
                "source",
                "confidence",
                "candidates",
                "strategies",
                "tool_event_seq",
                "observed_count",
                "expected_count",
            }
            and v is not None
        }
        output.append(
            {
                "node": node,
                "path": path,
                "title": title,
                "why": why,
                "input": trace_input(event)
                or (
                    {"prior diagnosis": latest_diagnosis}
                    if kind == "plan" and latest_diagnosis
                    else None
                ),
                "result": result,
                "evidence": evidence,
                "detail": details,
                "ranked": [
                    {**option, "score": option["estimated_calls"] - option["benefit"]}
                    for option in (event.get("strategies") or [])
                    if isinstance(option, dict)
                    and type(option.get("estimated_calls")) in (int, float)
                    and type(option.get("benefit")) in (int, float)
                ]
                if kind == "plan"
                else [],
                "state": state.copy(),
            }
        )
    return output


def graph(events=None, *, profile=None, label="Interactive architecture", selection=None) -> None:
    external = profile in ("RetryRealistic", "ToolMisuseBench")
    nodes, diagram = {
        "RetryRealistic": RETRY_REALISTIC,
        "ToolMisuseBench": TOOL_MISUSE,
        "integrity": INTEGRITY,
    }.get(profile, (NODES, None))
    playback = frames(events or [], external=external)
    for frame in playback:
        if frame["node"] not in nodes:
            frame["node"] = "events"
        frame["path"] = [node for node in frame["path"] if node in nodes]
    data = json.dumps(
        {
            "nodes": nodes,
            "frames": playback,
            "label": label,
            "diagram": diagram,
            "selection": selection,
        }
    )
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    html = (ROOT / "showcase/flow.html").read_text(encoding="utf-8")
    document = html.replace("__FLOW_DATA__", data)
    if hasattr(st, "iframe"):
        st.iframe(document, tab_index=0, alt=label)
    else:
        st.components.v1.html(document, height=840 if events else 560, scrolling=True, tab_index=0)
