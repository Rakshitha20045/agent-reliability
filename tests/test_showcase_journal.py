"""Regression coverage for showcase records, without provider or database access."""

from showcase.journal import journal_summary, recorded_result, trace_input


def test_trace_input_retains_call_and_sibling_metadata():
    assert trace_input(
        {
            "call": {"action": "search_docs", "tool": "simulator"},
            "requested_results": 3,
            "query_present": True,
            "document_requested": False,
            "status": "ok",
        }
    ) == {
        "action": "search_docs",
        "tool": "simulator",
        "requested_results": 3,
        "query_present": True,
        "document_requested": False,
    }


def test_journal_summary_reports_known_grades_and_token_coverage():
    rows = [
        {"kind": "manifest", "model": "fixture"},
        {
            "kind": "result",
            "arm": "native",
            "status": "executed",
            "success": False,
            "input_tokens": 0,
        },
        {"policy": "native", "status": "executed", "correct": True, "input_tokens": 4},
        {"policy": "native", "status": "executed"},
        {"kind": "deferred", "arm": "native", "status": "executed", "input_tokens": 33},
    ]
    assert journal_summary(rows) == [
        {
            "Policy": "native",
            "Executed": 3,
            "Graded": 2,
            "Exact successes": 1,
            "Input tokens": 4,
            "Input tokens recorded": 2,
            "Output tokens": None,
            "Output tokens recorded": 0,
        }
    ]


def test_selected_result_keeps_false_zero_and_explicit_null():
    assert recorded_result(
        {
            "answer": None,
            "expected": {"count": 20},
            "success": False,
            "latency_ms": 0,
            "trace": [{"event": "outcome"}],
        }
    ) == {"answer": None, "expected": {"count": 20}, "success": False, "latency_ms": 0}
