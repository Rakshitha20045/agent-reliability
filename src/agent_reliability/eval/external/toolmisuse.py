"""Official ToolMisuseBench grader with original and adapted read-only agents."""

import argparse
from collections import defaultdict
from pathlib import Path
from time import monotonic

from agent_reliability.eval.external.common import (
    DEFAULT_QUOTA,
    TRIAL_SECONDS,
    GroqTransport,
    ProviderStopped,
    pinned_import,
    protocol_digest,
    stable_digest,
)
from agent_reliability.eval.external.journal import run_journal
from agent_reliability.execution import Limits, Run
from agent_reliability.model import MODEL_ID
from agent_reliability.read_replay import ReadReplay

REVISION = "b6ee3412f98d2058ee487e182a72b26c58046d51"
TOOLS = {"get_doc", "search_docs"}


def permitted(name: str, args: dict) -> bool:
    if name == "get_doc":
        return set(args) == {"doc_id"} and isinstance(args["doc_id"], str) and bool(args["doc_id"])
    if name == "search_docs":
        return (
            set(args) == {"query", "top_k"}
            and isinstance(args["query"], str)
            and bool(args["query"].strip())
            and type(args["top_k"]) is int
            and args["top_k"] > 0
        )
    return False


def valid_result(name: str, args: dict, output: dict) -> bool:
    if name == "get_doc":
        doc = output.get("doc")
        return isinstance(doc, dict) and doc.get("id") == args["doc_id"]
    rows = output.get("results")
    if not isinstance(rows, list) or len(rows) > args["top_k"]:
        return False
    identities = []
    for row in rows:
        if not (
            isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and isinstance(row.get("title"), str)
            and type(row.get("score")) is int
            and row["score"] > 0
        ):
            return False
        identities.append(row["id"])
    return len(set(identities)) == len(identities)


def public_observation(observation):
    trace = []
    for entry in observation.transcript:
        clean = dict(entry)
        if isinstance(entry.get("output"), dict):
            clean["output"] = {k: v for k, v in entry["output"].items() if k != "faults"}
        if isinstance(entry.get("error"), dict):
            clean["error"] = {
                **entry["error"],
                "details": {
                    k: v
                    for k, v in entry["error"].get("details", {}).items()
                    if k not in {"faults", "original_error_code"}
                },
            }
        trace.append(clean)
    error = observation.last_error
    if error:
        error = error.model_copy(
            update={
                "details": {
                    k: v
                    for k, v in error.details.items()
                    if k not in {"faults", "original_error_code"}
                }
            }
        )
    return observation.model_copy(update={"transcript": trace, "last_error": error})


class ObservedNative:
    """Record submitted arguments without changing the original agent's observation."""

    def __init__(self, chooser):
        self.chooser = chooser

    def reset(self):
        self.chooser.reset()
        self.first_action = None

    def act(self, observation):
        action = self.chooser.act(observation)
        if action is not None and self.first_action is None:
            self.first_action = action.model_dump()
        return action


class ReadAdapter:
    """Use the same native simulator and grader, retaining the pre-transformation intent."""

    def __init__(self, chooser, action_type, adapt: bool, model=None):
        self.chooser = chooser
        self.action_type = action_type
        self.adapt = adapt
        self.model = model

    def reset(self) -> None:
        self.chooser.reset()
        self.run = Run(Limits(seconds=TRIAL_SECONDS))
        self.replay = ReadReplay(self.run, episode_denial_recheck=True)
        self.ambiguous_rechecked = False
        self.first_action = None
        self.detections = []

    def act(self, native):
        if self.model is not None:
            self.model.check_time()
        obs = public_observation(native)
        error = obs.last_error
        if self.adapt and obs.transcript and self.replay.verified_arguments:
            previous = obs.transcript[-1]
            invalid = error is None and not valid_result(
                self.replay.name, self.replay.arguments, previous.get("output") or {}
            )
            code = error.code if error else ("invalid_schema" if invalid else None)
            if code:
                self.detections.append({"step": len(obs.transcript), "cause": code})
                repair_code = code
                if code == "ambiguous_error" and not self.ambiguous_rechecked:
                    self.ambiguous_rechecked = True
                    repair_code = "service_unavailable"
                remaining = obs.remaining_budget
                if self.replay.eligible(
                    repair_code,
                    steps_left=remaining.steps_left,
                    calls_left=remaining.tool_calls_left,
                ):
                    delay = 0
                    if code == "rate_limited" and error:
                        delay = error.details.get("retry_after_ms", 0)
                        delay = (
                            delay / 1000
                            if type(delay) in {int, float} and 0 <= delay <= 1000
                            else 0
                        )
                    if delay:
                        self.run.backoff(0, delay)
                    self.run.event(
                        "recovery",
                        strategy="replay_authorized_request",
                        cause=code,
                        tool=self.replay.name,
                    )
                    return self.action_type(tool_name=self.replay.name, args=self.replay.arguments)
                if code in {"authz_denied", "invalid_schema"}:
                    return None
            else:
                self.run.event("validated", tool=self.replay.name, completeness="unavailable")
                return None
        action = self.chooser.act(obs)
        if action is None:
            return None
        permitted_action = permitted(action.tool_name, action.args)
        if self.first_action is None:
            self.first_action = action.model_dump()
        self.replay.submitted(action.tool_name, action.args, contract_valid=permitted_action)
        return action


def select_panel(tasks, count):
    by_family = defaultdict(list)
    for task in tasks:
        by_family[task.fault_plan[0].fault_type if task.fault_plan else "clean"].append(task)
    return [
        case
        for family in sorted(by_family)
        for case in sorted(
            by_family[family],
            key=lambda task: stable_digest("toolmisuse-public-panel-v1:" + task.task_id),
        )[:count]
    ]


def score(task, agent, run_episode, mode, model=None) -> dict:
    started = monotonic()
    try:
        scored = run_episode(task, agent)
        if model is not None:
            model.check_time()
    except ProviderStopped as exc:
        return {
            "case": task.task_id,
            "arm": mode,
            "status": "failed_to_run",
            "reason": str(exc),
            "success": False,
            "elapsed_ms": (monotonic() - started) * 1000,
            **(model.metrics() if model is not None else {}),
        }
    first_fault = None
    visible_error = False
    for index, entry in enumerate(scored.transcript, start=1):
        error = entry.get("error") or {}
        output = entry.get("output") or {}
        visible_error |= bool(error)
        flags = error.get("details", {}).get("faults", []) or output.get("faults", [])
        if flags and first_fault is None:
            first_fault = {
                "index": index,
                "tool": entry["tool_name"],
                "args": entry["args"],
                "observation": entry,
            }
    pacing = model.pacing_seconds if model else 0
    proposed = getattr(agent, "first_action", None)
    first = scored.transcript[0] if scored.transcript else None
    return {
        "case": task.task_id,
        "arm": mode,
        "fault": scored.primary_fault,
        "status": "executed",
        "success": scored.success,
        "recovered": scored.recovery_success,
        "fault_exposed": scored.fault_seen,
        "detected": visible_error or bool(getattr(agent, "detections", [])),
        "exposure_signature": stable_digest(first_fault) if first_fault else None,
        "first_observation_digest": stable_digest(first) if first else None,
        "responded_after_exposure": bool(
            first_fault and len(scored.transcript) > first_fault["index"]
        ),
        "visible_tool_error": visible_error,
        "latency_with_pacing_ms": (monotonic() - started) * 1000,
        "first_action": proposed
        or ({"tool_name": first["tool_name"], "args": first["args"]} if first else None),
        "latency_ms": max(0, (monotonic() - started - pacing) * 1000),
        "tool_calls": scored.tool_calls,
        "invalid_calls": scored.invalid_calls,
        "policy_violations": scored.policy_violations,
        "budget_exceeded": scored.budget_exceeded,
        "trace": scored.transcript,
        "framework_events": getattr(getattr(agent, "run", None), "events", []),
        **(model.metrics() if model is not None else {}),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, default=Path(".research/ToolMisuseBench"))
    parser.add_argument("--dataset", type=Path, default=Path(".research/toolmisuse-v0.2"))
    parser.add_argument("--split", choices=("dev", "test_public"), default="test_public")
    parser.add_argument("--live-per-family", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--quota-db", type=Path, default=DEFAULT_QUOTA)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    pinned_import(args.upstream, REVISION)
    from toolmisusebench.baselines import build_agent
    from toolmisusebench.dataset import load_tasks
    from toolmisusebench.harness.runner import run_episode
    from toolmisusebench.types import Action
    from toolmisusebench.version2.llm_agent import OpenAICompatibleToolAgent

    dataset = args.dataset / args.split / "tasks.jsonl"
    tasks = [
        t
        for t in load_tasks(args.dataset, args.split)
        if t.domain == "retrieval" and {s["name"] for s in t.tool_schemas} == TOOLS
    ]
    if not tasks or not dataset.exists():
        raise ValueError(
            "Generate the pinned v0.2 large release with scripts/probe_toolmisuse.py first."
        )
    digest = stable_digest(dataset.read_text(encoding="utf-8"))
    live = args.live_per_family > 0
    cases = select_panel(tasks, args.live_per_family) if live else tasks
    transport = GroqTransport(args.quota_db) if live else None

    class GroqNative(OpenAICompatibleToolAgent):
        def __init__(self, trial):
            super().__init__(
                "https://api.groq.com/openai/v1", MODEL_ID, max_tokens=512, disable_thinking=False
            )
            self.trial = trial

        def _post(self, path, payload):
            return self.trial.create(**payload).model_dump()

    schedule = []
    for case in cases:
        order = ["native", "framework"]
        if int(stable_digest(case.task_id), 16) % 2 == 0:
            order.reverse()
        fault = case.fault_plan[0].fault_type if case.fault_plan else "clean"
        schedule.extend(dict(case=case.task_id, fault=fault, seed=0, arm=arm) for arm in order)
    by_id = {case.task_id: case for case in cases}

    def execute(spec):
        arm = spec["arm"]
        trial = transport.trial() if transport else None
        chooser = GroqNative(trial) if trial else build_agent("instruction_parser")
        agent = (
            ReadAdapter(chooser, Action, arm == "framework", trial)
            if live or arm == "framework"
            else ObservedNative(chooser)
        )
        return score(by_id[spec["case"]], agent, run_episode, arm, trial)

    complete = run_journal(
        args.output,
        {
            "suite": "ToolMisuseBench v0.2 retrieval",
            "upstream": REVISION,
            "protocol": protocol_digest(),
            "dataset_digest": digest,
            "split": args.split,
            "model": MODEL_ID if live else "upstream instruction_parser",
            "cases": [t.task_id for t in cases],
            "panel_per_family": args.live_per_family,
            "schedule": schedule,
            "comparison": "native chooser versus authorized read replay; live labels masked",
            "budget": "native tool caps and shared 150s, 8-request, 9K-token live caps",
        },
        execute,
        resume=args.resume,
    )
    if not complete:
        raise SystemExit("External evaluation paused. Use --resume with the same manifest.")


if __name__ == "__main__":
    main()
