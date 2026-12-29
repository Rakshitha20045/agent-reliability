"""Narrow collection API backed by PostgreSQL with a read-only role."""

import os
from typing import Annotated

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException

from agent_reliability.contracts import Call
from agent_reliability.retail import RetailStore

DB_LOCAL = "postgresql://retail_reader:reader_local@127.0.0.1:5434/retail"
API_LOCAL = "http://127.0.0.1:8000"
ADMIN_LOCAL = "postgresql://retail_admin:admin_local@127.0.0.1:5434/retail"


def create_app(dsn: str | None = None) -> FastAPI:
    load_dotenv()
    store = RetailStore(dsn or os.environ.get("DATABASE_URL", DB_LOCAL))
    app = FastAPI(title="Retail read-only collection")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        try:
            with psycopg.connect(store.dsn, connect_timeout=2) as connection:
                connection.execute("SET LOCAL statement_timeout = '1000ms'")
                if (
                    connection.execute("SELECT 1 FROM retail.visible_lines LIMIT 1").fetchone()
                    is None
                ):
                    raise HTTPException(503, "Retail snapshot is empty")
        except psycopg.Error as exc:
            raise HTTPException(503, "Retail snapshot is unavailable") from exc
        return {"status": "ready"}

    @app.post("/retrieve")
    def retrieve(
        call: Call,
        x_retrieval_budget_ms: Annotated[int, Header(ge=1, le=10000)] = 10000,
    ):
        try:
            return store.execute(call, timeout=x_retrieval_budget_ms / 1000)
        except (TimeoutError, psycopg.errors.QueryCanceled) as exc:
            raise HTTPException(504, "Retrieval timed out") from exc
        except psycopg.Error as exc:
            raise HTTPException(503, "Retrieval unavailable") from exc

    return app
