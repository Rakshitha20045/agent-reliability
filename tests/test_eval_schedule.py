import json

import pytest

from agent_reliability.eval.local import append_rows, row_key
from agent_reliability.eval.report import validate_rows


def test_resume_preserves_finished_arms_and_rejects_changed_manifest(tmp_path):
    path = tmp_path / "run.jsonl"
    header = {
        "kind": "manifest",
        "policies": ["B1", "B5"],
        "trials": 1,
        "condition_schedule": {"c": ["timeout"]},
    }
    one = {"case": "c", "fault": "timeout", "seed": 0, "policy": "B1"}
    two = {**one, "policy": "B5"}
    append_rows(path, header, lambda _: iter([one]))
    assert validate_rows(header, [one]) == {row_key(two)}
    append_rows(
        path,
        header,
        lambda recorded: (r for r in [one, two] if row_key(r) not in recorded),
        resume=True,
    )
    recorded = [json.loads(line) for line in path.read_text().splitlines()][1:]
    assert recorded == [one, two]
    assert not validate_rows(header, recorded)
    with pytest.raises(ValueError, match="Resume manifest"):
        append_rows(path, {**header, "trials": 2}, lambda _: iter([]), resume=True)
    assert [json.loads(line) for line in path.read_text().splitlines()][1:] == recorded
