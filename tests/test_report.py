import pytest

from agent_reliability.eval.report import paired, summarize


def row(case, success, fault="timeout", status="executed"):
    return {
        "case": case,
        "fault": fault,
        "seed": 0,
        "success": success,
        "status": status,
        "fault_triggered": int(fault != "clean"),
        "detected": fault != "clean",
        "confident_incorrect": not success,
        "verdict": "complete",
        "latency_ms": 10,
        "input_tokens": 30,
        "output_tokens": 15,
        "calls": {"tool": 2},
        "paid_equivalent_usd": 0.001,
    }


def test_report_preserves_coverage_and_reports_paired_denominators():
    proposed = [row("A", True), row("B", True), row("C", False, status="failed_to_run")]
    baseline = [row("A", False), row("B", False), row("C", True)]
    assert summarize(proposed)["coverage"] == {"executed": 2, "failed_to_run": 1}
    assert summarize(proposed)["success"]["total"] == 2
    assert paired(proposed, baseline, clean=False) == {
        "pairs": 2,
        "tasks": 2,
        "delta_pp": 100,
        "ci95_pp": [100, 100],
        "missing_executed_counterparts": 1,
    }
    assert paired(proposed, baseline, clean=True)["pairs"] == 0


def test_rejects_duplicate_arms_and_reports_unequal_exposure():
    left = row("case", True)
    right = row("case", False)
    with pytest.raises(ValueError, match="Duplicate"):
        paired([left, left], [right], clean=False)
    left["exposure_signature"] = "first"
    right["exposure_signature"] = "second"
    summary = paired([left], [right], clean=False)
    assert summary["pairs"] == 0 and summary["unequal_exposure_pairs"] == 1
