"""Run a typed retail task against the live Groq model and the authorized tools."""

import argparse
import json
from pathlib import Path

import httpx

from agent_reliability.contracts import Intent, Verdict
from agent_reliability.execution import Limits, Run, Stopped
from agent_reliability.model import MissingCredential, groq_chat
from agent_reliability.recovery import Policy
from agent_reliability.runtime import LiveAgent, adapters, default_dsn, default_url, execute
from agent_reliability.source_reference import Reference


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("intent", type=Path, nargs="?")
    parser.add_argument("--question", help="Draft an intent for review without retrieving data")
    parser.add_argument("--save-intent", type=Path, help="Save the drafted intent JSON for review")
    parser.add_argument("--primary", choices=("rest", "sql"), default="rest")
    parser.add_argument(
        "--policy", choices=[policy.value for policy in Policy], default=Policy.ADAPTIVE.value
    )
    parser.add_argument("--trace", type=Path)
    parser.add_argument(
        "--source-manifest", type=Path, help="Require Excel snapshot integrity evidence"
    )
    parser.add_argument("--export", type=Path, help="JSONL export of verified list records")
    args = parser.parse_args()
    if (args.intent is None) == (args.question is None):
        parser.error("Provide a JSON intent or --question.")
    intent = (
        Intent.model_validate_json(args.intent.read_text(encoding="utf-8")) if args.intent else None
    )
    reference = None
    if args.source_manifest:
        if intent is None or not Policy(args.policy).verifies:
            parser.error("--source-manifest requires a reviewed intent and a verifying policy.")
        try:
            reference = Reference.read(args.source_manifest)
        except (OSError, ValueError) as exc:
            parser.error(f"Source manifest rejected: {type(exc).__name__}")
    if args.save_intent and args.question is None:
        parser.error("--save-intent requires --question.")
    if args.question is not None and args.export:
        parser.error("Run a reviewed JSON intent to export its results.")
    if args.export and ((intent and intent.operation != "list") or args.policy in {"B1", "B2"}):
        parser.error("Export requires a list intent and a verifying policy.")
    for path in (args.trace, args.export, args.save_intent):
        if path and path.exists():
            parser.error(f"Output already exists: {path}")
    paths = [path.resolve() for path in (args.trace, args.export, args.save_intent) if path]
    if len(paths) != len(set(paths)):
        parser.error("Use distinct output paths.")
    try:
        groq_chat(20, 128)
    except MissingCredential as exc:
        parser.exit(2, str(exc) + "\n")
    run = Run(Limits())
    agent = LiveAgent(args.primary)
    try:
        if intent is None:
            try:
                draft = agent.interpret(args.question, run)
            except Stopped as exc:
                parser.exit(
                    1, f"Request unresolved ({exc}). Supply a supported structured intent.\n"
                )
            run.event(
                "intent_drafted", intent=draft.model_dump(mode="json"), status="review_required"
            )
            if args.save_intent:
                with args.save_intent.open("x", encoding="utf-8") as stream:
                    stream.write(draft.model_dump_json(indent=2) + "\n")
            print(
                json.dumps(
                    {"status": "scope_review_required", "intent": draft.model_dump(mode="json")},
                    indent=2,
                )
            )
            return
        with httpx.Client(base_url=default_url(), follow_redirects=False) as client:
            result = execute(
                intent,
                agent,
                adapters(client, default_dsn()),
                Policy(args.policy),
                run,
                reference=reference,
            )
    finally:
        if args.trace:
            with args.trace.open("x", encoding="utf-8") as stream:
                for event in run.events:
                    stream.write(json.dumps(event) + "\n")
    if args.export and result.verdict in {Verdict.VERIFIED, Verdict.RECOVERED}:
        with args.export.open("x", encoding="utf-8") as stream:
            for key in sorted(result.rows):
                stream.write(result.rows[key].model_dump_json() + "\n")
    print(
        json.dumps(
            {
                "trace_id": run.trace_id,
                "intent": intent.model_dump(mode="json"),
                "verdict": result.verdict.value,
                "reason": result.reason,
                "value": result.value.model_dump(mode="json", exclude_none=True)
                if result.value
                else None,
            },
            indent=2,
        )
    )
    if result.verdict in {Verdict.UNVERIFIED, Verdict.FAILED}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
