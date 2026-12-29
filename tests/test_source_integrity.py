import os
import statistics
import zipfile
from datetime import datetime
from time import perf_counter_ns

import pytest
from openpyxl import Workbook

from agent_reliability.contracts import Count, Intent, Page, Row, Scope, Snapshot, Value, Verdict
from agent_reliability.execution import Limits, Registered, Run
from agent_reliability.ingest import BOOK, HEADERS, SHEETS, sha256
from agent_reliability.recovery import Policy
from agent_reliability.retail import fingerprint, matches
from agent_reliability.runtime import SAFE_ACTIONS, RetrievalRequest, execute
from agent_reliability.source_reference import Reference, build

SCOPE = Scope(start="2011-01-01", end="2011-02-01")
DATE = datetime(2011, 1, 5)
CASES = {
    "healthy": (True, True, "source_integrity_agrees"),
    "ingestion_missing": (True, False, "shared_snapshot_integrity_mismatch"),
    "deleted": (True, False, "shared_snapshot_integrity_mismatch"),
    "shared_incomplete": (True, False, "shared_snapshot_integrity_mismatch"),
    "modified_value": (True, False, "shared_snapshot_integrity_mismatch"),
    "replacement": (True, False, "shared_snapshot_integrity_mismatch"),
    "stale_version": (True, False, "dataset_version_mismatch"),
    "duplicate": (True, True, "source_integrity_agrees"),
    "unsupported": (True, False, "source_scope_unsupported"),
    "rest_only": (True, True, "source_integrity_agrees_rest_disagreement"),
}


class FixtureAgent:
    def choose(self, intent, run):
        return RetrievalRequest(tool="rest", **intent.scope.model_dump(mode="json"))

    def finalize(self, intent, candidate, run):
        return Value(count=candidate.count)


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    folder = tmp_path_factory.mktemp("excel-reference")
    path = folder / BOOK
    book = Workbook()
    book.remove(book.active)
    first, second = [book.create_sheet(name) for name in SHEETS]
    for sheet in (first, second):
        sheet.append(HEADERS)
    first.append(["90", "X", None, 1, DATE, 0.2, None, "France"])
    first.append(["90", "X", None, 1, DATE, 0.2, None, "France"])
    first.append([None] * 8)
    first.append(["C31", "X", 234, -1, DATE, 1, None, "France"])
    second.append(["2", "Y", None, 3, DATE, 0, None, None])
    book.save(path)
    archive = folder / "source.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.write(path, BOOK)
    reference = build(archive, sha256(archive))
    rows = [
        Row(
            row_id=1000002 + offset,
            invoice="90",
            stock_code="X",
            description=None,
            quantity=1,
            occurred_at=DATE,
            price="0.2",
            country="France",
        )
        for offset in (0, 1)
    ]
    rows += [
        Row(
            row_id=1000005,
            invoice="C31",
            stock_code="X",
            description="234",
            quantity=-1,
            occurred_at=DATE,
            price="1",
            country="France",
        ),
        Row(
            row_id=2000002,
            invoice="2",
            stock_code="Y",
            description=None,
            quantity=3,
            occurred_at=DATE,
            price="0",
            country=None,
        ),
    ]
    assert reference.total == fingerprint(rows)
    return reference, rows


def fixture(source, name):
    reference, rows = source
    rows = list(rows)
    sql = rows.copy()
    if name == "ingestion_missing":
        sql = [row for row in rows if row.row_id != 1000003]
    elif name == "deleted":
        del sql[1]
    elif name == "shared_incomplete":
        sql = sql[:2]
    elif name == "modified_value":
        sql[0] = sql[0].model_copy(update={"quantity": 97})
    elif name == "replacement":
        sql[0] = sql[0].model_copy(update={"row_id": 1000040})
    rest = sql[1:] if name == "rest_only" else sql
    version = "a" * 64 if name == "stale_version" else reference.archive_sha256
    scope = SCOPE
    if name == "unsupported":
        scope = scope.model_copy(update={"stock_code": "X"})
    if name == "duplicate":
        scope = scope.model_copy(update={"country": "France"})

    def bind(records):
        def handle(call, timeout):
            selected = sorted(
                (row for row in records if matches(call.scope, row)), key=lambda r: r.row_id
            )
            if call.action == "snapshot":
                return Snapshot(sha256=version)
            if call.action == "fingerprint":
                return fingerprint(selected)
            if call.action == "count":
                return Count(count=len(selected))
            if call.action == "ids":
                selected = [row for row in selected if row.row_id in call.ids]
            return Page(rows=tuple(selected))

        return Registered(handle, SAFE_ACTIONS)

    return Intent(operation="count", scope=scope), {"rest": bind(rest), "sql": bind(sql)}


def run_trial(intent, registry, reference):
    run = Run(Limits())
    start = perf_counter_ns()
    outcome = execute(intent, FixtureAgent(), registry, Policy.ADAPTIVE, run, reference=reference)
    return outcome, run, (perf_counter_ns() - start) / 1e6


@pytest.mark.parametrize("name", CASES)
def test_source_integrity_matrix(source, name):
    reference, _ = source
    intent, registry = fixture(source, name)
    old, old_run, _ = run_trial(intent, registry, None)
    new, run, _ = run_trial(intent, registry, reference)
    old_ok, new_ok, reason = CASES[name]
    success = {Verdict.VERIFIED, Verdict.RECOVERED}
    assert (old.verdict in success, new.verdict in success) == (old_ok, new_ok)
    assert new.reason == reason
    if name != "unsupported":

        def flagged(verdict, events):
            return verdict == Verdict.UNVERIFIED or any(
                event["event"] == "diagnosis" and event["verdict"] in {"invalid", "incomplete"}
                for event in events
            )

        assert flagged(old.verdict, old_run.events) == (name == "rest_only")
        assert flagged(new.verdict, run.events) == (name not in {"healthy", "duplicate"})
    if not new_ok:
        assert new.value is None
    if name in {
        "ingestion_missing",
        "deleted",
        "shared_incomplete",
        "modified_value",
        "replacement",
    }:
        event = next(r for r in run.events if r["event"] == "source_integrity")
        expected = {"modified_value": "content_discrepancy", "replacement": "identity_mismatch"}
        assert event["difference"] == expected.get(name, "missing_rows")
        if name == "shared_incomplete":
            assert event["grouped_deltas"] == [
                {"country": "France", "expected": 3, "observed": 2},
                {"country": None, "expected": 1, "observed": 0},
            ]
    if name == "rest_only":
        assert new.verdict == Verdict.RECOVERED


def test_manifest_rejects_stale_archive_and_schema(source, tmp_path):
    reference, _ = source
    path = tmp_path / "reference.json"
    path.write_text(reference.model_dump_json(), encoding="utf-8")
    assert Reference.read(path, reference.archive_sha256) == reference
    with pytest.raises(ValueError, match="expected snapshot"):
        Reference.read(path, "a" * 64)
    path.write_text(
        reference.model_copy(update={"schema_version": 0}).model_dump_json(), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="manifest version"):
        Reference.read(path, reference.archive_sha256)


@pytest.mark.skipif(os.getenv("MEASURE_SOURCE_INTEGRITY") != "1", reason="Opt-in timing sample")
def test_measure_fixture_overhead(source):
    for name in CASES:
        intent, registry = fixture(source, name)
        results = [[], []]
        for repeat in range(20):
            for index in (0, 1) if repeat % 2 == 0 else (1, 0):
                _, run, ms = run_trial(intent, registry, source[0] if index else None)
                results[index].append((ms, run.calls["tool"], run.calls["evidence"]))
        print(
            name,
            [tuple(round(statistics.median(values), 3) for values in zip(*r)) for r in results],
        )


@pytest.fixture(scope="module")
def disposable_db():
    """Create a randomly named database; never issue writes against the configured database."""
    from pathlib import Path
    from uuid import uuid4

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    admin = os.getenv("SOURCE_INTEGRITY_TEST_DSN")
    if not admin:
        pytest.skip("Set SOURCE_INTEGRITY_TEST_DSN to a disposable PostgreSQL server")
    name = "ar_source_test_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        dsn = make_conninfo(admin, dbname=name)
        try:
            init = Path("infra/init.sql").read_text()
            with psycopg.connect(dsn) as database:
                database.execute(
                    "CREATE SCHEMA retail;" + init.split("CREATE SCHEMA retail;", 1)[1]
                )
            yield dsn
        finally:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.mark.parametrize("name", CASES)
def test_disposable_postgres(source, disposable_db, name):
    import psycopg
    from fastapi.testclient import TestClient

    from agent_reliability.api import create_app
    from agent_reliability.execution import rest_adapter
    from agent_reliability.runtime import adapters

    reference, complete = source
    with psycopg.connect(disposable_db) as db:
        db.execute("TRUNCATE retail.lines, retail.snapshot")
        for row in complete:
            if name == "ingestion_missing" and row.row_id == 1000003:
                continue
            db.execute(
                """INSERT INTO retail.lines
                (row_id, invoice, stock_code, description, quantity, occurred_at, price, country)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    row.row_id,
                    row.invoice,
                    row.stock_code,
                    row.description,
                    row.quantity,
                    row.occurred_at,
                    row.price,
                    row.country,
                ),
            )
        if name == "deleted":
            db.execute("DELETE FROM retail.lines WHERE row_id = 1000003")
        if name == "shared_incomplete":
            db.execute("DELETE FROM retail.lines WHERE row_id IN (1000005, 2000002)")
        if name == "modified_value":
            db.execute("UPDATE retail.lines SET quantity = 97 WHERE row_id = 1000002")
        if name == "replacement":
            db.execute("UPDATE retail.lines SET row_id = 1000040 WHERE row_id = 1000002")
        version = "a" * 64 if name == "stale_version" else reference.archive_sha256
        db.execute("INSERT INTO retail.snapshot VALUES (%s, '{}')", (version,))

    intent, _ = fixture(source, name)
    with TestClient(create_app(disposable_db)) as client:
        registry = adapters(client, disposable_db)
        if name == "rest_only":
            original = rest_adapter(client)

            def incomplete(call, timeout):
                if call.action == "page" and call.cursor is None:
                    page = Page.model_validate(original(call, timeout))
                    return Page(rows=page.rows[1:])
                if call.action == "fingerprint":
                    page = Page.model_validate(
                        original(call.model_copy(update={"action": "page"}), timeout)
                    )
                    return fingerprint(page.rows[1:])
                return original(call, timeout)

            registry["rest"] = Registered(incomplete, SAFE_ACTIONS)
        repeats = 10 if os.getenv("MEASURE_SOURCE_INTEGRITY") == "1" else 1
        samples = [[], []]
        for repeat in range(repeats):
            for index in (0, 1) if repeat % 2 == 0 else (1, 0):
                outcome, run, ms = run_trial(intent, registry, reference if index else None)
                samples[index].append((ms, run.calls["tool"], run.calls["evidence"]))
                success = outcome.verdict in {Verdict.VERIFIED, Verdict.RECOVERED}
                assert success == CASES[name][index]
                if index:
                    assert outcome.reason == CASES[name][2]
        if repeats > 1:
            medians = [
                tuple(round(statistics.median(values), 3) for values in zip(*r)) for r in samples
            ]
            print("postgres", name, medians)


def test_original_snapshot_reference():
    from pathlib import Path

    from fastapi.testclient import TestClient

    from agent_reliability.api import create_app
    from agent_reliability.runtime import adapters

    dsn = os.getenv("SOURCE_INTEGRITY_FULL_READER_DSN")
    if not dsn:
        pytest.skip("Requires an isolated ingested copy of the full dataset")
    ref = Reference.read(Path("data/source-reference.json"))
    assert ref.records == 1_067_371
    intent = Intent(operation="count", scope=SCOPE.model_copy(update={"country": "France"}))
    with TestClient(create_app(dsn)) as client:
        outcome, _, _ = run_trial(intent, adapters(client, dsn), ref)
    assert outcome.verdict == Verdict.VERIFIED and outcome.value == Value(count=675)
