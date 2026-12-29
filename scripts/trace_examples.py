"""Generate mechanism traces from actual retail data with a deterministic fixture agent."""

import argparse
import json
from pathlib import Path

import httpx

from agent_reliability.contracts import Value
from agent_reliability.eval.faults import Fault
from agent_reliability.eval.local import read_cases
from agent_reliability.eval.oracle import gold
from agent_reliability.execution import Limits, Registered, Run
from agent_reliability.recovery import Policy
from agent_reliability.runtime import RetrievalRequest, adapters, default_dsn, default_url, execute


class Fixture:
    def __init__(self, wrong: bool):
        self.wrong = wrong

    def choose(self, intent, run):
        return RetrievalRequest(tool="rest", **intent.scope.model_dump(mode="json"))

    def finalize(self, intent, value, run):
        return Value(sales="0") if self.wrong else value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cases = {c.id: c for c in read_cases(Path("data/local-cases.json"), "smoke")}
    examples = (
        ("retail_02", "omit_30", False),
        ("retail_06", "clean", False),
        ("retail_02", "persistent", False),
        ("retail_03", "clean", True),
        ("retail_04", "pagination", False),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with (
        httpx.Client(base_url=default_url()) as client,
        args.output.open("x", encoding="utf-8") as output,
    ):
        registry = adapters(client, default_dsn())
        output.write(
            json.dumps(
                {"kind": "manifest", "execution": "fixture model, real UCI data and adapters"}
            )
            + "\n"
        )
        for case_id, injected, wrong_answer in examples:
            case = cases[case_id]
            fault = Fault(injected, 0, "rest")
            injected_registry = {
                name: Registered(fault.wrap(name, entry.handler), entry.actions)
                for name, entry in registry.items()
            }
            run = Run(Limits())
            result = execute(
                case.intent, Fixture(wrong_answer), injected_registry, Policy.ADAPTIVE, run
            )
            expected, _ = gold(case.intent)
            output.write(
                json.dumps(
                    {
                        "case": case_id,
                        "fault": "wrong_answer" if wrong_answer else injected,
                        "seed": 0,
                        "policy": Policy.ADAPTIVE.value,
                        "verdict": result.verdict.value,
                        "reason": result.reason,
                        "calls": dict(run.calls),
                        "trace": run.events,
                        "answer": result.value.model_dump(mode="json", exclude_none=True)
                        if result.value
                        else None,
                        "expected": expected.model_dump(mode="json", exclude_none=True),
                    }
                )
                + "\n"
            )


if __name__ == "__main__":
    main()
