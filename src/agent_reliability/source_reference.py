"""Build and read a source reference without querying PostgreSQL or REST."""

import argparse
import json
import shutil
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Annotated

from openpyxl import load_workbook
from pydantic import Field

from agent_reliability.contracts import Contract, Fingerprint, Row, Scope
from agent_reliability.ingest import BOOK, HEADERS, SHEETS, SOURCE_SHA256, sha256
from agent_reliability.retail import FingerprintBuilder, encode_row

SCHEMA_VERSION = 1
SOURCE_VERSION = "UCI-502-Online-Retail-II"
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def country_key(country: str | None) -> str:
    return json.dumps(country, ensure_ascii=False)


class Reference(Contract):
    schema_version: int
    source_version: str
    archive_sha256: Hash
    workbook_sha256: Hash
    total: Fingerprint
    worksheets: dict[str, Fingerprint]
    months: dict[str, Fingerprint]
    countries: dict[str, int]
    month_countries: dict[str, dict[str, Fingerprint]]
    # Months with no records inside these bounds are valid empty scopes.
    first_month: date
    last_month: date
    records: int = Field(ge=0)

    @classmethod
    def read(cls, path: Path, expected_hash: str = SOURCE_SHA256):
        manifest = cls.model_validate_json(path.read_bytes())
        if manifest.schema_version != SCHEMA_VERSION or manifest.source_version != SOURCE_VERSION:
            raise ValueError("Unsupported source manifest version")
        if manifest.archive_sha256 != expected_hash:
            raise ValueError("Source manifest archive differs from the expected snapshot")
        if manifest.records != manifest.total.count or manifest.records != sum(
            entry.count for entry in manifest.worksheets.values()
        ):
            raise ValueError("Inconsistent source manifest totals")
        monthly = {month: entry.count for month, entry in manifest.months.items()}
        grouped = {
            month: sum(entry.count for entry in countries.values())
            for month, countries in manifest.month_countries.items()
        }
        country_totals: Counter[str] = Counter()
        for countries in manifest.month_countries.values():
            country_totals.update({key: entry.count for key, entry in countries.items()})
        if (
            not monthly
            or monthly != grouped
            or sum(monthly.values()) != manifest.records
            or dict(country_totals) != manifest.countries
            or manifest.first_month.strftime("%Y-%m") != min(monthly)
            or manifest.last_month.strftime("%Y-%m") != max(monthly)
            or manifest.first_month.day != 1
            or manifest.last_month.day != 1
        ):
            raise ValueError("Inconsistent source manifest grouping")
        return manifest

    def expected(self, scope: Scope) -> Fingerprint | None:
        start = scope.start
        if start.day != 1 or not self.first_month <= start <= self.last_month or scope.stock_code:
            return None
        next_month = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
        if scope.end != next_month:
            return None
        key = start.strftime("%Y-%m")
        if scope.country is None:
            return self.months.get(key, FingerprintBuilder().result())
        return self.month_countries.get(key, {}).get(
            country_key(scope.country), FingerprintBuilder().result()
        )

    def grouped_deltas(self, scope: Scope, rows: list[Row]) -> list[dict]:
        expected = self.month_countries.get(scope.start.strftime("%Y-%m"), {})
        if scope.country is not None:
            key = country_key(scope.country)
            expected = {key: expected[key]} if key in expected else {}
        actual = Counter(country_key(row.country) for row in rows)
        return [
            {"country": json.loads(key), "expected": count, "observed": actual[key]}
            for key in sorted(expected.keys() | actual.keys())
            if (count := expected[key].count if key in expected else 0) != actual[key]
        ]


def build(archive_path: Path, expected_hash: str = SOURCE_SHA256) -> Reference:
    archive_hash = sha256(archive_path)
    if archive_hash != expected_hash:
        raise ValueError("Source archive differs from the expected snapshot")
    total = FingerprintBuilder()
    sheets = defaultdict(FingerprintBuilder)
    months = defaultdict(FingerprintBuilder)
    partitions = defaultdict(lambda: defaultdict(FingerprintBuilder))
    countries = Counter()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / BOOK
        with zipfile.ZipFile(archive_path) as archive, archive.open(BOOK) as source:
            with path.open("wb") as destination:
                shutil.copyfileobj(source, destination)
        workbook_hash = sha256(path)
        workbook_stream = path.open("rb")
        book = load_workbook(workbook_stream, read_only=True, data_only=True)
        try:
            for index, name in enumerate(SHEETS, 1):
                records = book[name].iter_rows(values_only=True)
                if next(records) != HEADERS:
                    raise ValueError(f"Unexpected source sheet header in {name}")
                for physical_row, values in enumerate(records, 2):
                    if all(value is None for value in values):
                        continue
                    invoice, stock, description, quantity, occurred, price, _, country = values
                    row = Row(
                        row_id=index * 1_000_000 + physical_row,
                        invoice=None if invoice is None else str(invoice),
                        stock_code=None if stock is None else str(stock),
                        description=None if description is None else str(description),
                        quantity=quantity,
                        occurred_at=occurred,
                        price=price,
                        country=None if country is None else str(country),
                    )
                    month = row.occurred_at.strftime("%Y-%m")
                    key = country_key(row.country)
                    countries[key] += 1
                    encoded = encode_row(row)
                    for builder in (total, sheets[name], months[month], partitions[month][key]):
                        builder.add(row, encoded)
        finally:
            book.close()
            workbook_stream.close()
    return Reference(
        schema_version=SCHEMA_VERSION,
        source_version=SOURCE_VERSION,
        archive_sha256=archive_hash,
        workbook_sha256=workbook_hash,
        total=total.result(),
        worksheets={name: sheets[name].result() for name in SHEETS},
        months={key: value.result() for key, value in months.items()},
        countries=dict(countries),
        month_countries={
            month: {key: value.result() for key, value in groups.items()}
            for month, groups in partitions.items()
        },
        first_month=date.fromisoformat(min(months) + "-01"),
        last_month=date.fromisoformat(max(months) + "-01"),
        records=total.count,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/raw/online-retail-ii.zip"))
    parser.add_argument("--output", type=Path, default=Path("data/source-reference.json"))
    args = parser.parse_args()
    manifest = build(args.archive)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(manifest.model_dump_json(indent=2) + "\n")
    print(f"{manifest.records:,} records · {manifest.workbook_sha256}")


if __name__ == "__main__":
    main()
