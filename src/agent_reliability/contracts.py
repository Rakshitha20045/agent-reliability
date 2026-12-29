from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
RowID = Annotated[int, Field(gt=0)]
Operation = Literal["count", "list", "sales", "quantity_by_country"]
Action = Literal["page", "count", "fingerprint", "ids", "snapshot"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Scope(Contract):
    start: date
    end: date
    country: Text | None = None
    stock_code: Text | None = None

    @model_validator(mode="after")
    def date_order(self):
        if self.start >= self.end:
            raise ValueError("Start must precede the exclusive end date.")
        return self


class Intent(Contract):
    operation: Operation
    scope: Scope


class Row(Contract):
    row_id: RowID
    invoice: str | None
    stock_code: str | None
    description: str | None
    quantity: int | None
    occurred_at: datetime
    price: Decimal | None
    country: str | None


class Call(Contract):
    tool: str
    action: Action
    scope: Scope
    cursor: RowID | None = None
    ids: tuple[RowID, ...] = Field(default=(), max_length=250)

    @model_validator(mode="after")
    def action_arguments(self):
        if (self.ids and self.action != "ids") or (self.action == "ids" and not self.ids):
            raise ValueError("IDs are required only for targeted retrieval.")
        if self.cursor is not None and self.action != "page":
            raise ValueError("Only pagination accepts a cursor.")
        if len(set(self.ids)) != len(self.ids):
            raise ValueError("Requested IDs must be unique.")
        return self


class Page(Contract):
    rows: tuple[Row, ...] = Field(max_length=2500)
    next_cursor: RowID | None = None


class Count(Contract):
    count: int = Field(ge=0)


class Fingerprint(Count):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    ids: tuple[RowID, ...] | None = Field(default=None, max_length=250)

    identity_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Snapshot(Contract):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Value(Contract):
    count: int | None = Field(default=None, ge=0)
    sales: Decimal | None = None
    groups: dict[str, int] | None = None
    digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Verdict(StrEnum):
    COMPLETE = "complete"
    VERIFIED = "verified"
    RECOVERED = "recovered"
    UNVERIFIED = "unverified"
    FAILED = "failed"
