"""Exercise the installed LangChain and Groq SDK wire formats with a local transport."""

import json

import httpx

from agent_reliability.model import MODEL_ID, GptOssChat, run_probe


def test_serializes_separate_provider_requests():
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert body["model"] == MODEL_ID
        assert body["include_reasoning"] is False
        assert "reasoning_format" not in body
        if "tools" in body:
            assert "response_format" not in body
            assert body["tool_choice"]["function"]["name"] == "ProbeValue"
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call1",
                        "type": "function",
                        "function": {"name": "ProbeValue", "arguments": '{"value":17}'},
                    }
                ],
            }
            finish = "tool_calls"
        else:
            assert body["response_format"]["type"] == "json_schema"
            assert body["response_format"]["json_schema"]["strict"] is True
            message = {"role": "assistant", "content": '{"value":17}'}
            finish = "stop"
        return httpx.Response(
            200,
            json={
                "id": "fixture",
                "created": 0,
                "model": MODEL_ID,
                "object": "chat.completion",
                "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 9, "total_tokens": 39},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        chat = GptOssChat(
            model=MODEL_ID,
            api_key="transport-fixture",
            http_client=client,
            model_kwargs={"include_reasoning": False},
            max_retries=0,
        )
        assert run_probe(chat)["parsed"] == 17
    assert len(requests) == 2
