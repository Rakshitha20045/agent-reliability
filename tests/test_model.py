from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage

from agent_reliability.model import MissingCredential, ProbeValue, groq_chat, run_probe


def test_graph_checks_two_separate_model_requests():
    chat = MagicMock()
    chat.bind_tools.return_value.invoke.return_value = AIMessage(
        content="", tool_calls=[{"name": "ProbeValue", "args": {"value": 17}, "id": "first"}]
    )
    chat.with_structured_output.return_value.invoke.return_value = ProbeValue(value=17)
    assert run_probe(chat)["parsed"] == 17
    chat.bind_tools.assert_called_once_with([ProbeValue], tool_choice="ProbeValue")
    chat.with_structured_output.assert_called_once_with(
        ProbeValue, method="json_schema", strict=True
    )


def test_graph_rejects_missing_tool_call():
    chat = MagicMock()
    chat.bind_tools.return_value.invoke.return_value = AIMessage(content="17")
    with pytest.raises(RuntimeError, match="tool call"):
        run_probe(chat)
    chat.with_structured_output.assert_not_called()


def test_live_client_requires_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr("agent_reliability.model.load_dotenv", lambda: None)
    with pytest.raises(MissingCredential, match="GROQ_API_KEY"):
        groq_chat(1, 128)
