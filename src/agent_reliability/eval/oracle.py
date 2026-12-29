"""Evaluation-only SQL computes gold from the original table with a separate query path."""

import os

import psycopg
from psycopg.rows import dict_row

from agent_reliability.api import ADMIN_LOCAL
from agent_reliability.contracts import Intent, Row, Value
from agent_reliability.retail import fingerprint

SCOPED = """
    SELECT * FROM retail.lines
    WHERE daterange(%(start)s, %(end)s, '[)') @> occurred_at::date
      AND (country IS NOT DISTINCT FROM %(country)s::text OR %(country)s::text IS NULL)
      AND (stock_code IS NOT DISTINCT FROM %(stock_code)s::text OR %(stock_code)s::text IS NULL)
"""
SALE_CONDITION = "quantity > 0 AND price >= 0 AND invoice !~* '^C'"


def gold(intent: Intent) -> tuple[Value, int]:
    with psycopg.connect(
        os.environ.get("INGEST_DATABASE_URL", ADMIN_LOCAL),
        row_factory=dict_row,
        connect_timeout=10,
    ) as db:
        db.read_only = True
        db.execute("SET LOCAL statement_timeout = '60s'")
        params = intent.scope.model_dump()
        clause = f"WITH scoped AS ({SCOPED})"
        count = db.execute(f"{clause} SELECT count(*) FROM scoped", params).fetchone()["count"]
        if intent.operation == "count":
            return Value(count=count), count
        if intent.operation == "sales":
            record = db.execute(
                f"{clause} SELECT coalesce(sum(price * quantity) FILTER (WHERE {SALE_CONDITION}), 0) AS value FROM scoped",
                params,
            ).fetchone()
            return Value(sales=record["value"]), count
        if intent.operation == "quantity_by_country":
            rows = db.execute(
                f"{clause} SELECT country, sum(quantity) AS units FROM scoped "
                f"WHERE country IS NOT NULL AND {SALE_CONDITION} GROUP BY country",
                params,
            )
            return Value(groups={row["country"]: row["units"] for row in rows}), count
        with db.cursor("gold_rows") as cursor:
            cursor.execute(
                f"{clause} SELECT row_id, invoice, stock_code, description, quantity, occurred_at, price, country "
                "FROM scoped ORDER BY row_id",
                params,
            )
            digest = fingerprint(Row.model_validate(row) for row in cursor).digest
        return Value(count=count, digest=digest), count
