# Benchmark results

Read each result within its cohort. Counts come from the [verified evidence package](../evidence/index.md). Percentage-point changes are absolute differences between unrounded rates. Relative changes divide the difference by the baseline. See [metric definitions](evaluation.md#metric-definitions).

![Task completion across the adapted and public retrieval studies](assets/benchmarks/task-completion.svg)

## Local deterministic evaluation

On 20 controlled scenarios per arm, exact completion was **4/20 (20%)** for B1 standard, **7/20 (35%)** for B2 bounded retry, and **19/20 (95%)** for both B4 dense and B5 adaptive verification. B5 improved over B2 by 60.0 percentage points, or 171.4% relative. Detection over 16 exposed scenarios was 6/16, 6/16, 16/16 and 16/16. Recovery was 0/16, 3/16, 15/16 and 15/16. All arms had 0/4 clean false positives. [Deterministic summary](../evidence/summaries/local-deterministic.json)

## Local live development evaluation

Across 12 scenarios per arm and 48 terminal arms, exact completion was **4/12 (33.3%)**, **7/12 (58.3%)**, **12/12 (100%)** and **12/12 (100%)** in B1/B2/B4/B5 order. Detection was 3/8, 3/8, 8/8 and 8/8. Recovery was 0/8, 3/8, 8/8 and 8/8. Clean false positives were 0/4 each. B5 vs B2 gained 41.7 percentage points or 71.4% relative. [Development summary](../evidence/summaries/local-live-development.json)

## Local live held-out evaluation

Across 11 scenarios per arm and 44 terminal arms, exact completion was **4/11 (36.4%)**, **8/11 (72.7%)**, **11/11 (100%)** and **11/11 (100%)**. Detection was 4/7, 4/7, 7/7 and 7/7. Recovery was 0/7, 4/7, 7/7 and 7/7. Clean false positives were 0/4 each. B5 vs B2 gained 27.3 percentage points or 37.5% relative. [Held-out summary](../evidence/summaries/local-live-held-out.json)

## RetryRealistic original live evaluation

In the 60-pair adapted read-only SQL panel, Monitor completed **25/60 (41.7%)** versus **60/60 (100%)** for the original framework, a gain of 58.3 percentage points or 140% relative. Strict matched recovery was **13/33 (39.4%) → 33/33 (100%)**. The separately preserved aggregation of published upstream labels used its own grading protocol and is outside this adapted result. [Archived main](../evidence/summaries/rr-archived-main.json) · [Upstream labels](../evidence/summaries/rr-upstream-labels.json)

## RetryRealistic enhanced live evaluation

The 60 new enhanced arms completed **60/60**, compared against the same 60 archived Monitor results and 60 archived original framework results. The enhanced version also recovered **33/33** on strict matched Monitor exposures. Both framework versions recovered **48/48** on their identical exposures. Monitor detected 24/48 observed faults and each framework detected 48/48. All three recorded 0/12 clean false flags. There was no task completion gain over the original framework. [Enhanced results](../evidence/summaries/rr-enhanced-live.json)

## ToolMisuseBench deterministic evaluation

Native fixed policy completed **297/324 (91.7%)** versus **324/324 (100%)** for the framework, +8.3 percentage points or +9.1% relative. Matched recovery was **243/270 (90%) → 270/270 (100%)**. The 27 extra completions came from schema drift, 27/54 → 54/54. Every other family scored 54/54 per arm. This was a fixed-policy run with the official grader. [Deterministic summary](../evidence/summaries/toolmisuse-deterministic.json)

## ToolMisuseBench historical live evaluation

| Cohort | Native → original completion | Strict matched recovery | Coverage |
|---|---:|---:|---|
| [Pilot](../evidence/summaries/toolmisuse-historical-pilot.json) | 9/12 (75%) → 11/12 (91.7%) | 7/9 → 9/9 | 12 pairs |
| [Batch 1](../evidence/summaries/toolmisuse-historical-batch1.json) | 28/36 (77.8%) → 32/36 (88.9%) | 19/23 → 23/23 | 36 pairs |
| [Batch 2](../evidence/summaries/toolmisuse-historical-batch2.json) | 9/14 (64.3%) → 12/14 (85.7%) | 7/10 → 10/10 | 14 of 36 planned pairs |

The 62 earlier pairs are distinct from the latest-build coverage count. Eligible native outcomes were reused with provenance.

## ToolMisuseBench enhanced live evaluation

Native completed **57/98 (58.2%)**, enhanced **80/98 (81.6%)**, a gain of 23.5 percentage points or 40.4% relative. Strict matched recovery was **52/71 (73.2%) → 71/71 (100%)**, a gain of 26.8 percentage points. The cohort has 98/324 eligible public retrieval pairs, with 226 unevaluated, with 19 native arms reused. Two native failed-to-run outcomes remain in the terminal denominator. The detector flagged 79/79 native and 80/80 enhanced own-arm exposures. No latest live clean controls were recorded.

On 23 compatible original-vs-enhanced cases, the original framework completed **18/23 (78.3%)** and the enhanced build **16/23 (69.6%)**, −8.7 percentage points. Both recovered 16/16 strict matched exposures. [Latest results](../evidence/summaries/toolmisuse-enhanced-live.json) · [Overlap](../evidence/summaries/toolmisuse-original-enhanced-overlap.json)

![Matched recovery across strict exposed subsets](assets/benchmarks/matched-recovery.svg)

## Adaptive verification and source integrity

| Comparison | Result | Overhead or limitation |
|---|---|---|
| B4 → B5, deterministic | 19/20 → 19/20 correct | Mean evidence calls 1.9 → 1.1. |
| B4 → B5, live development | 12/12 → 12/12 correct | 2.00 → 1.4167 mean evidence calls, 29.2% fewer. |
| B4 → B5, live held-out | 11/11 → 11/11 correct | 2.00 → 1.4545 mean evidence calls, 27.3% fewer; p95 about 79 ms higher. |
| Workbook reference off → on | 1/7 (14.3%) → 7/7 (100%) unsafe cases detected, +85.7 percentage points | 0/2 clean false positives each. Both recover the REST-only case. Six unsafe results withheld, without restoring missing rows. |

The disposable PostgreSQL recheck measured 130.710 → 372.282 ms median healthy integrity-check time. The independent enhancement campaign recorded 147.637 → 401.793 ms under its own conditions. The ordinary scoped ablation kept B4 and B5 at 13/14 with and without the reference; B5 mean evidence calls increased from 1.07 to 4.64, and mean tool calls increased from 3.21 to 6.79. [Integrity outcomes](../evidence/summaries/source-integrity.json) · [Separate timing campaigns](../evidence/summaries/source-integrity-overhead.json) · [Reference ablation](../evidence/summaries/local-reference-ablation.json)

![Adaptive evidence calls and independent integrity overhead](assets/benchmarks/verification-tradeoffs.svg)

## Resource consumption and latency

| Baseline → framework | Requests | Input / output tokens | Total tokens | Active / paced p50 seconds | Estimated USD |
|---|---:|---|---:|---|---:|
| RR Monitor → original, 60 pairs | 251 → 60 | 195468 / 55732 → 20410 / 14379 | 251200 → 34789 | 3.408 / 32.713 → .884 / 6.072 | .104074 → .016944 |
| RR Monitor → enhanced, 60 pairs | 251 → 60 | 195468 / 55732 → 20410 / 14241 | 251200 → 34651 | 3.408 / 32.713 → .734 / 6.157 | .104074 → .016846 |
| TMB native → enhanced, 79 fresh pairs | 152 → 79 | 42300 / 14056 → 19064 / 5713 | 56356 → 24777 | 1.048 / 12.377 → .574 / 6.213 | .023939 → .010347 |
| TMB new usage across the 98-pair cohort | 152 → 98 | 42300 / 14056 → 23631 / 7095 | 56356 → 30726 | 1.066 / 12.424 → .566 / 6.200 | .023939 → .012836 |

Across the fresh TMB comparison, requests fell 48.0%, tokens 56.0%, active median 45.2%, paced median 49.8% and estimated cost 56.8%. Timings cover 77 native and 79 enhanced arms. Within the 79 fresh pairs, strict matched recovery was 43/58 → 58/58. The 98-pair row accounts for new usage and includes reused outcomes in the accuracy cohort. Use the fresh row for resource reductions.

Against Monitor, enhanced RR had 76.1% fewer requests, 86.2% fewer tokens, 78.5% lower median active latency, 81.2% lower median paced latency and 83.8% lower estimated cost. It dispatched more tools, **125 → 180**. Enhanced paced median was slightly higher than the original framework's. Costs are estimated usage equivalents. Local and historical cohort consumption, timing and measurement denominators are in the per-cohort summaries. [Evidence index](../evidence/index.md)

![Resource reductions for adapted RR and fresh TMB](assets/benchmarks/resource-efficiency.svg)

## Failure categories and limits

| Cohort | Observed failures and controls |
|---|---|
| RR adapted | Monitor completed clean 12/12, partial success 3/12, timeout 3/12, malformed output 5/12 and database lock 2/12. Both framework versions completed 12/12 in each. Monitor's 35 unsuccessful arms include 15 budget stops, 11 parsed incorrect answers and nine other execution failures. |
| Latest TMB live | Adversarial completion 43/54 → 44/54, with 39/39 matched recovery in both. Authorization completion 14/44 → 36/44, with 13/32 → 32/32 matched recovery. The enhanced arm had 18 unsuccessful cases. The native arm had 41, including the two provider stops. |
| Local fixtures | Persistent outages can leave no eligible recovery. A shared-source discrepancy can lead to withholding. Neither outcome is counted as retrieval recovery. |

RR covers six adapted sources and its exact grader. The latest TMB slice covers two fault families. Exact recovery conditions on realized exposures and sample sizes limit generalization. The independent Excel verifier was not active in either external adapter. The [evidence package](../evidence/index.md) includes the calibration and earlier feasibility cohorts separately, with offline checks for aggregates. Independent regrading needs grader-sufficient artifacts.
