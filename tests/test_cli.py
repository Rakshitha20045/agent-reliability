import json
import sys

from agent_reliability import __main__ as cli
from agent_reliability.contracts import Intent


def test_drafted_intent_requires_review_before_any_tool_execution(monkeypatch, tmp_path, capsys):
    proposed = Intent(
        operation="count", scope={"start": "2011-01-01", "end": "2011-02-01", "country": "Germany"}
    )
    intent_path = tmp_path / "review.json"
    trace_path = tmp_path / "draft.jsonl"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "agent-reliability",
            "--question",
            "Count rows in France in January 2011.",
            "--save-intent",
            str(intent_path),
            "--trace",
            str(trace_path),
        ],
    )
    monkeypatch.setattr(cli, "groq_chat", lambda *_: None)
    monkeypatch.setattr(cli.LiveAgent, "interpret", lambda *_: proposed)

    def unexpected_execution(*args, **kwargs):
        raise AssertionError("Unreviewed scope entered retrieval.")

    monkeypatch.setattr(cli, "execute", unexpected_execution)
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "scope_review_required"
    assert Intent.model_validate_json(intent_path.read_text()) == proposed
    assert json.loads(trace_path.read_text())["event"] == "intent_drafted"
