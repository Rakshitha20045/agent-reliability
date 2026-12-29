"""One policy gateway for every runtime retrieval, evidence and recovery call."""

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic, sleep
from uuid import uuid4

import httpx
import psycopg
from pydantic import Field, ValidationError

from agent_reliability.contracts import Call, Contract, Count, Fingerprint, Page, Snapshot

Adapter = Callable[[Call, float], object]
MODELS = {
    "page": Page,
    "count": Count,
    "fingerprint": Fingerprint,
    "ids": Page,
    "snapshot": Snapshot,
}


class ToolError(Exception):
    def __init__(
        self,
        code: str,
        *,
        retryable: bool = False,
        retry_after: float = 0,
        raw: object = None,
    ):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        self.raw = raw


class Stopped(Exception):
    """A denied or exhausted operation."""


class Limits(Contract):
    seconds: float = Field(default=75, gt=0, le=600)
    calls: int = Field(default=72, ge=1, le=500)
    evidence: int = Field(default=10, ge=0)
    recovery: int = Field(default=40, ge=0)
    repeats: int = Field(default=2, ge=1, le=5)
    transitions: int = Field(default=24, ge=1, le=100)
    tokens: int = Field(default=9000, ge=1)
    completion_tokens: int = Field(default=768, ge=1, le=4096)
    rows: int = Field(default=100_000, ge=1, le=250_000)


@dataclass
class Run:
    limits: Limits
    trace_id: str = field(default_factory=lambda: uuid4().hex)
    start: float = field(default_factory=monotonic)
    events: list[dict] = field(default_factory=list)
    calls: Counter = field(default_factory=Counter)
    signatures: Counter = field(default_factory=Counter)
    input_tokens: int = 0
    output_tokens: int = 0
    observations: list["Observation"] = field(default_factory=list, repr=False)

    @property
    def remaining(self) -> float:
        return self.limits.seconds - (monotonic() - self.start)

    def event(self, event: str, **fields) -> None:
        self.events.append(
            {
                "trace_id": self.trace_id,
                "seq": len(self.events) + 1,
                "elapsed_ms": round((monotonic() - self.start) * 1000, 3),
                "event": event,
                **fields,
            }
        )

    def require_time(self) -> None:
        if self.remaining <= 0:
            raise Stopped("wall_time")

    def transition(self, node: str) -> None:
        self.require_time()
        if self.calls["transition"] >= self.limits.transitions:
            raise Stopped("transitions")
        self.calls["transition"] += 1
        self.event("transition", node=node)

    def backoff(self, attempt: int, after: float) -> None:
        delay = max(after, 0.10 * 2**attempt)
        if delay >= self.remaining:
            raise Stopped("retry_after_exceeds_wall_time")
        self.event("backoff", seconds=delay)
        sleep(delay)


@dataclass(frozen=True)
class Registered:
    handler: Adapter
    actions: frozenset[str]


@dataclass(frozen=True)
class Observation:
    call: Call
    purpose: str
    raw: object = field(repr=False)
    parsed: Page | Count | Fingerprint | Snapshot | None
    error: ToolError | None
    elapsed_ms: float
    trace_id: str


class Gateway:
    def __init__(self, registry: Mapping[str, Registered], run: Run):
        self.registry = dict(registry)
        self.run = run

    def available(self, tool: str, action: str) -> bool:
        entry = self.registry.get(tool)
        return entry is not None and action in entry.actions

    def signature(self, request: Call) -> str:
        return request.model_copy(update={"ids": tuple(sorted(request.ids))}).model_dump_json()

    def blocked(self, request: Call, purpose: str) -> str | None:
        run = self.run
        if purpose not in {"retrieve", "evidence", "recovery"} or not self.available(
            request.tool, request.action
        ):
            return "unauthorized_tool_action"
        if run.remaining <= 0:
            return "wall_time"
        if run.calls["tool"] >= run.limits.calls:
            return "tool_calls"
        if purpose in {"evidence", "recovery"} and run.calls[purpose] >= getattr(
            run.limits, purpose
        ):
            return f"{purpose}_calls"
        if run.signatures[self.signature(request)] >= run.limits.repeats:
            return "repeated_call"
        return None

    def call(self, request: Call, purpose: str) -> Observation:
        run = self.run
        rejection = self.blocked(request, purpose)
        if rejection:
            event = {"unauthorized_tool_action": "denied", "repeated_call": "blocked_repeat"}.get(
                rejection, "budget_stop"
            )
            run.event(
                event, tool=request.tool, action=request.action, purpose=purpose, reason=rejection
            )
            raise Stopped(rejection)
        adapter = self.registry[request.tool]
        key = self.signature(request)
        run.calls[purpose] += 1
        run.calls["tool"] += 1
        run.signatures[key] += 1
        began = monotonic()
        raw = parsed = error = None
        try:
            raw = adapter.handler(request, min(10.0, run.remaining))
            parsed = MODELS[request.action].model_validate(raw)
        except ToolError as exc:
            error, raw = exc, exc.raw
        except ValidationError:
            error = ToolError("invalid_schema")
        except (TimeoutError, httpx.TimeoutException, psycopg.errors.QueryCanceled) as exc:
            raw, error = exc, ToolError("timeout", retryable=True)
        except psycopg.OperationalError as exc:
            raw, error = exc, ToolError("database_unavailable", retryable=True)
        except psycopg.Error as exc:
            raw, error = exc, ToolError("sql_execution_error")
        except httpx.RequestError as exc:
            raw, error = exc, ToolError("network_error", retryable=True)
        except Exception as exc:
            raw, error = exc, ToolError("unexpected_adapter_error")
        if run.remaining <= 0:
            parsed, error = None, ToolError("wall_time")
        observed = Observation(
            request, purpose, raw, parsed, error, (monotonic() - began) * 1000, run.trace_id
        )
        run.observations.append(observed)
        summary = {}
        if isinstance(parsed, Page):
            summary = {"rows": len(parsed.rows), "next_cursor": parsed.next_cursor}
        if isinstance(parsed, Count):
            summary = {"count": parsed.count}
        if isinstance(parsed, Fingerprint):
            summary["digest"] = parsed.digest
        if isinstance(parsed, Snapshot):
            summary["snapshot"] = parsed.sha256
        run.event(
            "tool",
            purpose=purpose,
            call=request.model_dump(mode="json", exclude={"ids"}),
            targeted_ids=len(request.ids),
            status=error.code if error else "ok",
            retryable=bool(error and error.retryable),
            error_type=type(raw).__name__ if isinstance(raw, Exception) else None,
            latency_ms=round(observed.elapsed_ms, 3),
            **summary,
        )
        return observed


def retry_after_seconds(value: str | None) -> float:
    if not value:
        return 0
    try:
        return (
            float(int(value))
            if value.isascii() and value.isdigit()
            else max(
                0,
                (parsedate_to_datetime(value).astimezone(UTC) - datetime.now(UTC)).total_seconds(),
            )
        )
    except (OverflowError, TypeError, ValueError):
        return 0


def rest_adapter(client: httpx.Client) -> Adapter:
    def execute(call: Call, timeout: float):
        response = client.post(
            "/retrieve",
            json=call.model_dump(mode="json"),
            timeout=timeout,
            headers={"X-Retrieval-Budget-Ms": str(max(1, int(timeout * 1000)))},
        )
        if not response.is_success:
            code = response.status_code
            raise ToolError(
                f"http_{code}",
                retryable=code == 429 or 500 <= code < 600,
                retry_after=retry_after_seconds(response.headers.get("Retry-After")),
                raw=response,
            )
        try:
            return response.json()
        except ValueError as exc:
            raise ToolError("invalid_json", raw=response) from exc

    return execute
