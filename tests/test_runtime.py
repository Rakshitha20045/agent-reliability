import os
from dataclasses import dataclass

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from agent_reliability.api import DB_LOCAL, create_app
from agent_reliability.contracts import Call, Intent, Value, Verdict
from agent_reliability.eval.faults import Fault
from agent_reliability.execution import Limits, Registered, Run
from agent_reliability.recovery import Policy
from agent_reliability.runtime import RetrievalRequest, adapters, execute

INTENT = Intent(
    operation="count", scope={"start": "2011-01-01", "end": "2011-02-01", "country": "France"}
)


@dataclass(frozen=True)
class FixtureAgent:
    wrong: bool = False
    wrong_scope: bool = False

    def choose(self, intent, run):
        args = intent.scope.model_dump(mode="json")
        if self.wrong_scope:
            args["country"] = "Germany"
        return RetrievalRequest(tool="rest", **args)

    def finalize(self, intent, candidate, run):
        return Value(count=1) if self.wrong else candidate


@pytest.fixture
def store():
    if os.environ.get("RUN_RETAIL_INTEGRATION") != "1":
        pytest.skip("Requires the ingested PostgreSQL snapshot and RUN_RETAIL_INTEGRATION=1")
    dsn = os.environ.get("DATABASE_URL", DB_LOCAL)
    if url := os.environ.get("TEST_RETAIL_API_URL"):
        with httpx.Client(base_url=url, timeout=5) as client:
            client.get("/ready").raise_for_status()
            yield adapters(client, dsn), dsn
    else:
        with TestClient(create_app(dsn)) as client:
            yield adapters(client, dsn), dsn


def test_adapters_agree_and_db_role_cannot_write_or_access_hidden_columns(store):
    registry, dsn = store
    for action in ("page", "count", "fingerprint"):
        rest = registry["rest"].handler(Call(tool="rest", scope=INTENT.scope, action=action), 10)
        sql = registry["sql"].handler(Call(tool="sql", scope=INTENT.scope, action=action), 10)
        assert type(sql).model_validate(rest) == sql
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("DELETE FROM retail.visible_lines WHERE row_id = 0")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("SELECT customer_id FROM retail.lines LIMIT 1")


@pytest.mark.parametrize("policy", list(Policy))
def test_real_adapters_through_graph_with_fixture_model(store, policy):
    registry, _ = store
    fault = Fault("false_empty", 0, "rest")
    wrapped = {
        name: Registered(fault.wrap(name, entry.handler), entry.actions)
        for name, entry in registry.items()
    }
    run = Run(Limits())
    outcome = execute(INTENT, FixtureAgent(wrong=True), wrapped, policy, run)
    if policy.verifies:
        assert outcome.verdict == Verdict.RECOVERED and outcome.value.count == 675
        assert any(event.get("status") == "corrected" for event in run.events)
    else:
        assert outcome.verdict == Verdict.COMPLETE and outcome.value.count == 1


def test_corrects_model_scope_without_dispatching_outside_request(store):
    registry, _ = store
    run = Run(Limits())
    result = execute(INTENT, FixtureAgent(wrong_scope=True), registry, Policy.ADAPTIVE, run)
    assert result.verdict == Verdict.VERIFIED
    assert all(observation.call.scope == INTENT.scope for observation in run.observations)
