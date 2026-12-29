"""Groq chat client construction and live compatibility probe."""

import os
from typing import TypedDict

from dotenv import load_dotenv
from groq import GroqError
from langchain_groq import ChatGroq
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict

MODEL_ID = "openai/gpt-oss-120b"
PRICE_PER_MILLION_TOKENS = (0.33, 0.71)


class MissingCredential(RuntimeError):
    pass


class GptOssChat(ChatGroq):
    @property
    def _default_params(self) -> dict:
        # LangChain otherwise sends reasoning_format=null even for GPT-OSS.
        params = super()._default_params
        params.pop("reasoning_format", None)
        return params


def groq_chat(timeout: float, max_tokens: int) -> ChatGroq:
    load_dotenv()
    if not os.environ.get("GROQ_API_KEY", "").strip():
        raise MissingCredential("Set GROQ_API_KEY in the environment or .env.")
    return GptOssChat(
        model=MODEL_ID,
        temperature=0,
        max_tokens=max_tokens,
        timeout=timeout,
        max_retries=0,
        model_kwargs={"include_reasoning": False},
    )


class ProbeValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


class ProbeState(TypedDict, total=False):
    tool_arguments: dict
    parsed: int


def run_probe(chat: ChatGroq) -> ProbeState:
    def tool_call(_: ProbeState) -> ProbeState:
        reply = chat.bind_tools([ProbeValue], tool_choice="ProbeValue").invoke(
            "Call ProbeValue once with the integer value 17."
        )
        if len(reply.tool_calls) != 1 or reply.tool_calls[0]["name"] != "ProbeValue":
            raise RuntimeError("The live native tool call was missing or invalid.")
        return {"tool_arguments": reply.tool_calls[0]["args"]}

    def structured_output(state: ProbeState) -> ProbeState:
        result = chat.with_structured_output(ProbeValue, method="json_schema", strict=True).invoke(
            "Return a JSON object whose value field is the integer 17."
        )
        value = ProbeValue.model_validate(state["tool_arguments"]).value
        if value != 17 or result.value != 17:
            raise RuntimeError("The live result failed semantic validation.")
        return {"parsed": result.value}

    graph = StateGraph(ProbeState)
    graph.add_node(tool_call)
    graph.add_node(structured_output)
    graph.add_edge(START, "tool_call")
    graph.add_edge("tool_call", "structured_output")
    graph.add_edge("structured_output", END)
    return graph.compile().invoke({})


def main() -> None:
    try:
        result = run_probe(groq_chat(timeout=30, max_tokens=512))
    except MissingCredential as exc:
        raise SystemExit(str(exc)) from None
    except GroqError as exc:
        status = getattr(exc, "status_code", None)
        raise SystemExit(f"Groq probe failed ({type(exc).__name__}, HTTP {status}).") from None
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    print(
        f"{MODEL_ID}: native tool calling and strict structured output passed ({result['parsed']})."
    )


if __name__ == "__main__":
    main()
