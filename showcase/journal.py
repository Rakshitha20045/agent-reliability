"""Read-only summaries for journal records shown in the showcase."""

from collections import defaultdict


def trace_input(event: dict) -> dict:
    fields = {}
    call = event.get("call")
    if isinstance(call, dict):
        fields.update(call)
    for key in (
        "intent",
        "proposed",
        "operation",
        "args",
        "action_input",
        "input",
        "requested_results",
        "query_present",
        "document_requested",
    ):
        if key in event and event[key] is not None:
            fields[key] = event[key]
    return fields


def journal_summary(records: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for row in records:
        arm = row.get("policy") or row.get("arm")
        if (
            isinstance(arm, str)
            and row.get("kind") in (None, "result")
            and row.get("status") == "executed"
        ):
            groups[arm].append(row)

    summary = []
    for arm, rows in sorted(groups.items()):
        grades = [
            grade
            for row in rows
            if isinstance(grade := row.get("success", row.get("correct")), bool)
        ]
        entry = {
            "Policy": arm,
            "Executed": len(rows),
            "Graded": len(grades),
            "Exact successes": sum(grades) if grades else None,
        }
        for key, label in (("input_tokens", "Input tokens"), ("output_tokens", "Output tokens")):
            observed = [value for row in rows if type(value := row.get(key)) is int and value >= 0]
            entry[label] = sum(observed) if observed else None
            entry[f"{label} recorded"] = len(observed)
        summary.append(entry)
    return summary


def recorded_result(row: dict) -> dict:
    return {
        key: row[key]
        for key in (
            "status",
            "verdict",
            "reason",
            "success",
            "correct",
            "answer",
            "expected",
            "calls",
            "latency_ms",
            "input_tokens",
            "output_tokens",
        )
        if key in row
    }
