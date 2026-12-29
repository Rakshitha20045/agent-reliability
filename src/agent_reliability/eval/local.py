"""Run the preregistered paired local evaluation with the live Groq model."""

import argparse
import hashlib
import itertools
import json
import os
import random
import subprocess
from pathlib import Path
from time import monotonic, sleep
from typing import Literal

import httpx
from pydantic import TypeAdapter

from agent_reliability.contracts import Contract, Intent, Value, Verdict
from agent_reliability.eval.faults import FAULTS, Fault
from agent_reliability.eval.oracle import gold
from agent_reliability.execution import Limits, Registered, Run, retry_after_seconds
from agent_reliability.ingest import SOURCE_SHA256
from agent_reliability.model import MODEL_ID, PRICE_PER_MILLION_TOKENS, MissingCredential, groq_chat
from agent_reliability.recovery import Policy
from agent_reliability.retail import PAGE_SIZE
from agent_reliability.runtime import LiveAgent, adapters, default_dsn, default_url, execute


class Case(Contract):
    id: str
    split: Literal["smoke", "heldout"]
    intent: Intent
    primary: Literal["rest", "sql"]
    faults: tuple[str, ...]


def read_cases(path: Path, split: str) -> list[Case]:
    cases = TypeAdapter(list[Case]).validate_json(path.read_text(encoding="utf-8"))
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Duplicate case ID")
    if any(
        not set(case.faults) <= set(FAULTS) or len(case.faults) != len(set(case.faults))
        for case in cases
    ):
        raise ValueError("Invalid fault schedule")
    return [case for case in cases if split == "all" or case.split == split]


def applicable(fault: str, count: int) -> bool:
    if fault == "pagination":
        return count > PAGE_SIZE
    if count > 0:
        return True
    return fault in {"clean", "timeout", "http_503", "http_429", "sql_failure", "persistent"}


def evaluate(
    case: Case, name: str, seed: int, policy: Policy, registry, expected: Value, count: int
) -> dict:
    key = {"case": case.id, "fault": name, "seed": seed, "policy": policy.value}
    if not applicable(name, count):
        return {**key, "status": "inapplicable"}
    fault = Fault(name, seed, case.primary)
    wrapped = {
        tool: Registered(fault.wrap(tool, adapter.handler), adapter.actions)
        for tool, adapter in registry.items()
    }
    run = Run(Limits())
    started = monotonic()
    outcome = execute(
        case.intent, LiveAgent(case.primary), wrapped, policy, run, starting_tool=case.primary
    )
    latency = (monotonic() - started) * 1000
    completed = outcome.verdict in {Verdict.COMPLETE, Verdict.VERIFIED, Verdict.RECOVERED}
    provider_error = outcome.reason in {"model_unavailable", "model_token_accounting"}
    status = "failed_to_run" if provider_error else "executed"
    if status == "executed" and name != "clean" and fault.exposure is None:
        status = "not_exposed"
    initial = next(
        (
            event
            for event in run.events
            if event["event"] == "tool"
            and event.get("purpose") == "retrieve"
            and event["call"]["tool"] == case.primary
        ),
        {},
    )
    diagnoses = [
        event["cause"]
        for event in run.events
        if event["event"] == "diagnosis"
        and event.get("verdict") in {"invalid", "incomplete"}
        and event.get("observed_tool") == case.primary
    ]
    explicit = initial.get("status") not in {None, "ok"}
    detected = bool(diagnoses) or explicit
    retry_after = max(
        (
            retry_after_seconds(event.get("retry_after"))
            for event in run.events
            if event.get("event") == "model_error" and event.get("status") == 429
        ),
        default=0,
    )
    return {
        **key,
        "status": status,
        "diagnoses": diagnoses or ([initial["status"]] if explicit else []),
        "exposure_signature": fault.exposure,
        "provider_retry_after": retry_after,
        "expected": expected.model_dump(mode="json", exclude_none=True),
        "answer": outcome.value.model_dump(mode="json", exclude_none=True)
        if outcome.value
        else None,
        "success": completed and outcome.value == expected,
        "confident_incorrect": completed and outcome.value != expected,
        "verdict": outcome.verdict.value,
        "reason": outcome.reason,
        "detected": detected,
        "fault_triggered": fault.triggered,
        "latency_ms": latency,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "calls": dict(run.calls),
        "paid_equivalent_usd": (
            run.input_tokens * PRICE_PER_MILLION_TOKENS[0]
            + run.output_tokens * PRICE_PER_MILLION_TOKENS[1]
        )
        / 1_000_000,
        "trace": run.events,
    }


KEY_FIELDS = ("case", "fault", "seed", "policy")


def row_key(row: dict) -> tuple:
    return tuple(row[field] for field in KEY_FIELDS)


def append_rows(output: Path, header: dict, rows, *, resume: bool = False) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.with_name(output.name + ".lock")
    with lock.open("x", encoding="utf-8"):
        pass
    try:
        recorded = set()
        if resume:
            with output.open(encoding="utf-8") as previous:
                if json.loads(next(previous)) != header:
                    raise ValueError("Resume manifest differs from the requested run.")
                for line in previous:
                    key = row_key(json.loads(line))
                    if key in recorded:
                        raise ValueError("Duplicate keys in saved result.")
                    recorded.add(key)
        with output.open("a" if resume else "x", encoding="utf-8") as stream:
            pending = rows(recorded)
            for row in pending if resume else itertools.chain((header,), pending):
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
    finally:
        lock.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("data/local-cases.json"))
    parser.add_argument("--split", choices=("smoke", "heldout", "all"), default="smoke")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument(
        "--policies",
        nargs="+",
        choices=[policy.value for policy in Policy],
        default=[p.value for p in Policy],
    )
    parser.add_argument("--faults", nargs="+", choices=FAULTS)
    parser.add_argument("--interval", type=float, default=8.0)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--case-id", nargs="+", help="Run a documented case-ID subset")
    args = parser.parse_args()
    if args.trials < 1 or args.interval < 0 or len(set(args.policies)) != len(args.policies):
        parser.error("Provide positive trials, a nonnegative interval and unique policies.")
    if args.output.exists() != args.resume:
        parser.error("Use a new output path, or supply --resume for an existing result.")
    try:
        groq_chat(20, 128)
    except MissingCredential as exc:
        parser.exit(2, str(exc) + "\n")
    cases = read_cases(args.cases, args.split)
    if args.case_id:
        if not set(args.case_id) <= {case.id for case in cases}:
            parser.error("A requested case ID does not belong to this split.")
        cases = [case for case in cases if case.id in args.case_id]
    conditions = {
        case.id: [fault for fault in case.faults if not args.faults or fault in args.faults]
        for case in cases
    }
    dsn = default_dsn()
    url = default_url()
    with httpx.Client(base_url=url, follow_redirects=False) as client:
        client.get("/health", timeout=5).raise_for_status()
        registry = adapters(client, dsn)

        def rows(recorded):
            for case in cases:
                expected, count = gold(case.intent)
                for name in conditions[case.id]:
                    for seed in range(args.trials):
                        order = [Policy(tag) for tag in args.policies]
                        random.Random(f"{case.id}:{name}:{seed}").shuffle(order)
                        for policy in order:
                            if (case.id, name, seed, policy.value) in recorded:
                                continue
                            row = evaluate(case, name, seed, policy, registry, expected, count)
                            yield row
                            if row["status"] != "inapplicable":
                                sleep(max(args.interval, row.get("provider_retry_after", 0)))

        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip()
        append_rows(
            args.output,
            {
                "kind": "manifest",
                "suite": "UCI Online Retail II",
                "model": MODEL_ID,
                "revision": revision,
                "protocol_version": 2,
                "snapshot_sha256": SOURCE_SHA256,
                "controlled_starting_tool": True,
                "condition_schedule": conditions,
                "split": args.split,
                "trials": args.trials,
                "policies": args.policies,
                "faults": args.faults,
                "case_manifest_sha256": hashlib.sha256(args.cases.read_bytes()).hexdigest(),
                "limits": Limits().model_dump(),
                "scheduled_cases": [case.id for case in cases],
                "scheduled_arms_per_policy": args.trials
                * sum(
                    1
                    for case in cases
                    for fault in case.faults
                    if not args.faults or fault in args.faults
                ),
                "usd_per_million_tokens": list(PRICE_PER_MILLION_TOKENS),
                "interval": args.interval,
            },
            rows,
            resume=args.resume,
        )


if __name__ == "__main__":
    main()
