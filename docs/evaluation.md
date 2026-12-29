# Evaluation methodology

Use [results](results.md) for measured values and the [evidence package](../evidence/index.md) for frozen cohorts and machine-readable data. Each study has its own contract. A pooled accuracy number would mix different graders, tasks and inference conditions.

## Local retail studies

The [case manifest](../data/local-cases.json) defines typed requests covering counts, lists, purchase metrics, pagination and empty scopes. The deterministic panel executes controlled fixtures without live model calls. The live development and held-out panels use separate saved case selections with Groq GPT-OSS-120B. Within a paired case, the harness holds the query, controlled starting path, permissions, fault condition, seed and limits fixed. Boundary injectors simulate omissions, false-empty results and tool failures without changing the primary snapshot. Independent source-integrity tests use separate controlled fixtures, including shared-snapshot corruption. [Local driver](../src/agent_reliability/eval/local.py) · [Fault injection](../src/agent_reliability/eval/faults.py) · [Source tests](../tests/test_source_integrity.py)

| Arm | Implemented policy |
|---|---|
| B1 standard | Reads with no independent verification or recovery. Completion follows the baseline model-output path. |
| B2 bounded retry | Same baseline path with one bounded retry for an explicitly retryable failure by default. |
| B4 dense verification | Uses scoped count and fingerprint evidence where applicable, then shared recovery and final validation. |
| B5 adaptive verification | Selects count or fingerprint by task and observations, corroborates empty collections, and uses the same recovery and validation code as B4. |

The [oracle](../src/agent_reliability/eval/oracle.py) computes expected results separately from evaluator-only SQL. The runtime cannot consult expected answers. Local success is exact grading with a completed verdict. Deterministic collection checks and historical live judgments remain separately labeled. [Policy implementation](../src/agent_reliability/recovery.py) · [Local reporting](../src/agent_reliability/eval/report.py)

## External studies

| Study | Comparison and grade | Coverage and constraints |
|---|---|---|
| RetryRealistic adapted SQL | Native full Monitor with matched model versus the framework. Exact normalized raw final answer against evaluator-only rows from pinned SQLite fixtures. | Six sources, five fault/clean conditions and two seeds. Archived Monitor and original-framework outcomes are references in the enhanced comparison. Read-only projections exclude the upstream write/report workflow and hosted Judge. [Adapter](../src/agent_reliability/eval/external/retryrealistic.py) · [Frozen main](../evidence/manifests/rr-enhanced-live.json) |
| ToolMisuseBench fixed policy | Native and framework policies execute through the official retrieval simulator and official grading. | 324 eligible public retrieval tasks. Fixed-policy evidence without live inference. [Manifest](../evidence/manifests/toolmisuse-deterministic.json) |
| ToolMisuseBench live | Native model-driven agent versus framework on the pinned simulator and grader, retaining tool permissions and native budgets. | Historical pilot and batches are separate. Latest-build accuracy uses 98 terminal pairs, including 19 reused native arms. Resource comparison uses 79 fresh pairs. [Adapter](../src/agent_reliability/eval/external/toolmisuse.py) · [Latest manifest](../evidence/manifests/toolmisuse-enhanced-live.json) |

Within each live study the comparators use the same GPT-OSS-120B provider setup, task conditions, permitted evidence and budgets. RR main caps each arm at 14,000 tokens, eight model requests, 150 seconds and five attempted tool calls. TMB live uses 9,000 tokens, eight requests and 150 seconds, plus native per-task tool limits. Scenario IDs, fault conditions and seeds are frozen before execution. Seeds govern scenario setup and fault injection. Model sampling can still vary. Strict matched exposure uses both executed arms and equality of the recorded exposure signature. Scheduled faults can remain unexposed after a different tool choice.

[Journal](../src/agent_reliability/eval/external/journal.py) stores started, deferred and terminal rows and resumes by scenario/arm key. [Quota controls](../src/agent_reliability/eval/external/quota.py) track capacity, reservations and cooldown. The latest TMB pair gate reserves 16 requests for two arms plus a 12-request margin. Reused baselines contribute outcomes with provenance and no new usage. Offline aggregate verification does not require the original raw grader inputs.

## Metric definitions

| Metric | Definition |
|---|---|
| Task completion accuracy | Correct outcomes divided by terminal arms within the cohort, including unsuccessful terminal runs. |
| Detection and false positives | Flagged exposed faults over observed faults; flags on explicitly clean arms over clean controls. A scheduled but unexposed fault is a separate case. |
| Recovery | Successful recovery over exposed faults for an arm, including the required grade where the protocol specifies it. Withholding is reported separately. |
| Matched recovery | Successful recovery in each arm over executed pairs with the same recorded fault exposure. |
| Incorrect outcomes | Incorrect completion means a recorded completed answer that fails grading where that label is available. Budget stops, missing finals and provider failures remain separate categories. |
| Requests and tokens | Recorded model requests, including charge-bearing deferred attempts where available. Input/output tokens are provider-reported. Local model events are not complete provider request accounting. |
| Active and paced latency | Active excludes deliberate within-arm provider pacing; paced includes it. Neither includes between-session pauses. Local retail latency is end-to-end. |
| Estimated cost | Usage-equivalent input/output costs based on the recorded study rates. Billing data is outside this evidence. |
| Tool and evidence calls | Dispatched tools and applicable verification calls; attempted calls can include rejected actions. Compare matching populations and distinguish evidence from total calls. |

See [evidence index](../evidence/index.md) for nulls, exclusions and the aggregate verifier. Protocol variants and development calibrations are linked from [results](results.md). See the [benchmark reproduction guide](benchmark-reproduction.md) for pinned inputs and offline commands.
