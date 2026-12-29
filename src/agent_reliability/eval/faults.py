"""Evaluation-only fault injector. Runtime receives ordinary adapters and observations."""

import hashlib
import random
from dataclasses import dataclass

from agent_reliability.contracts import Page
from agent_reliability.execution import Adapter, ToolError

FAULTS = (
    "clean",
    "omit_10",
    "omit_30",
    "omit_50",
    "false_empty",
    "pagination",
    "duplicate",
    "invalid_schema",
    "substitution",
    "wrong_value",
    "timeout",
    "http_503",
    "http_429",
    "sql_failure",
    "persistent",
)


@dataclass
class Fault:
    name: str
    seed: int
    primary: str
    triggered: int = 0
    exposure: str | None = None

    def _record(self, call, page: Page | None = None):
        self.triggered += 1
        if self.exposure is None:
            digest = hashlib.sha256(call.model_dump_json().encode())
            digest.update(f":{self.seed}:{self.name}".encode())
            if page is not None:
                digest.update(page.model_dump_json().encode())
            self.exposure = digest.hexdigest()

    def wrap(self, name: str, adapter: Adapter) -> Adapter:
        def execute(call, timeout):
            if self.name == "clean" or call.action != "page":
                return adapter(call, timeout)
            if self.name == "persistent":
                self._record(call)
                raise ToolError("timeout", retryable=True)
            if name != self.primary or call.cursor is not None:
                return adapter(call, timeout)
            if self.name in {"timeout", "http_503", "http_429", "sql_failure"}:
                if self.triggered == 0:
                    self._record(call)
                    code = "sql_execution_error" if self.name == "sql_failure" else self.name
                    raise ToolError(code, retryable=self.name != "sql_failure")
                return adapter(call, timeout)
            raw = adapter(call, timeout)
            page = Page.model_validate(raw)
            rows = list(page.rows)
            if not rows or (self.name == "pagination" and page.next_cursor is None):
                return raw
            self._record(call, page)
            cursor = page.next_cursor
            match self.name:
                case "false_empty":
                    return {"rows": [], "next_cursor": None}
                case "pagination":
                    cursor = None
                case "duplicate":
                    rows[-1] = rows[0]
                    if len(rows) == 1:
                        rows.append(rows[0])
                case "invalid_schema":
                    return {"rows": [{"row_id": rows[0].row_id}], "next_cursor": cursor}
                case "substitution":
                    rows[-1] = rows[-1].model_copy(update={"row_id": rows[-1].row_id + 3_000_000})
                case "wrong_value":
                    rows[0] = rows[0].model_copy(update={"quantity": (rows[0].quantity or 0) + 1})
                case omitted if omitted.startswith("omit_"):
                    fraction = int(omitted.split("_")[1]) / 100
                    rng = random.Random(hashlib.sha256(f"{self.seed}:{omitted}".encode()).digest())
                    # Keep a pagination boundary row so the next page cannot
                    # silently refill a deliberate interior omission.
                    candidates = range(len(rows) - int(cursor is not None))
                    amount = min(len(candidates), max(1, round(len(rows) * fraction)))
                    removed = set(rng.sample(candidates, amount))
                    rows = [row for index, row in enumerate(rows) if index not in removed]
                case _:
                    raise ValueError(f"Unknown fault {self.name}")
            return {"rows": rows, "next_cursor": cursor}

        return execute
