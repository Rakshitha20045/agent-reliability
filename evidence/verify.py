"""Check evidence hashes and the main published claims without external services."""
import hashlib
import json
from pathlib import Path
import re
from statistics import median

ROOT = Path(__file__).resolve().parent


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8-sig"))


def key(row):
    return row["scenario"], row["condition"], row["seed"]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def compare(name, left, right):
    data = read(f"outcomes/{name}.json")
    pairs = []
    for policy in (left, right):
        arm = [row for row in data if row["policy"] == policy]
        indexed = {key(row): row for row in arm}
        check(len(arm) == len(indexed), f"Duplicate outcomes: {name}/{policy}")
        pairs.append(indexed)
    check(pairs[0].keys() == pairs[1].keys(), f"Unpaired outcomes: {name}")
    return [(pairs[0][k], pairs[1][k]) for k in pairs[0]]


def successes(pairs, field="correct"):
    return tuple(sum(row[side][field] is True for row in pairs) for side in (0, 1))


def matched(pairs):
    return [
        (a, b) for a, b in pairs
        if a["status"] == b["status"] == "executed"
        and a["exposure_group"] and a["exposure_group"] == b["exposure_group"]
    ]


def main():
    listed = set()
    for line in (ROOT / "SHA256SUMS").read_text(encoding="utf-8-sig").splitlines():
        digest, name = line.split("  ", 1)
        path = ROOT / name
        check(path.resolve().is_relative_to(ROOT), f"Invalid path: {name}")
        check(hashlib.sha256(path.read_bytes()).hexdigest() == digest, f"Checksum mismatch: {name}")
        listed.add(name)
    actual = {
        p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")
        if p.is_file() and p.name != "SHA256SUMS"
    }
    check(listed == actual, "Package inventory does not match SHA256SUMS.")
    for name in actual:
        s = (ROOT / name).read_text(encoding="utf-8-sig")
        check(not re.search(r"gsk_[A-Za-z0-9]{25,}|(?i:postgres(?:ql)?://[^@\s]+@)|(?i:[a-z]:[/\\](?:users|agent-reliability)\b)", s), f"Sensitive pattern: {name}")
    rr = compare("retryrealistic/rr-enhanced-live", "monitor", "enhanced")
    check((len(rr), successes(rr)) == (60, (25, 60)), "RetryRealistic accuracy")
    rm = matched(rr)
    check((len(rm), successes(rm, "recovered")) == (33, (13, 33)), "RetryRealistic recovery")
    for field, expected in (
        ("api_requests", (251, 60)), ("total_tokens", (251200, 34651)),
    ):
        usage = read("summaries/rr-enhanced-live.json")["historical_execution_usage_comparison"][0]
        sides = ("baseline_metrics", "framework_metrics")
        observed = tuple(usage[s]["estimated_usage"][field]["value"] for s in sides)
        check(observed == expected, f"RetryRealistic {field}")
    det = compare("toolmisusebench/toolmisuse-deterministic", "native", "framework")
    check((len(det), successes(det)) == (324, (297, 324)), "Deterministic ToolMisuseBench")
    tmb = compare("toolmisusebench/toolmisuse-enhanced-live", "native", "framework")
    check((len(tmb), successes(tmb)) == (98, (57, 80)), "Live ToolMisuseBench accuracy")
    tm = matched(tmb)
    check((len(tm), successes(tm, "recovered")) == (71, (52, 71)), "Live ToolMisuseBench recovery")
    fresh = [(a, b) for a, b in tmb if a["provenance"] == b["provenance"] == "fresh_live"]
    check(len(fresh) == 79, "Fresh ToolMisuseBench denominator")
    for field, expected in (
        ("api_requests", (152, 79)), ("total_tokens", (56356, 24777)),
        ("estimated_usd", (.023939, .010347)),
    ):
        observed = tuple(round(sum(pair[s][field] or 0 for pair in fresh), 6) for s in (0, 1))
        check(observed == expected, f"Fresh ToolMisuseBench {field}")
    for field, expected in (
        ("latency_ms", (1048, 574)), ("paced_latency_ms", (12377, 6213)),
    ):
        values = [[pair[s][field] for pair in fresh if pair[s][field] is not None] for s in (0, 1)]
        check([len(x) for x in values] == [77, 79], "Fresh timing denominator")
        check(tuple(round(median(x)) for x in values) == expected, f"Fresh {field}")
    overlap = compare("toolmisusebench/toolmisuse-original-enhanced-overlap", "original", "enhanced")
    check((len(overlap), successes(overlap)) == (23, (18, 16)), "Old/new overlap")
    source = compare("source-integrity/source-integrity", "source_off", "source_on")
    unsafe = [pair for pair in source if pair[0]["fault_exposed"]]
    check((len(unsafe), successes(unsafe, "detected")) == (7, (1, 7)), "Source integrity")
    for cohort, n, expected, reduction in [
        ("local-deterministic", 20, 19, None),
        ("local-live-development", 12, 12, 29),
        ("local-live-held-out", 11, 11, 27),
    ]:
        pairs = compare(f"local/{cohort}", "B4", "B5")
        check((len(pairs), successes(pairs)) == (n, (expected, expected)), cohort)
        if reduction is not None:
            dense, adaptive = (sum(pair[s]["evidence_calls"] for pair in pairs) for s in (0, 1))
            check(round((1 - adaptive / dense) * 100) == reduction, f"{cohort} evidence calls")
    print(f"Validated {len(listed)} package files and all headline comparisons.")


if __name__ == "__main__":
    main()

