import pytest

from agent_reliability.eval.external.report import paired
from agent_reliability.eval.external.retryrealistic import DEVELOPMENT, final_rows, records
from agent_reliability.eval.external.toolmisuse import permitted, valid_result
from agent_reliability.execution import Limits, Run, ToolError
from agent_reliability.read_replay import ReadReplay


def test_read_replay_preserves_authorized_arguments_and_bounds():
    args = {"query": "search original", "top_k": 1}
    state = ReadReplay(Run(Limits()), episode_denial_recheck=True)
    state.submitted("search_docs", args, contract_valid=permitted("search_docs", args))
    args["query"] = "transformed"
    assert state.eligible("missing_required_arg", steps_left=2, calls_left=2)
    assert state.arguments["query"] == "search original"
    assert not state.eligible("missing_required_arg", steps_left=2, calls_left=0)
    assert state.eligible("authz_denied", steps_left=2, calls_left=2)
    assert not state.eligible("authz_denied", steps_left=2, calls_left=2)
    assert not permitted("delete_doc", {"doc_id": "d001"})
    normal = ReadReplay(Run(Limits()))
    normal.submitted("get_doc", {"doc_id": "d001"}, contract_valid=True)
    assert not normal.eligible("authz_denied", steps_left=2, calls_left=2)


def test_document_verification_only_checks_observable_contract():
    assert valid_result("get_doc", {"doc_id": "d001"}, {"doc": {"id": "d001"}})
    assert not valid_result("get_doc", {"doc_id": "d001"}, {"doc": {"id": "d002"}})
    entry = {"id": "d001", "title": "entry", "score": 1}
    assert not valid_result("search_docs", {"top_k": 2}, {"results": [entry, entry]})


def test_sqlite_projection_checks_schema_and_answer_ids():
    case = DEVELOPMENT[0]
    one = {"id": 2, "name": "A", "salary": 150}
    payload = {"columns": list(case.columns), "count": 1, "rows": [one]}
    assert records(payload, case)[0].row_id == 2
    with pytest.raises(ToolError, match="invalid_schema"):
        records({**payload, "count": 2}, case)
    assert final_rows({"rows": [one]}, case.columns) == {"rows": [one]}
    assert final_rows({"rows": [one, one]}, case.columns) is None


def test_report_rejects_duplicates_and_excludes_unmatched_faults_from_effect_size():
    row = {
        "case": "a",
        "fault": "timeout",
        "status": "executed",
        "success": True,
        "fault_exposed": True,
        "exposure_signature": "one",
    }
    other = {**row, "success": False, "exposure_signature": "two"}
    result = paired({"framework": [row], "native": [other]}, "native")
    assert result["unequal_or_missing_exposure"] == 1
    assert result["faulted_delta_pp"] is None
    with pytest.raises(ValueError, match="Duplicate"):
        paired({"framework": [row, row], "native": [other]}, "native")
