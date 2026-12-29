"""Graph layouts for each benchmark and the independent integrity check."""


def layout(rows, connections):
    nodes = {}
    positions = {}
    for row, entries in enumerate(rows):
        for column, (key, title, detail) in enumerate(entries):
            nodes[key] = (title, detail)
            positions[key] = (20 + column * 184, 20 + row * 104)
    links = []
    for start, end in connections:
        x, y = positions[start]
        a, b = positions[end]
        if y == b:
            step = 160 if a > x else 0
            lane = 23 if (end, start) not in connections else 15 if a > x else 31
            edge = f"M {x + step} {y + lane} H {a + 160 - step}"
        elif x == a:
            step = 46 if b > y else 0
            edge = f"M {x + 80} {y + step} V {b + 46 - step}"
        else:
            step = 46 if b > y else 0
            midpoint = min(y, b) + 75
            edge = f"M {x + 80} {y + step} V {midpoint} H {a + 80} V {b + 46 - step}"
        links.append((start, end, edge, ""))
    width = max(x for x, _ in positions.values()) + 180
    height = max(y for _, y in positions.values()) + 66
    return nodes, {"positions": positions, "links": links, "viewBox": f"0 0 {width} {height}"}


RETRY_REALISTIC = layout(
    [
        [
            (
                "model",
                "Monitor baseline",
                "The archived Monitor run issues scoped reads and can veto a final answer.",
            ),
            (
                "gateway",
                "Scoped SQL adapter",
                "Executes a read-only request against the adapted task fixture.",
            ),
            (
                "store",
                "SQLite fixture",
                "The pinned adapted task executes against its source fixture.",
            ),
            (
                "events",
                "Saved grader result",
                "Compares the submitted result with the expected collection for the adapted task.",
            ),
        ],
        [
            (
                "workflow",
                "Framework policy",
                "Coordinates the adapted retrieval and verification stages.",
            ),
            (
                "verify",
                "Check the collection",
                "Uses evidence from the adapted read to diagnose the observed collection.",
            ),
            (
                "plan",
                "Plan recovery",
                "Uses eligible projected or alternate reads and checks the result again.",
            ),
        ],
    ],
    [
        ("model", "gateway"),
        ("gateway", "store"),
        ("store", "gateway"),
        ("gateway", "verify"),
        ("verify", "plan"),
        ("plan", "gateway"),
        ("workflow", "gateway"),
        ("model", "events"),
        ("verify", "events"),
    ],
)

TOOL_MISUSE = layout(
    [
        [
            ("model", "Agent policy", "The native or framework policy chooses a retrieval action."),
            (
                "gateway",
                "Simulator tool call",
                "The action requests a document search or a document by ID.",
            ),
            (
                "store",
                "Retrieval simulator",
                "Returns a retrieval result or a simulated error for this task.",
            ),
        ],
        [
            (
                "plan",
                "Recovery adapter",
                "For eligible cases, the framework can replay an authorized request.",
            ),
            (
                "verify",
                "Response validation",
                "The framework can validate supported response fields. Collection completeness may be unavailable.",
            ),
            (
                "events",
                "Saved grader result",
                "The benchmark grader determines whether the task was completed correctly.",
            ),
        ],
    ],
    [
        ("model", "gateway"),
        ("gateway", "store"),
        ("store", "gateway"),
        ("gateway", "verify"),
        ("verify", "plan"),
        ("plan", "gateway"),
        ("verify", "events"),
    ],
)

INTEGRITY = layout(
    [
        [
            (
                "intent",
                "Source workbook",
                "The pinned Excel snapshot is the source of the retail data.",
            ),
            (
                "workflow",
                "Ingestion",
                "Loads workbook rows and records the source snapshot identity.",
            ),
            (
                "store",
                "Shared PostgreSQL",
                "If the snapshot loses or changes rows, both reads can agree on the same error.",
            ),
            (
                "gateway",
                "REST and SQL reads",
                "These routes independently access the same database.",
            ),
        ],
        [
            (
                "reference",
                "Workbook reference",
                "Builds counts and fingerprints independently from the workbook.",
            ),
            ("verify", "Source comparison", "Compares supported scoped counts and fingerprints."),
            (
                "answer",
                "Verify or withhold",
                "A mismatch can block unsupported answers. The check makes no repairs to the database.",
            ),
        ],
    ],
    [
        ("intent", "workflow"),
        ("workflow", "store"),
        ("store", "gateway"),
        ("intent", "reference"),
        ("reference", "verify"),
        ("gateway", "verify"),
        ("verify", "answer"),
    ],
)
