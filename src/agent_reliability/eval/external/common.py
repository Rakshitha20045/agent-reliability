"""Model transport, time budgets, and provenance for external comparisons."""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

from dotenv import load_dotenv
from groq import Groq, GroqError

from agent_reliability.execution import retry_after_seconds
from agent_reliability.model import MODEL_ID, PRICE_PER_MILLION_TOKENS

FREE_TOKENS_PER_MINUTE = 8000
RUN_TOKENS = 9000
RUN_MODEL_CALLS = 8
TRIAL_SECONDS = 150
PROJECT = Path(__file__).resolve().parents[4]
DEFAULT_QUOTA = PROJECT / ".research/groq-quota.sqlite3"


def pinned_import(path: Path, expected: str) -> None:
    directory = path.resolve()
    actual = subprocess.check_output(
        ["git", "-C", str(directory), "rev-parse", "HEAD"], text=True
    ).strip()
    changed = subprocess.check_output(
        ["git", "-C", str(directory), "status", "--porcelain", "--untracked-files=no"], text=True
    ).strip()
    if actual != expected or changed:
        raise ValueError(f"External checkout must be the unchanged revision {expected}.")
    sys.path.insert(0, str(directory))


def stable_digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def protocol_digest():
    paths = sorted((PROJECT / "src/agent_reliability").rglob("*.py")) + [PROJECT / "uv.lock"]
    return stable_digest(
        {
            p.relative_to(PROJECT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths
        }
    )


class ProviderStopped(RuntimeError):
    def __init__(self, reason, *, retryable=False, stop_run=False):
        super().__init__(reason)
        self.retryable = retryable
        self.stop_run = stop_run


class GroqTransport:
    def __init__(self, quota_path=DEFAULT_QUOTA, *, request_cap=240, token_cap=100_000):
        from agent_reliability.eval.external.quota import QuotaLedger

        load_dotenv(PROJECT / ".env")
        key = os.getenv("GROQ_API_KEY")
        if not key:
            raise ValueError("Configure GROQ_API_KEY for a live external run.")
        self.client = Groq(api_key=key, max_retries=0, timeout=25)
        self.quota = QuotaLedger(quota_path)
        self.total_tokens = 0
        self.total_requests = 0
        self.request_cap = request_cap
        self.token_cap = token_cap

    def trial(self, *, plain_json=False):
        return TrialModel(self, plain_json=plain_json)

    def reserve(self, estimate, deadline):
        if self.total_requests >= self.request_cap or self.total_tokens + estimate > self.token_cap:
            raise ProviderStopped("provider_run_cap", retryable=True)
        while monotonic() < deadline:
            reservation, delay = self.quota.reserve(estimate)
            if reservation is not None:
                self.total_requests += 1
                return reservation
            if monotonic() + delay >= deadline:
                break
            sleep(delay)
        raise ProviderStopped("quota_wait_exceeds_trial", retryable=True)


class TrialModel:
    def __init__(self, transport, *, plain_json=False):
        self.transport = transport
        self.plain_json = plain_json
        self.deadline = monotonic() + TRIAL_SECONDS
        self.calls = []
        self.input_tokens = 0
        self.output_tokens = 0
        self.pacing_seconds = 0.0
        self.errors = []
        self.stop = None
        self.json_requests = 0
        self.chat = self
        self.completions = self

    def check_time(self):
        if self.stop:
            raise self.stop
        if monotonic() >= self.deadline:
            self.fail(ProviderStopped("trial_deadline"))

    def fail(self, stop):
        self.stop = stop
        self.errors.append(str(stop))
        raise stop

    def create(self, **payload):
        self.check_time()
        payload.update(model=MODEL_ID, include_reasoning=False, temperature=0)
        payload.setdefault("max_tokens", 768)
        if self.plain_json and payload.get("response_format") == {"type": "json_object"}:
            del payload["response_format"]
            *prior, last = payload["messages"]
            payload["messages"] = [
                *prior,
                {
                    **last,
                    "content": last["content"]
                    + "\nRespond with one JSON object and no surrounding text.",
                },
            ]
            self.json_requests += 1
        serialized = json.dumps(
            {key: value for key, value in payload.items() if key != "max_tokens"}
        )
        estimate = len(serialized.encode()) // 2 + 192 + payload["max_tokens"]
        if (
            len(self.calls) >= RUN_MODEL_CALLS
            or estimate > FREE_TOKENS_PER_MINUTE
            or self.input_tokens + self.output_tokens + estimate > RUN_TOKENS
        ):
            self.fail(ProviderStopped("model_trial_budget"))
        waiting = monotonic()
        try:
            reservation = self.transport.reserve(estimate, self.deadline)
        except ProviderStopped as exc:
            self.fail(exc)
        finally:
            self.pacing_seconds += monotonic() - waiting
        started = monotonic()
        call = {}
        self.calls.append(call)
        try:
            result = self.transport.client.chat.completions.create(
                **payload, timeout=min(25, max(0.001, self.deadline - started))
            )
        except GroqError as exc:
            status = getattr(exc, "status_code", None)
            call["http_status"] = status
            body = getattr(exc, "body", None)
            detail = body.get("error", body) if isinstance(body, dict) else {}
            code = detail.get("code") if isinstance(detail, dict) else None
            if isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", code):
                call["provider_code"] = code
            if status == 429:
                response = getattr(exc, "response", None)
                wait = (
                    retry_after_seconds(response.headers.get("retry-after")) if response else None
                )
                self.transport.quota.defer(wait or 60)
            self.fail(
                ProviderStopped(
                    f"provider_{status or type(exc).__name__}",
                    retryable=status is None or status in {408, 429} or status >= 500,
                    stop_run=status in {401, 403},
                )
            )
        finally:
            call["latency_ms"] = round((monotonic() - started) * 1000, 3)
        if result.usage is None:
            self.fail(ProviderStopped("missing_provider_usage", retryable=True))
        usage = result.usage
        self.input_tokens += usage.prompt_tokens
        self.output_tokens += usage.completion_tokens
        used = usage.prompt_tokens + usage.completion_tokens
        self.transport.total_tokens += used
        self.transport.quota.reconcile(reservation, used)
        call.update(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens)
        if self.input_tokens + self.output_tokens > RUN_TOKENS:
            self.fail(ProviderStopped("model_trial_budget"))
        self.check_time()
        return result

    def metrics(self):
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "model_calls": len(self.calls),
            "pacing_ms": round(self.pacing_seconds * 1000, 3),
            "model_requests": self.calls,
            "provider_errors": self.errors,
            "json_prompt_requests": self.json_requests,
            "retryable": bool(self.stop and self.stop.retryable),
            "stop_run": bool(self.stop and self.stop.stop_run),
            "paid_equivalent_usd": (
                self.input_tokens * PRICE_PER_MILLION_TOKENS[0]
                + self.output_tokens * PRICE_PER_MILLION_TOKENS[1]
            )
            / 1_000_000,
        }
