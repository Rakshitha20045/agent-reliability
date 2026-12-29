import json
from types import SimpleNamespace

import httpx
import pytest
from groq import APIConnectionError

from agent_reliability.eval.external.common import ProviderStopped, TrialModel
from agent_reliability.eval.external.journal import journal_state, read_journal, run_journal
from agent_reliability.eval.external.quota import QuotaLedger
from agent_reliability.eval.external.retryrealistic import DEVELOPMENT, framework_arm, parse_payload
from agent_reliability.eval.external.toolmisuse import public_observation
from agent_reliability.execution import ToolError


def test_journal_resumes_deferral_and_repairs_partial_tail(tmp_path):
    path = tmp_path / "trials.jsonl"
    specs = [dict(case="c", fault="timeout", seed=7, arm=arm) for arm in ("native", "framework")]
    manifest = {"schedule": specs, "protocol": "v2"}
    calls = []

    def execute(trial):
        calls.append(trial["arm"])
        if calls == ["native", "framework"]:
            return {"status": "failed_to_run", "retryable": True, "model_calls": 1}
        return {"status": "executed", "success": trial["arm"] == "framework"}

    assert not run_journal(path, manifest, execute)
    with path.open("ab") as stream:
        stream.write(b'{"unfinished":')
    assert run_journal(path, manifest, execute, resume=True)
    assert calls == ["native", "framework", "framework"]
    assert path.with_suffix(".jsonl.partial").read_bytes().startswith(b'{"unfinished":')
    header, *rows = read_journal(path)
    _, finished = journal_state(header, rows)
    assert len(finished) == 2
    assert [row["success"] for row in finished.values()] == [False, True]
    assert run_journal(path, manifest, execute, resume=True)
    assert len(calls) == 3
    with pytest.raises(ValueError, match="Resume manifest"):
        run_journal(path, {**manifest, "protocol": "other"}, execute, resume=True)
    with pytest.raises(ValueError, match="duplicate scored arm"):
        journal_state(header, [*rows, rows[-1]])


def test_quota_restart_reconciles_reservations_and_keeps_crash_usage(tmp_path):
    now = [1000]
    path = tmp_path / "quota.db"
    first = QuotaLedger(path, lambda: now[0], daily_tokens=100, daily_requests=2)
    reservation, _ = first.reserve(50)
    fresh = QuotaLedger(path, lambda: now[0], daily_tokens=100, daily_requests=2)
    with pytest.raises(ProviderStopped, match="quota_daily"):
        fresh.reserve(51)
    fresh.reconcile(reservation, 10)
    assert fresh.reserve(90)[0] is None  # The minute pacer survived process restart.
    now[0] += 3
    assert fresh.reserve(90)[0] is not None
    with pytest.raises(ProviderStopped, match="quota_daily"):
        fresh.reserve(1)
    now[0] += 86401
    assert fresh.reserve(100)[0] is not None


def test_provider_failure_counts_one_reservation_even_if_upstream_retries():
    class Transport:
        def __init__(self):
            self.client = SimpleNamespace(chat=SimpleNamespace(completions=self))
            self.requests = 0
            self.total_tokens = 0

        def reserve(self, estimate, deadline):
            self.requests += 1
            return self.requests

        def create(self, **kwargs):
            raise APIConnectionError(request=httpx.Request("POST", "https://example.test"))

    transport = Transport()
    model = TrialModel(transport)
    for _ in range(2):
        with pytest.raises(ProviderStopped, match="provider_APIConnectionError"):
            model.create(messages=[{"role": "user", "content": "Example"}])
    assert transport.requests == 1
    assert model.metrics()["retryable"]
    assert model.metrics()["model_calls"] == 1


def test_toolmisuse_redaction_keeps_only_observable_error_details():
    class Copyable(SimpleNamespace):
        def model_copy(self, *, update):
            return Copyable(**{**vars(self), **update})

    details = {
        "faults": [{"fault_type": "timeout"}],
        "original_error_code": "private",
        "timeout_ms": 20,
    }
    observation = Copyable(
        transcript=[{"output": {"faults": [1], "doc": {"id": "d"}}, "error": {"details": details}}],
        last_error=Copyable(details=details),
    )
    public = public_observation(observation)
    assert public.transcript == [
        {"output": {"doc": {"id": "d"}}, "error": {"details": {"timeout_ms": 20}}}
    ]
    assert public.last_error.details == {"timeout_ms": 20}
    assert "faults" in observation.last_error.details


def test_retryrealistic_does_not_replace_wrong_model_answer_and_maps_db_lock():
    case = DEVELOPMENT[0]
    observed = {"id": 1, "name": "A", "salary": 100}
    boundary = SimpleNamespace(
        case=case,
        recover=lambda run: (
            SimpleNamespace(rows={1: SimpleNamespace(description=json.dumps(observed))}),
            SimpleNamespace(verdict="verified"),
            True,
        ),
    )
    wrong = {"rows": [{**observed, "salary": 0}]}
    model = SimpleNamespace(
        create=lambda **kwargs: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(wrong)))]
        )
    )
    final, verified, trace, _ = framework_arm(boundary, model, "Return observed records as JSON.")
    assert final == wrong
    assert verified == {"rows": [observed]}
    assert any(event["event"] == "answer_validation" for event in trace)
    with pytest.raises(ToolError) as error:
        parse_payload('{"status":"error","message":"Error: database is locked."}')
    assert error.value.retryable
    assert error.value.code == "database_unavailable"


def test_report_counts_pairs_where_neither_arm_started():
    from agent_reliability.eval.external.report import paired

    missing = {"case": "a", "fault": "timeout", "seed": 9, "status": "not_run", "success": False}
    result = paired({"native": [missing], "framework": [missing]}, "native")
    assert result["scheduled_pairs"] == 1
    assert result["missing_arm"] == 2
    assert result["missing_pair"] == 1
    assert result["all_scheduled_delta_pp"] == 0
    assert result["all_executed_delta_pp"] is None


def test_plain_json_transport_uses_prompt_and_reconciles_actual_usage():
    class Transport:
        def __init__(self):
            self.client = SimpleNamespace(chat=SimpleNamespace(completions=self))
            self.quota = SimpleNamespace(
                reconcile=lambda ticket, actual: self.charges.append((ticket, actual))
            )
            self.total_tokens = 0
            self.charges = []

        def reserve(self, estimate, deadline):
            return 7

        def create(self, **payload):
            assert "response_format" not in payload
            assert len(payload["messages"]) == 1
            assert payload["messages"][0]["content"].startswith("Original")
            assert "one JSON object" in payload["messages"][0]["content"]
            return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=15, completion_tokens=7))

    transport = Transport()
    messages = [{"role": "user", "content": "Original"}]
    model = TrialModel(transport, plain_json=True)
    model.create(messages=messages, response_format={"type": "json_object"})
    assert messages[0]["content"] == "Original"
    assert transport.charges == [(7, 22)]
    assert model.metrics()["json_prompt_requests"] == 1
