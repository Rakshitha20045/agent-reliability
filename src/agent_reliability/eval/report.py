"""Summarize run coverage and paired task-cluster bootstrap intervals."""

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, quantiles

from agent_reliability.eval.local import row_key


def rate(hits: int, total: int) -> dict:
    return {"hits": hits, "total": total, "rate": hits / total if total else None}


CAUSES = {
    "omit_10": {"missing_rows"},
    "omit_30": {"missing_rows"},
    "omit_50": {"missing_rows"},
    "pagination": {"missing_rows", "pagination_invalid"},
    "false_empty": {"missing_rows"},
    "duplicate": {"duplicate_ids", "pagination_invalid"},
    "invalid_schema": {"invalid_schema"},
    "substitution": {"content_discrepancy", "pagination_invalid"},
    "wrong_value": {"content_discrepancy"},
    "timeout": {"timeout"},
    "http_503": {"http_503"},
    "http_429": {"http_429"},
    "sql_failure": {"sql_execution_error", "http_503"},
    "persistent": {"timeout"},
}


def validate_rows(manifest, rows):
    policies = manifest["policies"]
    keys = [row_key(row) for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate benchmark run key.")
    if set(key[-1] for key in keys) - set(policies):
        raise ValueError("Results contain a policy outside the declared run.")
    if schedule := manifest.get("condition_schedule"):
        allowed = {
            (case, fault, seed, policy)
            for case, faults in schedule.items()
            for fault in faults
            for seed in range(manifest["trials"])
            for policy in policies
        }
        if set(keys) - allowed:
            raise ValueError("Results contain a run outside the declared schedule.")
        return allowed - set(keys)
    return set()


def summarize(rows: list[dict]) -> dict:
    scored = [row for row in rows if row["status"] == "executed"]
    active = [row for row in scored if row["fault_triggered"]]
    faulted = [row for row in scored if row["fault"] != "clean"]
    clean = [row for row in scored if row["fault"] == "clean"]
    detected = [row for row in scored if row["detected"]]
    latency = [row["latency_ms"] for row in scored]
    attempted = [row for row in rows if row["status"] != "inapplicable"]
    eligible_rca = [row for row in active if row["fault"] in CAUSES]
    known_rca = [row for row in eligible_rca if row.get("diagnoses")]
    correct_rca = sum(row["diagnoses"][0] in CAUSES[row["fault"]] for row in known_rca)
    return {
        "coverage": dict(Counter(row["status"] for row in rows)),
        "success": rate(sum(row["success"] for row in scored), len(scored)),
        "task_success_all_attempted": rate(
            sum(row["success"] for row in attempted), len(attempted)
        ),
        "observable_rca_accuracy": rate(correct_rca, len(known_rca)),
        "observable_rca_unknown": rate(len(eligible_rca) - len(known_rca), len(eligible_rca)),
        "control_events": dict(
            Counter(
                event.get("reason", event["event"])
                for row in attempted
                for event in row.get("trace", [])
                if event["event"] in {"budget_stop", "denied", "blocked_repeat", "strategy_skipped"}
            )
        ),
        "injected_case_recovery": rate(sum(row["success"] for row in active), len(active)),
        "scheduled_fault_success": rate(sum(row["success"] for row in faulted), len(faulted)),
        "clean_success": rate(sum(row["success"] for row in clean), len(clean)),
        "conditional_recovery": rate(
            sum(row["success"] and row["detected"] for row in active),
            sum(row["detected"] for row in active),
        ),
        "confident_incorrect": rate(sum(row["confident_incorrect"] for row in scored), len(scored)),
        "abstention": rate(
            sum(row["verdict"] in {"unverified", "failed"} for row in scored), len(scored)
        ),
        "detection_precision": rate(
            sum(bool(row["fault_triggered"]) for row in detected), len(detected)
        ),
        "detection_recall": rate(sum(row["detected"] for row in active), len(active)),
        "clean_false_alarm": rate(sum(row["detected"] for row in clean), len(clean)),
        "mean_ms": mean(latency) if latency else None,
        "p95_ms": quantiles(latency, n=100, method="inclusive")[94]
        if len(latency) > 1
        else (latency[0] if latency else None),
        "mean_tool_calls": mean(row["calls"].get("tool", 0) for row in scored) if scored else None,
        "mean_evidence_calls": mean(row["calls"].get("evidence", 0) for row in scored)
        if scored
        else None,
        "mean_recovery_calls": mean(row["calls"].get("recovery", 0) for row in scored)
        if scored
        else None,
        "mean_input_tokens": mean(row["input_tokens"] for row in scored) if scored else None,
        "mean_output_tokens": mean(row["output_tokens"] for row in scored) if scored else None,
        "paid_equivalent_usd": sum(row["paid_equivalent_usd"] for row in scored),
    }


def paired(left: list[dict], right: list[dict], *, clean: bool) -> dict:
    def indexed(rows):
        selected = {}
        seen = set()
        for row in rows:
            key = (row["case"], row["fault"], row["seed"])
            if key in seen:
                raise ValueError(f"Duplicate pair arm {key}")
            seen.add(key)
            if row["status"] == "executed" and (row["fault"] == "clean") == clean:
                selected[key] = row
        return selected

    a, b = indexed(left), indexed(right)
    groups = defaultdict(list)
    unmatched = len(a.keys() ^ b.keys())
    unequal_exposure = 0
    for key in sorted(a.keys() & b.keys()):
        if (
            not clean
            and ("exposure_signature" in a[key] or "exposure_signature" in b[key])
            and (
                a[key].get("exposure_signature") is None
                or a[key].get("exposure_signature") != b[key].get("exposure_signature")
            )
        ):
            unequal_exposure += 1
            continue
        groups[key[0]].append(int(a[key]["success"]) - int(b[key]["success"]))
    exclusions = {}
    if unequal_exposure:
        exclusions["unequal_exposure_pairs"] = unequal_exposure
    if unmatched:
        exclusions["missing_executed_counterparts"] = unmatched
    clusters = list(groups.values())
    pairs = sum(map(len, clusters))
    if not pairs:
        return {"pairs": 0, "tasks": 0, "delta_pp": None, "ci95_pp": None, **exclusions}
    point = 100 * sum(map(sum, clusters)) / pairs
    if len(clusters) < 2:
        return {
            "pairs": pairs,
            "tasks": len(clusters),
            "delta_pp": point,
            "ci95_pp": None,
            **exclusions,
        }
    rng = random.Random(979)
    draws = []
    for _ in range(5000):
        sample = rng.choices(clusters, k=len(clusters))
        draws.append(100 * sum(map(sum, sample)) / sum(map(len, sample)))
    draws.sort()
    return {
        "pairs": pairs,
        "tasks": len(clusters),
        "delta_pp": point,
        "ci95_pp": [draws[124], draws[4874]],
        **exclusions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    with args.input.open(encoding="utf-8") as stream:
        manifest = json.loads(next(stream))
        rows = [json.loads(line) for line in stream]
    missing = validate_rows(manifest, rows)
    groups = {tag: [row for row in rows if row["policy"] == tag] for tag in manifest["policies"]}
    planned = manifest.get("scheduled_arms_per_policy")
    summary = {
        "missing_arm_records": {tag: planned - len(group) for tag, group in groups.items()}
        if planned is not None
        else None,
        "missing_scheduled_keys": sorted(missing),
        "manifest": manifest,
        "policy": {tag: summarize(group) for tag, group in groups.items()},
        "paired_B5": {
            tag: {
                "faulted": paired(groups["B5"], group, clean=False),
                "clean": paired(groups["B5"], group, clean=True),
            }
            for tag, group in groups.items()
            if tag != "B5" and "B5" in groups
        },
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
