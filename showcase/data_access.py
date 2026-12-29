"""Presentation-only helpers for the Streamlit showcase."""

import json
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]


def read_json(path: str):
    file = ROOT / path
    return _read_json(file, file.stat().st_mtime_ns)


@st.cache_data(show_spinner=False)
def _read_json(file: Path, modified_ns: int):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def parse_trace(content: bytes) -> list[dict]:
    rows = [json.loads(line) for line in content.decode("utf-8-sig").splitlines() if line.strip()]
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("Each trace line must be an object.")
    return rows


@st.cache_data(show_spinner=False)
def read_trace(path: str) -> list[dict]:
    return parse_trace((ROOT / path).read_bytes())


def term(label: str, description: str) -> None:
    with st.expander(label):
        st.write(description)


def words(value) -> str:
    return str(value).replace("_", " ")


def rate(value) -> str:
    if value is None:
        return "Unavailable"
    return f"{value['numerator']}/{value['denominator']} ({value['value']:.1%})"
