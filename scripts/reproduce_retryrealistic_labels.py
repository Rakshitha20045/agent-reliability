"""Reaggregate the upstream RetryRealistic labels without running upstream models."""

import argparse
import json
from collections import Counter
from pathlib import Path

from agent_reliability.eval.external.common import pinned_import
from agent_reliability.eval.external.retryrealistic import REVISION


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, default=Path(".research/RetryRealistic"))
    args = parser.parse_args()
    pinned_import(args.upstream, REVISION)
    arms = {}
    row_ids = {}
    for arm in ("baseline", "monitor_full", "monitor_code_only"):
        path = args.upstream / "results" / f"{arm}.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        keys = {(r["task"], r["model"], r["fault"], r["seed"]) for r in rows}
        if len(keys) != len(rows):
            raise ValueError(f"Duplicate upstream labels in {arm}.")
        row_ids[arm] = keys
        labels = Counter(r["label"] for r in rows)
        arms[arm] = {
            "labeled_faulted_runs": len(rows),
            "labels": dict(labels),
            "correct_percent": 100 * labels["correct"] / len(rows),
        }
    print(
        json.dumps(
            {
                "upstream": REVISION,
                "matched_label_keys": len(set.intersection(*row_ids.values())),
                "scope": "original published benchmark labels; no new upstream model execution or judging",
                "arms": arms,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
