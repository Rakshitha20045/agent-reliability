import pytest

from agent_reliability.eval.demo import run_comparison


@pytest.mark.parametrize(
    ("scenario", "answers", "verdicts", "exact"),
    [
        ("clean", [20, 20], ["complete", "verified"], [True, True]),
        ("omit_30", [14, 20], ["complete", "recovered"], [False, True]),
        ("wrong_value", [20, 20], ["complete", "recovered"], [False, True]),
        ("timeout", [None, 20], ["failed", "recovered"], [False, True]),
        ("invalid_schema", [None, 20], ["failed", "recovered"], [False, True]),
        ("persistent", [None, None], ["failed", "failed"], [False, False]),
    ],
)
def test_fixture_comparison_runs_both_policies(scenario, answers, verdicts, exact):
    results = run_comparison(scenario)
    assert [result["answer"] for result in results] == answers
    assert [result["verdict"] for result in results] == verdicts
    assert [result["exact"] for result in results] == exact
    for result in results:
        assert result["trace"][0]["event"] == "intent"
        assert result["trace"][-1]["verdict"] == result["verdict"]
    if scenario == "omit_30":
        assert any(event["event"] == "plan" for event in results[1]["trace"])
