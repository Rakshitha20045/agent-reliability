import pytest

from agent_reliability.contracts import Call, Scope
from agent_reliability.execution import (
    Gateway,
    Limits,
    Registered,
    Run,
    Stopped,
    retry_after_seconds,
)

SCOPE = Scope(start="2010-01-01", end="2010-02-01")


def test_gateway_records_raw_schema_failures_and_blocks_repeat():
    raw = {"rows": [{"wrong": 1}]}
    run = Run(Limits(repeats=1))
    gateway = Gateway({"rest": Registered(lambda *_: raw, frozenset({"page"}))}, run)
    request = Call(tool="rest", action="page", scope=SCOPE)
    response = gateway.call(request, "retrieve")
    assert response.raw is raw and response.error.code == "invalid_schema"
    assert response.trace_id == run.trace_id
    with pytest.raises(Stopped, match="repeated_call"):
        gateway.call(request, "recovery")
    assert run.calls["tool"] == 1


def test_denied_and_exhausted_calls_never_dispatch():
    run = Run(Limits(evidence=0))

    def forbidden(*_):
        pytest.fail("forbidden handler executed")

    gateway = Gateway({"rest": Registered(forbidden, frozenset({"count"}))}, run)
    with pytest.raises(Stopped, match="unauthorized"):
        gateway.call(Call(tool="rest", action="page", scope=SCOPE), "retrieve")
    with pytest.raises(Stopped, match="evidence_calls"):
        gateway.call(Call(tool="rest", action="count", scope=SCOPE), "evidence")
    assert not run.observations


@pytest.mark.parametrize(("value", "expected"), [("3", 3), ("-1", 0), (None, 0), ("bad", 0)])
def test_retry_after(value, expected):
    assert retry_after_seconds(value) == expected


def test_reordered_id_sets_share_the_repeat_limit():
    run = Run(Limits(repeats=1))
    gateway = Gateway({"rest": Registered(lambda *_: {"rows": []}, frozenset({"ids"}))}, run)
    first = Call(tool="rest", action="ids", scope=SCOPE, ids=(1, 2))
    gateway.call(first, "recovery")
    second = first.model_copy(update={"ids": (2, 1)})
    with pytest.raises(Stopped, match="repeated_call"):
        gateway.call(second, "recovery")


def test_unexpected_adapter_failure_is_traced_without_exception_text():
    def fails(*_):
        raise RuntimeError("credential-like details")

    run = Run(Limits())
    gateway = Gateway({"rest": Registered(fails, frozenset({"page"}))}, run)
    answer = gateway.call(Call(tool="rest", action="page", scope=SCOPE), "retrieve")
    assert answer.error.code == "unexpected_adapter_error"
    assert isinstance(answer.raw, RuntimeError)
    assert run.events[-1]["error_type"] == "RuntimeError"
    assert "credential-like" not in str(run.events)
