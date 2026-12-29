"""Run each scheduled arm once successfully and retain failed or interrupted attempts."""

import json
import os
from contextlib import contextmanager
from pathlib import Path

KEY_FIELDS = ("case", "fault", "seed", "arm")


def trial_key(row):
    return tuple(row[field] for field in KEY_FIELDS)


@contextmanager
def journal_lock(path):
    """An OS lock releases automatically after process death."""
    with path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def append(stream, row):
    stream.write(json.dumps(row, ensure_ascii=True, allow_nan=False).encode() + b"\n")
    stream.flush()
    os.fsync(stream.fileno())


def read_journal(path, *, writable=None):
    """Reject damage to committed lines. Preserve an interrupted tail before truncating it."""
    data = path.read_bytes()
    cutoff = data.rfind(b"\n") + 1
    if cutoff != len(data):
        if writable is None:
            raise ValueError(f"Uncommitted journal tail in {path}; resume the run first.")
        tail = path.with_suffix(path.suffix + ".partial")
        with tail.open("ab") as output:
            output.write(data[cutoff:] + b"\n")
            output.flush()
            os.fsync(output.fileno())
        writable.seek(cutoff)
        writable.truncate()
        writable.flush()
        os.fsync(writable.fileno())
    return [json.loads(line) for line in data[:cutoff].decode("utf-8-sig").splitlines()]


def journal_state(manifest, rows):
    scheduled = set(map(trial_key, manifest["schedule"]))
    if len(scheduled) != len(manifest["schedule"]):
        raise ValueError("Duplicate scheduled arm")
    attempts = {}
    finished = {}
    for row in rows:
        key = trial_key(row)
        if key not in scheduled or key in finished:
            raise ValueError(f"Unexpected or duplicate scored arm {key}")
        attempt = row["attempt"]
        state = attempts.get(key, (0, None))
        if row["kind"] == "started" and attempt == state[0] + 1:
            attempts[key] = attempt, "started"
        elif row["kind"] in {"deferred", "result"} and state == (attempt, "started"):
            attempts[key] = attempt, row["kind"]
            if row["kind"] == "result":
                finished[key] = row
        else:
            raise ValueError(f"Invalid attempt sequence for {key}")
    return attempts, finished


def run_journal(path: Path, manifest, execute, *, resume=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = json.loads(json.dumps({"kind": "manifest", **manifest}))
    journal_state(header, [])
    with journal_lock(path.with_suffix(path.suffix + ".lock")):
        if resume and not path.is_file():
            raise FileNotFoundError(path)
        with path.open("r+b" if resume else "xb") as stream:
            if resume:
                rows = read_journal(path, writable=stream)
                if not rows or rows[0] != header:
                    raise ValueError("Resume manifest does not match the frozen schedule")
                attempts, finished = journal_state(header, rows[1:])
                stream.seek(0, os.SEEK_END)
            else:
                append(stream, header)
                attempts, finished = {}, {}

            for trial in header["schedule"]:
                key = trial_key(trial)
                if key in finished:
                    continue
                attempt = attempts.get(key, (0, None))[0] + 1
                identity = {**trial, "attempt": attempt}
                append(stream, {**identity, "kind": "started"})
                outcome = execute(trial)
                deferred = outcome.get("retryable", False)
                append(
                    stream, {**outcome, **identity, "kind": "deferred" if deferred else "result"}
                )
                if deferred or outcome.get("stop_run"):
                    return False
    return True
