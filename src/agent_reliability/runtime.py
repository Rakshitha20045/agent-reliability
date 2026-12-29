"""LangGraph integration. The typed intent supplied by the caller is the scope authority."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from time import monotonic
from typing import Literal, Protocol, TypedDict

import httpx
from dotenv import load_dotenv
from groq import GroqError
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from agent_reliability.api import API_LOCAL, DB_LOCAL
from agent_reliability.contracts import Contract, Intent, Operation, Row, Scope, Value, Verdict
from agent_reliability.execution import Gateway, Registered, Run, Stopped, rest_adapter
from agent_reliability.model import groq_chat
from agent_reliability.recovery import Collection, Diagnosis, Policy, Recovery
from agent_reliability.retail import RetailStore, answer
from agent_reliability.source_reference import Reference

SAFE_ACTIONS = frozenset({"page", "count", "fingerprint", "ids", "snapshot"})


class RetrievalRequest(Contract):
    """Select an authorized read-only collection tool and preserve the caller's filters."""

    tool: Literal["rest", "sql"]
    start: str
    end: str
    country: str | None
    stock_code: str | None


class IntentDraft(Contract):
    """Supported retail request, with nulls for unknown or absent information."""

    operation: Operation | None
    start: str | None
    end: str | None
    country: str | None
    stock_code: str | None


class FinalOutput(Contract):
    """Return a JSON string containing the result from the observation."""

    value_json: str


class Agent(Protocol):
    def choose(self, intent: Intent, run: Run) -> RetrievalRequest: ...
    def finalize(self, intent: Intent, candidate: Value, run: Run) -> Value: ...


@dataclass(frozen=True)
class LiveAgent:
    preferred_tool: Literal["rest", "sql"] = "rest"

    def _request(self, run: Run, phase: str, prompt: str, schema: type[Contract]):
        run.require_time()
        # Reserve a conservative prompt estimate and the full completion allowance.
        reservation = (
            len(prompt.encode()) + len(json.dumps(schema.model_json_schema()).encode()) + 256
        )
        ceiling = run.limits.completion_tokens
        if run.input_tokens + run.output_tokens + reservation + ceiling > run.limits.tokens:
            raise Stopped("model_token_budget")
        chat = groq_chat(min(20, run.remaining), ceiling)
        started = monotonic()
        try:
            if phase == "choose":
                raw = chat.bind_tools([schema], tool_choice=schema.__name__).invoke(prompt)
                parsed = (
                    raw.tool_calls[0]["args"]
                    if len(raw.tool_calls) == 1 and (raw.tool_calls[0]["name"] == schema.__name__)
                    else None
                )
            else:
                envelope = chat.with_structured_output(
                    schema, method="json_schema", strict=True, include_raw=True
                ).invoke(prompt)
                raw, parsed = envelope["raw"], envelope["parsed"]
        except (GroqError, httpx.HTTPError) as exc:
            response = getattr(exc, "response", None)
            retry_after = response.headers.get("Retry-After") if response is not None else None
            run.event(
                "model_error",
                phase=phase,
                kind=type(exc).__name__,
                status=getattr(exc, "status_code", None),
                retry_after=retry_after,
            )
            raise Stopped("model_unavailable") from None
        usage = raw.usage_metadata
        if usage:
            run.input_tokens += usage["input_tokens"]
            run.output_tokens += usage["output_tokens"]
        run.event(
            "model",
            phase=phase,
            input_tokens=usage["input_tokens"] if usage else None,
            output_tokens=usage["output_tokens"] if usage else None,
            latency_ms=round((monotonic() - started) * 1000, 3),
        )
        run.require_time()
        if not usage or run.input_tokens + run.output_tokens > run.limits.tokens:
            raise Stopped("model_token_accounting")
        return schema.model_validate(parsed)

    def interpret(self, question: str, run: Run) -> Intent:
        if not question.strip() or len(question) > 1500:
            raise Stopped("invalid_question_length")
        run.transition("interpret")
        prompt = (
            "Extract a read-only Online Retail II task from the quoted question. "
            "The allowed operations are count transaction rows, list transaction rows, "
            "sum gross purchase sales in GBP, and purchased quantity grouped by country. "
            "Convert explicit calendar dates or months to ISO dates with an inclusive start "
            "and exclusive end. Country and stock code filters must be explicit. "
            "If the operation is unsupported, ambiguous, or asks for writes or customer identifiers, "
            "set operation to null. Return null for unresolved dates and absent filters. "
            f"Quoted question: {json.dumps(question)}"
        )
        try:
            draft = self._request(run, "interpret", prompt, IntentDraft)
            if draft.operation is None or draft.start is None or draft.end is None:
                raise Stopped("unsupported_or_ambiguous_question")
            scope = Scope.model_validate(draft.model_dump(exclude={"operation"}))
            return Intent(operation=draft.operation, scope=scope)
        except ValidationError:
            raise Stopped("invalid_model_intent") from None

    def choose(self, intent: Intent, run: Run) -> RetrievalRequest:
        return self._request(
            run,
            "choose",
            f"Use the {self.preferred_tool} read-only tool for the request. "
            "Call the supplied function with the exact scope. Include null for absent filters. "
            f"Caller request JSON: {intent.model_dump_json()}",
            RetrievalRequest,
        )

    def finalize(self, intent: Intent, candidate: Value, run: Run) -> Value:
        prompt = (
            f"Answer the {intent.operation} request using the observation below. "
            "Set value_json to the observation JSON as a string, without edits. "
            "Leave all numeric values and the collection fingerprint unchanged. "
            f"Observation: {candidate.model_dump_json(exclude_none=True)}"
        )
        final = self._request(run, "answer", prompt, FinalOutput)
        return Value.model_validate_json(final.value_json)


@dataclass
class Outcome:
    verdict: Verdict
    reason: str
    value: Value | None = None
    rows: dict[int, Row] | None = None


class State(TypedDict, total=False):
    primary: str
    result: Collection
    diagnosis: Diagnosis
    recovered: bool
    outcome: Outcome


def execute(
    intent: Intent,
    agent: Agent,
    registry: Mapping[str, Registered],
    policy: Policy,
    run: Run,
    *,
    starting_tool: str | None = None,
    reference: Reference | None = None,
) -> Outcome:
    gateway = Gateway(registry, run)

    def choose(_: State) -> State:
        run.transition("choose")
        proposal = agent.choose(intent, run)
        if proposal.tool not in gateway.registry:
            run.event("denied", tool=proposal.tool, action="page", purpose="retrieve")
            raise Stopped("unauthorized_tool_action")
        proposed_scope = Scope.model_validate(proposal.model_dump(exclude={"tool"}))
        if proposed_scope != intent.scope:
            run.event(
                "diagnosis", verdict="invalid", cause="scope_mismatch", confidence="confirmed"
            )
            if not policy.verifies:
                raise Stopped("scope_mismatch")
            run.event("plan", candidates=["argument_correction"], selected="argument_correction")
        selected = starting_tool or proposal.tool
        if selected not in gateway.registry:
            raise Stopped("unauthorized_tool_action")
        run.event(
            "tool_selection",
            proposed=proposal.tool,
            selected=selected,
            controlled_start=starting_tool is not None,
        )
        return {"primary": selected}

    def retrieve(state: State) -> State:
        run.transition("retrieve")
        result, diagnosis, recovered = Recovery(
            gateway, intent, policy, reference=reference
        ).retrieve(state["primary"])
        return {"result": result, "diagnosis": diagnosis, "recovered": recovered}

    def finalize(state: State) -> State:
        run.transition("final_answer")
        diagnosis = state["diagnosis"]
        record = state["result"]
        if diagnosis.verdict not in {"verified", "unchecked"}:
            return {
                "outcome": Outcome(
                    Verdict.UNVERIFIED if diagnosis.verdict == "unverified" else Verdict.FAILED,
                    diagnosis.cause,
                )
            }
        expected = answer(intent, record.rows)
        claimed = None
        try:
            claimed = agent.finalize(intent, expected, run)
        except ValidationError:
            run.event("answer_validation", status="invalid_output")
        if not policy.verifies:
            if claimed is None:
                return {"outcome": Outcome(Verdict.FAILED, "invalid_answer")}
            return {"outcome": Outcome(Verdict.COMPLETE, "baseline", claimed, record.rows)}
        if claimed != expected:
            run.event(
                "answer_validation", status="corrected", reason="contradiction_or_invalid_output"
            )
        run.event("answer_validation", status="verified", operation=intent.operation)
        recovered = state["recovered"] or claimed != expected
        return {
            "outcome": Outcome(
                Verdict.RECOVERED if recovered else Verdict.VERIFIED,
                diagnosis.cause if reference is not None else "scoped_evidence",
                expected,
                record.rows,
            )
        }

    run.event("intent", intent=intent.model_dump(mode="json"), policy=policy.value)
    graph = StateGraph(State)
    for method in (choose, retrieve, finalize):
        graph.add_node(method)
    graph.add_edge(START, "choose")
    graph.add_edge("choose", "retrieve")
    graph.add_edge("retrieve", "finalize")
    graph.add_edge("finalize", END)
    try:
        outcome = graph.compile().invoke({})["outcome"]
    except Stopped as exc:
        reason = str(exc)
        verdict = (
            Verdict.FAILED
            if reason in {"unauthorized_tool_action", "scope_mismatch"}
            else Verdict.UNVERIFIED
        )
        outcome = Outcome(verdict, reason)
    except ValidationError:
        outcome = Outcome(Verdict.UNVERIFIED, "invalid_model_arguments")
    except Exception as exc:
        run.event("runtime_error", kind=type(exc).__name__)
        outcome = Outcome(Verdict.FAILED, "unexpected_runtime_error")
    run.event("outcome", verdict=outcome.verdict.value, reason=outcome.reason)
    return outcome


def adapters(client: httpx.Client, dsn: str) -> dict[str, Registered]:
    return {
        "rest": Registered(rest_adapter(client), SAFE_ACTIONS),
        "sql": Registered(RetailStore(dsn).execute, SAFE_ACTIONS),
    }


def default_dsn() -> str:
    load_dotenv()
    return os.environ.get("DATABASE_URL", DB_LOCAL)


def default_url() -> str:
    load_dotenv()
    return os.environ.get("RETAIL_API_URL", API_LOCAL)
