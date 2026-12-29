"""Fetch and transactionally ingest the pinned UCI Online Retail II workbook."""

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

import httpx
import psycopg
from dotenv import load_dotenv
from openpyxl import load_workbook
from psycopg.types.json import Jsonb

from agent_reliability.api import ADMIN_LOCAL

SOURCE = "https://archive.ics.uci.edu/static/public/502/online%2Bretail%2Bii.zip"
SOURCE_SHA256 = "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb"
BOOK = "online_retail_II.xlsx"
HEADERS = (
    "Invoice",
    "StockCode",
    "Description",
    "Quantity",
    "InvoiceDate",
    "Price",
    "Customer ID",
    "Country",
)
SHEETS = ("Year 2009-2010", "Year 2010-2011")
COLUMNS = (
    "row_id, invoice, stock_code, description, quantity, occurred_at, price, customer_id, country"
)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(path: Path) -> None:
    if path.exists():
        if sha256(path) != SOURCE_SHA256:
            raise ValueError("Local archive differs from the pinned UCI workbook.")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / "download.zip"
        with httpx.stream("GET", SOURCE, timeout=60, follow_redirects=True) as response:
            response.raise_for_status()
            with temporary.open("wb") as stream:
                for chunk in response.iter_bytes():
                    stream.write(chunk)
        if sha256(temporary) != SOURCE_SHA256:
            raise ValueError("Download differs from the pinned UCI workbook.")
        temporary.replace(path)


def load(path: Path, dsn: str) -> dict:
    fetch(path)
    with psycopg.connect(dsn) as db:
        db.execute("SELECT pg_advisory_xact_lock(502)")
        saved = db.execute("SELECT sha256, profile FROM retail.snapshot").fetchone()
        if saved:
            if saved[0] != SOURCE_SHA256:
                raise ValueError("The database has a different immutable snapshot.")
            return saved[1]
        profile = {"archive_sha256": SOURCE_SHA256, "sheets": {}}
        with tempfile.TemporaryDirectory(dir=path.parent) as directory:
            workbook_path = Path(directory) / BOOK
            with zipfile.ZipFile(path) as archive, archive.open(BOOK) as source:
                with workbook_path.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
            workbook = load_workbook(workbook_path, read_only=True, data_only=True)
            try:
                with db.cursor().copy(f"COPY retail.lines ({COLUMNS}) FROM STDIN") as copy:
                    for index, name in enumerate(SHEETS, start=1):
                        sheet = workbook[name]
                        records = sheet.iter_rows(values_only=True)
                        if next(records) != HEADERS:
                            raise ValueError(f"Unexpected header in {name}.")
                        count = 0
                        for row_number, row in enumerate(records, start=2):
                            if not any(value is not None for value in row):
                                continue
                            (
                                invoice,
                                stock,
                                description,
                                quantity,
                                occurred,
                                price,
                                customer,
                                country,
                            ) = row
                            copy.write_row(
                                (
                                    index * 1_000_000 + row_number,
                                    invoice,
                                    stock,
                                    description,
                                    quantity,
                                    occurred,
                                    price,
                                    customer,
                                    country,
                                )
                            )
                            count += 1
                        profile["sheets"][name] = count
            finally:
                workbook.close()
        if sum(profile["sheets"].values()) != 1_067_371:
            raise ValueError("Unexpected row count. Ingestion was rolled back.")
        profile["rows"] = db.execute("""
            SELECT count(*), min(occurred_at), max(occurred_at),
                count(*) FILTER (WHERE description IS NULL),
                count(*) FILTER (WHERE customer_id IS NULL),
                count(*) FILTER (WHERE upper(invoice) LIKE 'C%'),
                count(*) FILTER (WHERE quantity < 0),
                count(*) FILTER (WHERE price < 0),
                count(*) FILTER (WHERE price = 0)
            FROM retail.lines
            """).fetchone()
        names = (
            "count",
            "first",
            "last",
            "missing_description",
            "missing_customer_id",
            "cancellations",
            "negative_quantity",
            "negative_price",
            "zero_price",
        )
        profile["rows"] = dict(zip(names, profile["rows"], strict=True))
        profile["extra_duplicate_lines"] = db.execute("""
            SELECT coalesce(sum(c - 1), 0)::bigint
            FROM (
                SELECT count(*) c FROM retail.lines
                GROUP BY invoice, stock_code, description, quantity, occurred_at, price, customer_id, country
            ) AS duplicates
            """).fetchone()[0]
        profile = json.loads(json.dumps(profile, default=str))
        db.execute("INSERT INTO retail.snapshot VALUES (%s, %s)", (SOURCE_SHA256, Jsonb(profile)))
        db.execute("ANALYZE retail.lines")
        return profile


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("data/raw/online-retail-ii.zip"))
    parser.add_argument("--profile", type=Path, default=Path("data/profile.json"))
    args = parser.parse_args()
    profile = load(args.archive, os.environ.get("INGEST_DATABASE_URL", ADMIN_LOCAL))
    args.profile.parent.mkdir(parents=True, exist_ok=True)
    args.profile.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(profile, indent=2))


if __name__ == "__main__":
    main()
