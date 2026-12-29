"""Check that released playback labels reconcile with the benchmark evidence."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_OUTCOMES = {
    "RetryRealistic": "retryrealistic/rr-enhanced-live.json",
    "ToolMisuseBench": "toolmisusebench/toolmisuse-enhanced-live.json",
}


@pytest.mark.parametrize("benchmark", PUBLIC_OUTCOMES)
def test_curated_playback_agrees_with_public_outcomes(benchmark):
    playback = json.loads((ROOT / "showcase/data/external-playback.json").read_text())[benchmark]
    path = ROOT / "evidence/outcomes" / PUBLIC_OUTCOMES[benchmark]
    outcomes = json.loads(path.read_text())
    indexed = {(r["scenario"], r["condition"], r["seed"], r["policy"]): r for r in outcomes}
    assert playback
    for case in playback:
        assert len(case["arms"]) == 2
        for arm in case["arms"]:
            expected = indexed[case["scenario"], case["condition"], case["seed"], arm["policy"]]
            assert arm["trace"]
            for field in (
                "correct",
                "recovered",
                "status",
                "provenance",
                "verdict",
                "outcome_reason_code",
            ):
                assert arm[field] == expected[field]
            for event in arm["trace"] + arm["framework_events"]:
                assert (
                    not {"args", "output", "observation", "action_input", "final_answer"}
                    & event.keys()
                )
