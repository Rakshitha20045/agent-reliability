"""Summarize all external trials and matched exposure comparisons."""

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, quantiles

from agent_reliability.eval.external.journal import journal_state, read_journal, trial_key


def fraction(hits, total):
    return {"hits": hits, "total": total, "rate": hits / total if total else None}


def summary(rows):
    scored = [row for row in rows if row["status"] == "executed"]
    exposed = [row for row in scored if row["fault_exposed"]]
    clean = [row for row in scored if row.get("fault") in {"none", "clean"}]
    detected = [row for row in scored if row["detected"]]
    latencies = [row["latency_ms"] for row in scored]
    return {
        "coverage": dict(Counter(row["status"] for row in rows)),
        "task_success_all": fraction(sum(bool(row.get("success")) for row in scored), len(rows)),
        "correct_recovery": fraction(sum(row["recovered"] for row in exposed), len(exposed)),
        "detection_precision": fraction(
            sum(row["fault_exposed"] for row in detected), len(detected)
        ),
        "detection_recall": fraction(sum(row["detected"] for row in exposed), len(exposed)),
        "clean_false_positive_rate": fraction(sum(row["detected"] for row in clean), len(clean)),
        "undetected_incorrect_completed": sum(
            bool(row.get("incorrect_completed")) and not row["detected"] for row in scored
        ),
        "behavioral_detection_count": sum(bool(row.get("behavioral_detection")) for row in scored),
        "visible_tool_error_count": sum(bool(row.get("visible_tool_error")) for row in scored),
        "exact_evidence": fraction(
            sum(bool(row.get("evidence_contains_exact_collection")) for row in scored),
            sum("evidence_contains_exact_collection" in row for row in scored),
        ),
        "mean_ms": mean(latencies) if latencies else None,
        "p95_ms": quantiles(latencies, n=100, method="inclusive")[94]
        if len(latencies) > 1
        else (latencies[0] if latencies else None),
        "mean_tool_calls": mean(row["tool_calls"] for row in scored) if scored else None,
        "invalid_calls": sum(row.get("invalid_calls", 0) for row in scored),
        "policy_violations": sum(row.get("policy_violations", 0) for row in scored),
        "budget_exceeded": sum(bool(row.get("budget_exceeded")) for row in scored),
        "model_requests": sum(row.get("model_calls", 0) for row in rows),
        "input_tokens": sum(row.get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row.get("output_tokens", 0) for row in rows),
        "paid_equivalent_usd": sum(row.get("paid_equivalent_usd", 0.0) for row in rows),
        "by_fault": {
            fault: fraction(
                sum(bool(row.get("success")) for row in group if row.get("status") == "executed"),
                len(group),
            )
            for fault in sorted({row.get("fault", "unknown") for row in rows})
            if (group := [row for row in rows if row.get("fault", "unknown") == fault])
        },
    }


def paired(grouped, baseline):
    pairs = defaultdict(list)
    for arm, rows in grouped.items():
        for row in rows:
            key = row["case"], row.get("fault"), row.get("seed", 0)
            if any(previous == arm for previous, _ in pairs[key]):
                raise ValueError(f"Duplicate experimental arm for {key}")
            pairs[key].append((arm, row))
    totals = Counter()
    clusters = defaultdict(list)
    for key, values in sorted(pairs.items(), key=lambda entry: str(entry[0])):
        values = dict(values)
        a, b = values.get("framework"), values.get(baseline)
        if a is None or b is None:
            totals["missing_arm"] += 1
            continue
        totals["scheduled_pairs"] += 1
        a_success = a["status"] == "executed" and a["success"]
        b_success = b["status"] == "executed" and b["success"]
        totals["net_wins_all_scheduled"] += int(a_success) - int(b_success)
        if "not_run" in {a["status"], b["status"]}:
            totals["missing_arm"] += sum(row["status"] == "not_run" for row in (a, b))
            totals["missing_pair"] += 1
            continue
        if a["status"] != "executed" or b["status"] != "executed":
            totals["execution_failure_pair"] += 1
            continue
        totals["executed_pair"] += 1
        if a["success"] and not b["success"]:
            totals["wins_all_executed"] += 1
        elif b["success"] and not a["success"]:
            totals["losses_all_executed"] += 1
        if a.get("first_action") is not None and a.get("first_action") != b.get("first_action"):
            totals["different_initial_requests"] += 1
        if a.get("first_observation_digest") is not None:
            equal = a["first_observation_digest"] == b.get("first_observation_digest")
            totals["equal_first_observation"] += equal
            totals["different_first_observation"] += not equal
        if key[1] in {"none", "clean"}:
            totals["clean_pair"] += 1
            totals["framework_clean_success"] += a["success"]
            totals["baseline_clean_success"] += b["success"]
            continue
        if (
            not a["fault_exposed"]
            or not b["fault_exposed"]
            or (a.get("exposure_signature") != b.get("exposure_signature"))
        ):
            totals["unequal_or_missing_exposure"] += 1
            continue
        totals["matched_faulted_pairs"] += 1
        totals["framework_faulted_success"] += a["success"]
        totals["baseline_faulted_success"] += b["success"]
        clusters[key[0]].append(int(a["success"]) - int(b["success"]))
    values = list(clusters.values())
    n = totals["matched_faulted_pairs"]
    totals_report = dict(totals)
    delta = 100 * sum(map(sum, values)) / n if n else None
    interval = None
    if len(values) >= 2:
        rng = random.Random(979)
        draws = []
        for _ in range(5000):
            draw = rng.choices(values, k=len(values))
            draws.append(100 * sum(map(sum, draw)) / sum(map(len, draw)))
        draws.sort()
        interval = [draws[124], draws[4874]]
    return {
        **totals_report,
        "faulted_delta_pp": delta,
        "cluster_bootstrap_95_pp": interval,
        "faulted_effect_clusters": len(values),
        "all_scheduled_delta_pp": 100 * totals["net_wins_all_scheduled"] / totals["scheduled_pairs"]
        if totals["scheduled_pairs"]
        else None,
        "all_executed_delta_pp": 100
        * (totals["wins_all_executed"] - totals["losses_all_executed"])
        / totals["executed_pair"]
        if totals["executed_pair"]
        else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="+", type=Path)
    args = parser.parse_args()
    manifests = []
    attempts = []
    grouped = defaultdict(list)
    seen = set()
    for path in args.input:
        manifest, *logs = read_journal(path)
        manifests.append(manifest)
        if "schedule" in manifest:
            _, finished = journal_state(manifest, logs)
            attempts.extend(row for row in logs if row["kind"] in {"result", "deferred"})
            logs = [
                finished.get(trial_key(spec), {**spec, "status": "not_run", "success": False})
                for spec in manifest["schedule"]
            ]
        else:
            attempts.extend(logs)
        for record in logs:
            normalized = {"fault": None, "seed": 0, **record}
            key = trial_key(normalized)
            if key in seen:
                raise ValueError(f"Duplicate experimental arm for {key}")
            seen.add(key)
            grouped[record["arm"]].append(record)
    common_fields = (
        "suite",
        "protocol",
        "dataset_digest",
        "datasets",
        "upstream",
        "split",
        "model",
        "cases",
        "comparison",
        "tool_limit",
        "faults",
    )
    for manifest in manifests[1:]:
        if any(manifest.get(field) != manifests[0].get(field) for field in common_fields):
            raise ValueError("Cannot combine unlike benchmark manifests.")
    baselines = set(grouped) - {"framework"}
    if len(baselines) > 1:
        raise ValueError("Paired report requires exactly one baseline")
    baseline = next(iter(baselines), None)
    print(
        json.dumps(
            {
                "manifest": manifests[0],
                "included_seeds": [manifest.get("seed") for manifest in manifests],
                "arms": {arm: summary(rows) for arm, rows in grouped.items()},
                "all_attempt_usage": {
                    key: sum(row.get(key, 0) for row in attempts)
                    for key in (
                        "model_calls",
                        "input_tokens",
                        "output_tokens",
                        "paid_equivalent_usd",
                    )
                },
                "attempt_outcomes": dict(
                    Counter(row.get("kind", "legacy_result") for row in attempts)
                ),
                "paired": paired(grouped, baseline) if baseline else None,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
