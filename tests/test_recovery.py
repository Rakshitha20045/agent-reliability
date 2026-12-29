from datetime import datetime
from decimal import Decimal

import pytest

from agent_reliability.contracts import Count, Intent, Page, Row
from agent_reliability.eval.faults import Fault
from agent_reliability.execution import Gateway, Limits, Registered, Run, Stopped
from agent_reliability.recovery import Policy, Recovery
from agent_reliability.retail import fingerprint

INTENT = Intent(operation="list", scope={"start": "2010-01-01", "end": "2010-02-01"})


def build(name, policy=Policy.ADAPTIVE, rows=10, limits=None):
    records = tuple(
        Row(
            row_id=n,
            invoice="A",
            stock_code="B",
            description=None,
            quantity=1,
            occurred_at=datetime(2010, 1, 2),
            price=Decimal("1.20"),
            country="France",
        )
        for n in range(1, rows + 1)
    )

    def handler(call, _):
        match call.action:
            case "count":
                return Count(count=len(records))
            case "fingerprint":
                return fingerprint(records)
            case "ids":
                return Page(rows=tuple(row for row in records if row.row_id in call.ids))
            case "page":
                pending = tuple(row for row in records if row.row_id > (call.cursor or 0))
                return Page(
                    rows=pending[:5], next_cursor=pending[4].row_id if len(pending) > 5 else None
                )

    fault = Fault(name, 9, "rest")
    registry = {
        tool: Registered(
            fault.wrap(tool, handler), frozenset({"page", "count", "fingerprint", "ids"})
        )
        for tool in ("rest", "sql")
    }
    run = Run(limits or Limits())
    return Recovery(Gateway(registry, run), INTENT, policy), run, records


@pytest.mark.parametrize(
    "name",
    [
        "omit_10",
        "omit_30",
        "omit_50",
        "false_empty",
        "pagination",
        "duplicate",
        "invalid_schema",
        "substitution",
        "wrong_value",
        "timeout",
        "http_503",
        "http_429",
        "sql_failure",
    ],
)
def test_recovery_reverifies_faults(name):
    recovery, run, expected = build(name)
    result, diagnosis, recovered = recovery.retrieve("rest")
    assert tuple(row for _, row in sorted(result.rows.items())) == expected
    assert diagnosis.verdict == "verified" and recovered
    assert any(event["event"] == "plan" for event in run.events)


def test_targets_missing_interior_id():
    recovery, run, _ = build("omit_10")
    recovery.retrieve("rest")
    assert any(event.get("selected") == "targeted" for event in run.events)


def test_genuine_empty_does_not_trigger_recovery():
    recovery, run, _ = build("clean", rows=0)
    _, diagnosis, recovered = recovery.retrieve("rest")
    assert diagnosis.verdict == "verified" and not recovered
    assert run.calls["evidence"] == 2


def test_dense_uses_more_evidence_on_clean_list():
    recovery, dense, _ = build("clean", Policy.DENSE)
    assert recovery.retrieve("rest")[1].verdict == "verified"
    recovery, adaptive, _ = build("clean")
    assert recovery.retrieve("rest")[1].verdict == "verified"
    assert dense.calls["evidence"] == 2 and adaptive.calls["evidence"] == 1


def test_persistent_failure_terminates_and_budget_enforced():
    recovery, _, _ = build("persistent")
    assert recovery.retrieve("rest")[1].verdict == "invalid"
    recovery, _, _ = build("clean", limits=Limits(evidence=0))
    with pytest.raises(Stopped, match="evidence_calls"):
        recovery.retrieve("rest")


def test_conflicting_evidence_fails_closed():
    recovery, _, _ = build("clean", Policy.DENSE)
    recovery.evidence["count"] = Count(count=123)
    assert recovery.retrieve("rest")[1].cause == "evidence_conflict"


def test_baselines_distinguish_explicit_and_silent_faults():
    standard, _, _ = build("timeout", Policy.STANDARD)
    assert standard.retrieve("rest")[1].verdict == "invalid"
    retry, _, _ = build("timeout", Policy.RETRY)
    assert retry.retrieve("rest")[1].verdict == "unchecked"
    retry, _, _ = build("false_empty", Policy.RETRY)
    assert retry.retrieve("rest")[0].rows == {}


def test_adaptive_rejects_false_zero_with_conflicting_fingerprint():
    recovery, _, _ = build("false_empty")
    recovery.evidence["count"] = Count(count=0)
    _, diagnosis, recovered = recovery.retrieve("rest")
    assert diagnosis.verdict == "unverified"
    assert diagnosis.cause == "evidence_conflict"
    assert not recovered


def test_oversized_retry_after_uses_an_eligible_alternate():
    from agent_reliability.execution import ToolError

    recovery, run, _ = build("clean")
    good = recovery.gateway.registry["sql"]

    def throttle(*_):
        raise ToolError("http_429", retryable=True, retry_after=90)

    recovery.gateway.registry["rest"] = Registered(throttle, good.actions)
    _, diagnosis, recovered = recovery.retrieve("rest")
    assert diagnosis.verdict == "verified" and recovered
    assert any(event.get("reason") == "retry_after_exceeds_wall_time" for event in run.events)


def test_capability_search_uses_third_adapter_for_evidence():
    recovery, run, _ = build("clean")
    good = recovery.gateway.registry["sql"]
    recovery.gateway.registry["sql"] = Registered(good.handler, frozenset({"page"}))
    recovery.gateway.registry["third"] = good
    _, diagnosis, _ = recovery.retrieve("rest")
    assert diagnosis.verdict == "verified"
    assert any(event.get("source") == "third" for event in run.events)
