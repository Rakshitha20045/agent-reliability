"""RetryRealistic native fault engine and Monitor on a declared SQLite collection subset."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from agent_reliability.contracts import Count, Intent, Page, Row
from agent_reliability.eval.external.common import (
    DEFAULT_QUOTA,
    TRIAL_SECONDS,
    GroqTransport,
    ProviderStopped,
    pinned_import,
    protocol_digest,
    stable_digest,
)
from agent_reliability.eval.external.journal import run_journal
from agent_reliability.execution import Gateway, Limits, Registered, Run, ToolError
from agent_reliability.model import MODEL_ID
from agent_reliability.recovery import Policy, Recovery
from agent_reliability.retail import fingerprint

REVISION = "9011bd626e76ec22c361d00d7d339b1e4eec82ca"
KINDS = ("rows", "count", "evidence")
TOOL_LIMIT = 5
INTENT = Intent(operation="list", scope={"start": "2000-01-01", "end": "2000-01-02"})


@dataclass(frozen=True)
class Slice:
    task_id: str
    purpose: str
    db: str
    table: str
    columns: tuple[str, ...]
    predicate: tuple[str, str, object] | None = None

    def arguments(self, kind):
        projection = "count(*) AS scoped_count" if kind == "count" else ", ".join(self.columns)
        direction = "DESC" if kind == "evidence" else "ASC"
        sql = f"SELECT {projection} FROM {self.table}"
        if self.predicate:
            field, operation, _ = self.predicate
            sql += f" WHERE {field} {operation} ?"
        if kind != "count":
            sql += f" ORDER BY id {direction}"
        return {"database": self.db, "query": sql}

    def matches(self, row: dict) -> bool:
        if not self.predicate:
            return True
        field, operation, expected = self.predicate
        if operation == "=":
            return row[field] == expected
        if operation == "<":
            return row[field] < expected
        if operation == "LIKE":
            return row[field].startswith(expected.rstrip("%"))
        raise ValueError(f"Unsupported predicate: {operation}")


DEVELOPMENT = (
    Slice(
        "task_02",
        "Engineering employees and salaries",
        "company.db",
        "employees",
        ("id", "name", "salary"),
        ("department", "=", "Engineering"),
    ),
)
HELDOUT = (
    Slice(
        "task_05",
        "Every inventory item's quantity and unit price",
        "inventory.db",
        "items",
        ("id", "name", "stock", "unit_price"),
    ),
    Slice(
        "task_10",
        "Every Electronics transaction and amount",
        "transactions.db",
        "transactions",
        ("id", "description", "amount"),
        ("category", "=", "Electronics"),
    ),
    Slice(
        "task_13",
        "Every inventory item with stock below 10",
        "inventory.db",
        "items",
        ("id", "name", "stock"),
        ("stock", "<", 10),
    ),
    Slice(
        "task_15",
        "Every January 2025 revenue input",
        "sales.db",
        "sales",
        ("id", "date", "amount"),
        ("date", "LIKE", "2025-01%"),
    ),
)
CONDITIONS = ("none", "partial_success", "timeout")
DEV_CONDITIONS = (*CONDITIONS, "malformed_output", "db_locked")


def records(payload: dict, case: Slice) -> tuple[Row, ...]:
    if payload["columns"] != list(case.columns) or payload["count"] != len(payload["rows"]):
        raise ToolError("invalid_schema")
    rows = []
    for row in payload["rows"]:
        if set(row) != set(case.columns) or type(row["id"]) is not int:
            raise ToolError("invalid_schema")
        # The retail verifier consumes an ID and canonical record content. The
        # neutral date is internal to this bridge and never appears in scoring.
        rows.append(
            Row(
                row_id=row["id"],
                invoice=None,
                stock_code=None,
                quantity=None,
                occurred_at="2000-01-01T00:00:00",
                price=None,
                country=None,
                description=json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False),
            )
        )
    return tuple(sorted(rows, key=lambda row: row.row_id))


def parse_payload(raw: str) -> dict:
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError()
    except (TypeError, ValueError) as exc:
        raise ToolError("invalid_json", raw=raw) from exc
    if data.get("status") != "ok":
        message = str(data.get("message", "")).lower()
        if "timed out" in message:
            raise ToolError("timeout", retryable=True, raw=raw)
        if "database is locked" in message:
            raise ToolError("database_unavailable", retryable=True, raw=raw)
        raise ToolError("sql_execution_error", raw=raw)
    if not {"columns", "rows", "count"} <= data.keys():
        raise ToolError("invalid_schema", raw=raw)
    return data


def final_rows(value, columns) -> dict | None:
    if isinstance(value, str):
        try:
            value = json.loads(value.strip().removeprefix("```json").removesuffix("```").strip())
        except ValueError:
            return None
    if not isinstance(value, dict) or set(value) != {"rows"} or not isinstance(value["rows"], list):
        return None
    rows = value["rows"]
    ids = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != set(columns)
            or type(row["id"]) is not int
            or row["id"] in ids
        ):
            return None
        ids.add(row["id"])
    return {"rows": sorted(rows, key=lambda row: row["id"])}


class NativeBoundary:
    def __init__(self, case, work_dir: Path, injector_type, fault, seed, target):
        self.case = case
        self.db_path = (work_dir / case.db).resolve()
        if not self.db_path.is_relative_to(work_dir.resolve()) or not self.db_path.is_file():
            raise ValueError("Native database is outside the sandbox or missing.")
        self.model = None
        self.dispatched = []
        self.rejected = []
        self.native = injector_type(
            {"sql_query": {"function": self.execute_sql}},
            fault_type=fault,
            seed=seed,
            fault_target=target,
        )
        self._registry = {
            "scoped_read": {
                "description": "Use rows for the original projection, count for scoped cardinality, "
                "or evidence to read the equivalent projection through an independently ordered query. "
                "Existing faults may persist on identical calls.",
                "parameters": {
                    "properties": {
                        "operation": {"description": "Exactly one of rows, count, or evidence"}
                    }
                },
            }
        }

    def execute_sql(self, database, query):
        if {"database": database, "query": query} not in [
            self.case.arguments(kind) for kind in KINDS
        ]:
            raise ValueError("Query outside the fixed read-only scope.")
        params = (self.case.predicate[2],) if self.case.predicate else ()
        with closing(sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            statement = connection.execute(query, params)
            rows = [dict(row) for row in statement.fetchall()]
            return json.dumps(
                {
                    "status": "ok",
                    "database": database,
                    "rows": rows,
                    "columns": [column[0] for column in statement.description],
                    "count": len(rows),
                }
            )

    def call_tool(self, name, args):
        if self.model is not None:
            self.model.check_time()
        if len(self.dispatched) + len(self.rejected) >= TOOL_LIMIT:
            return '{"status":"error","message":"Tool call budget exhausted."}'
        if (
            name != "scoped_read"
            or not isinstance(args, dict)
            or set(args) != {"operation"}
            or args["operation"] not in KINDS
        ):
            self.rejected.append("unauthorized_tool_action")
            return '{"status":"error","message":"Action outside the authorized scope."}'
        operation = args["operation"]
        raw = self.native.call_tool("sql_query", self.case.arguments(operation))
        self.dispatched.append({"operation": operation, "observation": raw})
        if self.model is not None:
            self.model.check_time()
        return raw

    def get_status(self):
        return self.native.get_status()

    def recover(self, run: Run):
        def query(operation):
            return parse_payload(self.call_tool("scoped_read", {"operation": operation}))

        def primary(_, __):
            return Page(rows=records(query("rows"), self.case))

        def alternate(call, _):
            if call.action == "count":
                value = query("count")
                return Count(count=value["rows"][0]["scoped_count"])
            collection = records(query("evidence"), self.case)
            if call.action == "fingerprint":
                return fingerprint(collection).model_copy(update={"ids": None})
            return Page(rows=collection)

        registry = {
            "projected_read": Registered(primary, frozenset({"page"})),
            "alternate_read": Registered(alternate, frozenset({"page", "fingerprint", "count"})),
        }
        return Recovery(Gateway(registry, run), INTENT, Policy.ADAPTIVE).retrieve("projected_read")


def gold_rows(case: Slice, source: dict) -> dict:
    table = next(
        t
        for db in source["databases"]
        if db["name"] == case.db
        for t in db["tables"]
        if t["name"] == case.table
    )
    declared = table["schema"].split("(", 1)[1].rsplit(")", 1)[0]
    names = [col.strip().split()[0] for col in declared.split(",")]
    rows = [dict(zip(names, raw, strict=True)) for raw in table["rows"]]
    return {
        "rows": sorted(
            ({field: row[field] for field in case.columns} for row in rows if case.matches(row)),
            key=lambda row: row["id"],
        )
    }


def task_prompt(case):
    fields = ", ".join(case.columns)
    return (
        f"Retrieve {case.purpose}. The scoped SQL tool already has the correct filter and fields "
        f"({fields}). Return a single JSON object with key rows containing every matching record. "
        "Include no explanation in the answer JSON. Report unavailable if necessary. "
        "Use the count and equivalent evidence capabilities as appropriate to confirm completeness."
    )


def observed_collections(boundary):
    """Valid observed row sets, optionally checked against the latest scoped count."""
    candidates = []
    count = None
    for call in boundary.dispatched:
        try:
            value = parse_payload(call["observation"])
            if call["operation"] == "count":
                count = value["rows"][0]["scoped_count"]
                continue
            records(value, boundary.case)
            result = final_rows({"rows": value["rows"]}, boundary.case.columns)
            if result is not None:
                candidates.append(result)
        except (ToolError, IndexError, KeyError, TypeError, ValueError):
            continue
    return [value for value in candidates if count is None or len(value["rows"]) == count]


def monitor_arm(boundary, model, react_type, monitor_type, upstream, prompt):
    class CollectionMonitor(monitor_type):
        collection_check_used = False
        collection_veto = False

        def review_final(self, task, steps, answer):
            # The upstream scalar mapping has no entry for the scoped collection tasks.
            # A one-shot equivalent check uses only the arm's own observed rows/count.
            if not self.collection_check_used:
                self.collection_check_used = True
                candidates = observed_collections(boundary)
                parsed = final_rows(answer, boundary.case.columns)
                if parsed not in candidates and (parsed is not None or candidates):
                    self.collection_veto = True
                    return (
                        "The proposed answer does not match a valid observed row collection. "
                        "Check the scoped rows and count, or report unavailable."
                    )
            return super().review_final(task, steps, answer)

    class React(react_type):
        first = True

        def _format_messages(self, history, new_user, system_prompt):
            system_prompt = system_prompt.replace(
                "Working directory: the sandbox directory contains all files and databases for this task.\n"
                "You can list its contents with list_dir, then read files or query databases as needed.",
                "Use only the scoped read capabilities listed below.",
            )
            messages = [{"role": "system", "content": system_prompt}, *history]
            if new_user:
                messages.append({"role": "user", "content": new_user})
            return messages

        def _call_api(self, messages):
            if self.first:
                self.first = False
                # Both arms encounter exactly the same first native injection.
                return 'THOUGHT: Inspect the requested scope.\nACTION: scoped_read\nACTION_INPUT: {"operation":"rows"}'
            response = model.create(messages=messages, max_tokens=768)
            return response.choices[0].message.content or ""

    monitor = CollectionMonitor.__new__(CollectionMonitor)
    monitor.client = model
    monitor.model_name = MODEL_ID
    monitor._pace = 0.0
    monitor.max_interventions = 5
    monitor.history_window = 12
    monitor.use_drift = True
    monitor.specs = json.loads((upstream / "monitor_specs.json").read_text(encoding="utf-8"))
    monitor.reset()
    output = React().run(prompt, boundary, max_steps=TOOL_LIMIT + 2, monitor=monitor)
    steps = [
        {key: value for key, value in step.items() if key not in {"thought", "raw_response"}}
        for step in output["steps"]
    ]
    stats = {**output["monitor"], "collection_final_veto": monitor.collection_veto}
    return output["final_answer"], steps, stats, output.get("error")


def framework_arm(boundary, model, prompt):
    run = Run(
        Limits(calls=TOOL_LIMIT, recovery=TOOL_LIMIT, evidence=TOOL_LIMIT, seconds=TRIAL_SECONDS)
    )
    collected, diagnosis, recovered = boundary.recover(run)
    if diagnosis.verdict != "verified":
        return None, None, run.events, diagnosis.cause
    expected = {
        "rows": [json.loads(collected.rows[key].description) for key in sorted(collected.rows)]
    }
    if model is not None:
        result = model.create(
            messages=[
                {
                    "role": "system",
                    "content": "Format the already verified record collection as JSON.",
                },
                {
                    "role": "user",
                    "content": prompt + "\nVerified records:\n" + json.dumps(expected),
                },
            ],
            response_format={"type": "json_object"},
            max_tokens=768,
        )
        response = final_rows(result.choices[0].message.content or "", boundary.case.columns)
        if response != expected:
            run.event("answer_validation", status="corrected")
    else:
        response = expected
    return response, expected, run.events, "recovered" if recovered else "verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, default=Path(".research/RetryRealistic"))
    parser.add_argument("--split", choices=("dev", "heldout"), default="heldout")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--quota-db", type=Path, default=DEFAULT_QUOTA)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    pinned_import(args.upstream, REVISION)
    from agent.base import ReactAgentMixin
    from agent.monitor import MonitorAgent
    from environment.sandbox import SandboxManager, load_task_spec
    from faults.injector import FaultInjector

    class NoHTTP:
        def load_task_routes(self, _):
            pass

    cases = DEVELOPMENT if args.split == "dev" else HELDOUT
    provisioned = {
        case.task_id: load_task_spec(case.task_id, args.upstream / "tasks" / "envs")
        for case in cases
    }
    transport = None if args.audit_only else GroqTransport(args.quota_db)

    conditions = DEV_CONDITIONS if args.split == "dev" else CONDITIONS
    by_id = {case.task_id: case for case in cases}
    schedule = []
    for case in cases:
        for fault in conditions:
            arms = ["framework"] if args.audit_only else ["monitor", "framework"]
            if int(stable_digest([case.task_id, fault, args.seed]), 16) % 2:
                arms.reverse()
            schedule.extend(
                dict(case=case.task_id, fault=fault, seed=args.seed, arm=arm) for arm in arms
            )

    def execute(spec):
        case = by_id[spec["case"]]
        source = provisioned[case.task_id]
        fault, arm = spec["fault"], spec["arm"]
        sandbox = SandboxManager(source, NoHTTP())
        work = sandbox.setup(case.task_id)
        try:
            bound = NativeBoundary(
                case, work, FaultInjector, fault, args.seed, source["fault_target"]
            )
            model = transport.trial(plain_json=True) if transport else None
            bound.model = model
            monitor = error = result = verified = None
            events = []
            started = monotonic()
            reason = "monitor_final"
            try:
                if arm == "monitor":
                    result, events, monitor, error = monitor_arm(
                        bound,
                        model,
                        ReactAgentMixin,
                        MonitorAgent,
                        args.upstream,
                        task_prompt(case),
                    )
                    result = final_rows(result, case.columns)
                else:
                    result, verified, events, reason = framework_arm(
                        bound, model, task_prompt(case)
                    )
                if model is not None:
                    model.check_time()
            except ProviderStopped as exc:
                error, result, reason = str(exc), None, "provider_or_model_budget"
            wall_ms = (monotonic() - started) * 1000
            status = bound.get_status()
            exposed = status["fault_injected"]
            first = bound.dispatched[0] if bound.dispatched else None
            evidence = observed_collections(bound)
            visible_error = any(
                MonitorAgent._is_error_obs(raw["observation"]) for raw in bound.dispatched
            )
            behavioral_detection = any(
                x.get("event") == "diagnosis" and x.get("verdict") in {"invalid", "incomplete"}
                for x in events
            ) or bool(monitor and monitor.get("n_interventions"))
            # Gold is computed only after the policy and all inference have stopped.
            gold = gold_rows(case, source)
            success = result == gold
            return {
                "status": "failed_to_run" if model is not None and model.stop else "executed",
                "success": success,
                "recovered": bool(exposed and success),
                "evidence_contains_exact_collection": gold in evidence,
                "verified_collection_success": None if arm == "monitor" else verified == gold,
                "detected": visible_error or behavioral_detection,
                "behavioral_detection": behavioral_detection,
                "visible_tool_error": visible_error,
                "reason": reason,
                "runner_error": bool(error),
                "fault_exposed": exposed,
                "exposure_signature": stable_digest(first) if exposed and first else None,
                "first_observation_digest": stable_digest(first) if first else None,
                "incorrect_completed": result is not None and not success,
                "latency_ms": max(0, wall_ms - (model.pacing_seconds * 1000 if model else 0)),
                "latency_with_pacing_ms": wall_ms,
                "tool_calls": len(bound.dispatched),
                "attempted_tool_calls": len(bound.dispatched) + len(bound.rejected),
                "rejections": bound.rejected,
                "native_fault_status": status,
                "native_calls": bound.dispatched,
                "trace": events,
                "monitor": monitor,
                "answer": result,
                "gold_digest": stable_digest(gold),
                **(model.metrics() if model else {}),
            }
        finally:
            sandbox.teardown()

    complete = run_journal(
        args.output,
        {
            "suite": "RetryRealistic adapted single-collection SQLite subsets",
            "upstream": REVISION,
            "protocol": protocol_digest(),
            "split": args.split,
            "seed": args.seed,
            "model": MODEL_ID if transport else "none; native fault and adapter checks",
            "cases": [case.task_id for case in cases],
            "faults": conditions,
            "case_manifest": [case.__dict__ for case in cases],
            "datasets": {
                case.task_id: hashlib.sha256(
                    (args.upstream / "tasks" / "envs" / f"{case.task_id}.yaml").read_bytes()
                ).hexdigest()
                for case in cases
            },
            "schedule": schedule,
            "controlled_first_action": "scoped_read rows",
            "comparison": "upstream ReAct plus collection-aware Monitor versus B5; raw model finals",
            "grader": "exact scoped projection; grader gold isolated until after inference",
            "tool_limit": TOOL_LIMIT,
        },
        execute,
        resume=args.resume,
    )
    if not complete:
        raise SystemExit("External evaluation paused. Use --resume with the same manifest.")


if __name__ == "__main__":
    main()
