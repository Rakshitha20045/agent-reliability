"""Deterministic read-only comparison for the interactive benchmark demo."""

from datetime import datetime
from decimal import Decimal

from agent_reliability.contracts import Count, Intent, Page, Row, Value
from agent_reliability.eval.faults import Fault
from agent_reliability.execution import Limits, Registered, Run
from agent_reliability.recovery import Policy
from agent_reliability.retail import fingerprint, matches
from agent_reliability.runtime import RetrievalRequest, execute

ACTIONS = frozenset({"page", "count", "fingerprint", "ids"})


class FixtureAgent:
    def choose(self, intent, run):
        return RetrievalRequest(tool="rest", **intent.scope.model_dump(mode="json"))

    def finalize(self, intent, candidate, run):
        return candidate


def run_comparison(scenario: str) -> list[dict]:
    intent = Intent(operation="list", scope={"start": "2011-01-01", "end": "2011-02-01"})
    rows = tuple(
        Row(
            row_id=index,
            invoice="DEMO",
            stock_code="SKU",
            description="Synthetic retail record",
            occurred_at=datetime(2011, 1, 2),
            quantity=1,
            price=Decimal("2.00"),
            country="France",
        )
        for index in range(1, 21)
    )
    expected = Value(count=len(rows), digest=fingerprint(rows).digest)

    def read(call, timeout):
        scoped = tuple(row for row in rows if matches(call.scope, row))
        match call.action:
            case "count":
                return Count(count=len(scoped))
            case "fingerprint":
                return fingerprint(scoped)
            case "ids":
                return Page(rows=tuple(row for row in scoped if row.row_id in call.ids))
            case "page":
                return Page(rows=tuple(row for row in scoped if row.row_id > (call.cursor or 0)))
            case _:
                raise ValueError(f"Unsupported fixture action: {call.action}")

    results = []
    for policy in (Policy.STANDARD, Policy.ADAPTIVE):
        fault = Fault(scenario, seed=0, primary="rest")
        registry = {tool: Registered(fault.wrap(tool, read), ACTIONS) for tool in ("rest", "sql")}
        run = Run(Limits())
        outcome = execute(intent, FixtureAgent(), registry, policy, run)
        results.append(
            {
                "policy": policy.value,
                "verdict": outcome.verdict.value,
                "reason": outcome.reason,
                "answer": outcome.value.count if outcome.value is not None else None,
                "expected": expected.count,
                "exact": outcome.value == expected,
                "calls": dict(run.calls),
                "trace": run.events,
            }
        )
    return results
