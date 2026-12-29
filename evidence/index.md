# Benchmark evidence

This package contains sanitized derivatives of saved evaluation records. Each cohort has a separate manifest, outcome file where per-arm evidence is available, and summary. These files support aggregate auditing. Independent grading requires the relevant original transcripts, assets, source fixtures and grader, which are outside this package.

| Study | Cohort IDs | Interpretation |
|---|---|---|
| Local retail | local-deterministic, local-live-development, local-live-held-out, local-reference-ablation | Three distinct study panels plus a controlled reference-enabled ablation of 14 supported cases. |
| RetryRealistic | rr-archived-main, rr-enhanced-live, rr-upstream-labels | Complete adapted read-only SQL schedules and a separate upstream label aggregation. The enhanced comparison references archived comparator arms. |
| RetryRealistic ancillary | rr-early-development, rr-early-heldout, rr-expansion-development, rr-token-calibration, rr-offline-development, rr-offline-main | Earlier feasibility, development, calibration and deterministic checks. Do not roll into live main. |
| ToolMisuseBench | toolmisuse-deterministic, toolmisuse-historical-pilot, toolmisuse-historical-batch1, toolmisuse-historical-batch2, toolmisuse-enhanced-live, toolmisuse-original-enhanced-overlap | Fixed-policy and distinct live public cohorts, plus overlap diagnostics. |
| ToolMisuseBench ancillary | toolmisuse-deterministic-development, toolmisuse-expansion-development | Development-split studies. |
| Source integrity | source-integrity, source-integrity-overhead | Report-derived fixture verdicts and two separate measurement campaigns. |

## Reading the package

- [Manifests](manifests/) record configuration, source references and source SHA-256 hashes. The prefixes project/ and audit/ are portable archival namespaces, not locations a public clone is expected to resolve. The project namespace maps to the repository root. The audit namespace maps to the separately preserved evidence workspace. Hashes identify exact input files without redistributing them.
- [Outcomes](outcomes/) group terminal rows by evaluation family. The unit is a scenario, condition, seed and policy within the named cohort. Some historical formats have no seed. Null means unavailable or inapplicable. The recovered flag is independent of correctness. Local recovery is derived from exact completion after recorded fault exposure. Rows with missing raw grades remain unavailable. Files ending in nonterminal-usage contain charge-bearing deferred evidence, kept outside terminal scoring.
- [Summaries](summaries/) hold denominators, condition breakdowns and comparisons. Rate values are proportions. Absolute rate changes are also expressed in percentage points. For resource metrics, absolute changes use the metric unit and relative changes are signed percentages vs baseline. A zero or unavailable baseline produces no relative change. Reported p95 values are linear interpolations over available timings. Local latency is end-to-end. External paced time includes deliberate within-run pacing, whereas active time excludes it.
- Fresh, reused, and reference-only arms are explicit. Reused native records affect grades and exposure matching, with no new model consumption. For RetryRealistic, archived execution use is available in a separate historical comparison. For ToolMisuseBench, use the 79-pair fresh comparison to substantiate resource reductions. The 23-pair old/new overlap contains references to existing evidence.
- Strict matched recovery requires executed arms, actual fault exposure, and matching derived exposure group IDs. Groups are cohort-local join identifiers based on saved observation signatures, not observation payloads. Clean false positives require explicit controls. Budget-stop rates are calculated only where an explicit label was preserved, and their denominators may differ from terminal coverage.
- Cost is estimated paid-equivalent usage from saved records. It is not a provider invoice. Model trace events are not a wholesale account-request count. Provider quota, headers, payloads, raw answer fields and database records are omitted.
- Verify release file integrity with [SHA256SUMS](SHA256SUMS). Run `python evidence/verify.py` from the project root to check all package files and independently recompute headline claims from the sanitized rows. This command uses only the Python standard library and local files.

The release validation checked 32 unique source artifact and hash references against saved files. The public exports omit raw traces and observations, account and quota data, environment configuration, scored answers, and expected rows.

