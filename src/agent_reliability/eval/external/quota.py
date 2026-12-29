"""Durable, concurrent-safe request reservations for a shared Groq account."""

import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

from agent_reliability.eval.external.common import ProviderStopped


class QuotaLedger:
    def __init__(self, path: Path, clock=time, daily_tokens=200_000, daily_requests=1000):
        self.path = path
        self.clock = clock
        self.daily_tokens = daily_tokens
        self.daily_requests = daily_requests
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=15)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests "
                "(id INTEGER PRIMARY KEY, started REAL NOT NULL, tokens INTEGER NOT NULL)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS requests_time ON requests(started)")
            db.execute("CREATE TABLE IF NOT EXISTS cooldown (id INTEGER PRIMARY KEY, until REAL)")

    def reserve(self, estimate):
        """Persist the reservation before any network I/O, including after a crash."""
        now = self.clock()
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM requests WHERE started <= ?", (now - 86400,))
            day = db.execute("SELECT count(*), coalesce(sum(tokens), 0) FROM requests").fetchone()
            if day[0] >= self.daily_requests or day[1] + estimate > self.daily_tokens:
                raise ProviderStopped("quota_daily", retryable=True)
            cooldown = db.execute("SELECT until FROM cooldown WHERE id = 1").fetchone()
            minute = db.execute(
                "SELECT started, tokens FROM requests WHERE started > ? ORDER BY started",
                (now - 60,),
            ).fetchall()
            if cooldown and cooldown[0] > now:
                return None, cooldown[0] - now
            if minute and (len(minute) >= 30 or sum(r[1] for r in minute) + estimate > 8000):
                return None, max(0.05, minute[0][0] + 60.05 - now)
            if minute and minute[-1][0] + 2.1 > now:
                return None, minute[-1][0] + 2.1 - now
            reservation = db.execute(
                "INSERT INTO requests(started, tokens) VALUES (?, ?)", (now, estimate)
            ).lastrowid
            return reservation, 0.0

    def reconcile(self, reservation, actual):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("UPDATE requests SET tokens = ? WHERE id = ?", (actual, reservation))

    def defer(self, delay):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute(
                "INSERT INTO cooldown VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET until = max(until, excluded.until)",
                (self.clock() + delay,),
            )
