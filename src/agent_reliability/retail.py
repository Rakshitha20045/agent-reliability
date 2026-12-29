"""Parameterized retrieval and bounded evidence on the immutable retail snapshot."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from time import monotonic

import psycopg
from psycopg.rows import dict_row

from agent_reliability.contracts import (
    Call,
    Count,
    Fingerprint,
    Intent,
    Page,
    Row,
    Scope,
    Snapshot,
    Value,
)

PAGE_SIZE = 2500
EVIDENCE_IDS = 250


class FingerprintBuilder:
    """Incremental canonical digest of ordered visible records and their identities."""

    def __init__(self):
        self.content = hashlib.sha256()
        self.identity = hashlib.sha256()
        self.ids = []
        self.count = 0

    def add(self, row: Row, encoded: bytes) -> None:
        self.count += 1
        if len(self.ids) < EVIDENCE_IDS:
            self.ids.append(row.row_id)
        self.content.update(encoded)
        self.identity.update(f"{row.row_id}\n".encode())

    def result(self) -> Fingerprint:
        return Fingerprint(
            count=self.count,
            digest=self.content.hexdigest(),
            identity_digest=self.identity.hexdigest(),
            ids=tuple(self.ids) if self.count <= EVIDENCE_IDS else None,
        )


def encode_row(row: Row) -> bytes:
    content = row.model_dump(mode="json", exclude={"price"})
    content["price"] = format(row.price.normalize(), "f") if row.price is not None else None
    return json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"


def fingerprint(rows: Iterable[Row]) -> Fingerprint:
    builder = FingerprintBuilder()
    for row in rows:
        builder.add(row, encode_row(row))
    return builder.result()


def matches(scope: Scope, row: Row) -> bool:
    return (
        scope.start <= row.occurred_at.date() < scope.end
        and (scope.country is None or row.country == scope.country)
        and (scope.stock_code is None or row.stock_code == scope.stock_code)
    )


def purchased(row: Row) -> bool:
    return (
        row.quantity is not None
        and row.quantity > 0
        and row.price is not None
        and row.price >= 0
        and row.invoice is not None
        and not row.invoice.upper().startswith("C")
    )


def answer(intent: Intent, rows: Mapping[int, Row]) -> Value:
    match intent.operation:
        case "count":
            return Value(count=len(rows))
        case "list":
            return Value(count=len(rows), digest=fingerprint(rows[k] for k in sorted(rows)).digest)
        case "sales":
            return Value(
                sales=sum((r.quantity * r.price for r in rows.values() if purchased(r)), start=0)
            )
        case "quantity_by_country":
            groups = defaultdict(int)
            for row in rows.values():
                if row.country is not None and purchased(row):
                    groups[row.country] += row.quantity
            return Value(groups=dict(groups))


def where(scope: Scope) -> tuple[str, list]:
    terms = ["occurred_at >= %s", "occurred_at < %s"]
    arguments = [scope.start, scope.end]
    for field in ("country", "stock_code"):
        if (value := getattr(scope, field)) is not None:
            terms.append(f"{field} = %s")
            arguments.append(value)
    return " AND ".join(terms), arguments


class RetailStore:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def execute(self, call: Call, timeout: float) -> Page | Count | Fingerprint | Snapshot:
        deadline = monotonic() + timeout
        clause, params = where(call.scope)

        def remaining_ms() -> int:
            remaining = int((deadline - monotonic()) * 1000)
            if remaining <= 0:
                raise TimeoutError("retrieval deadline")
            return remaining

        def stream_rows(cursor):
            for record in cursor:
                remaining_ms()
                yield Row.model_validate(record)

        with psycopg.connect(
            self.dsn, row_factory=dict_row, connect_timeout=max(1, int(timeout))
        ) as db:
            db.read_only = True
            db.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (f"{remaining_ms()}ms",),
            )
            if call.action == "snapshot":
                versions = db.execute("SELECT sha256 FROM retail.snapshot LIMIT 2").fetchall()
                if len(versions) != 1:
                    raise ValueError("Expected exactly one declared retail snapshot")
                return Snapshot.model_validate(versions[0])
            if call.action == "count":
                return Count.model_validate(
                    db.execute(
                        f"SELECT count(*) AS count FROM retail.visible_lines WHERE {clause}", params
                    ).fetchone()
                )
            if call.action == "fingerprint":
                with db.cursor("fingerprint") as cursor:
                    cursor.execute(
                        f"SELECT * FROM retail.visible_lines WHERE {clause} ORDER BY row_id", params
                    )
                    return fingerprint(stream_rows(cursor))
            if call.action == "ids":
                result = db.execute(
                    f"SELECT * FROM retail.visible_lines WHERE {clause} AND row_id = ANY(%s) ORDER BY row_id",
                    [*params, list(call.ids)],
                )
                return Page(rows=tuple(Row.model_validate(record) for record in result))
            extra = " AND row_id > %s" if call.cursor is not None else ""
            if call.cursor is not None:
                params.append(call.cursor)
            records = db.execute(
                f"SELECT * FROM retail.visible_lines WHERE {clause}{extra} ORDER BY row_id LIMIT %s",
                [*params, PAGE_SIZE + 1],
            ).fetchall()
            rows = tuple(Row.model_validate(record) for record in records[:PAGE_SIZE])
            return Page(
                rows=rows, next_cursor=rows[-1].row_id if len(records) > PAGE_SIZE else None
            )
