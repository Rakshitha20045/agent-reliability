# Demonstrations

Launch from the repository root with `uv run --locked streamlit run demo.py`, then open the local URL. The showcase uses saved evidence and controlled tests. It requires no model credentials or database.

## Follow an execution

Choose **Interactive Execution Lab → Explore a saved run → Missing records**. Use **Play**, **Pause**, or **Next** to follow the connected components. **Simple View** explains the recorded step. Switch on **Technical Details** to see the available arguments, observations, and planner events. Try **Replanning after an unsuccessful attempt** to see a failed strategy lead to a new diagnosis and fallback. **Open a trace file** accepts saved JSONL. For a journal with executed runs, it groups scores and recorded token totals by policy. Select a run to see its answer, expected result, and call and timing fields when available.

## Run a fresh comparison

Choose **Run a new controlled test**. The same synthetic dataset and injected fault are used for the standard and adaptive policies. The comparison grades both outputs against all 20 records with unchanged values.

| Scenario | What to look for |
|---|---|
| Missing rows | The first response returns 14 of 20. Adaptive verification recovers all 20. |
| Clean read | Both policies return the correct collection. |
| Wrong value | Both return 20 rows. Only the adaptive output matches the expected contents. |
| Transient timeout | Adaptive verification recovers after a timeout. |
| Invalid response | Adaptive verification recovers after a schema error. |
| Persistent outage | Both policies stop without an answer. |

## Explore benchmark evidence

Choose **Benchmark Explorer** to compare archived live, latest live, and available offline cohorts. The latest panels include curated saved case playback. The RetryRealistic cases pair archived Monitor actions with enhanced framework events and show the scoped SQL path to the SQLite fixture. ToolMisuseBench exposes tool calls and framework decisions as separate streams where their relative order is unavailable. The excerpts retain allowlisted operation names, status codes, counts, and recorded decisions. Raw arguments, documents, answers, prompts, and provider metadata were excluded. Grades and provenance are reconciled with the public outcome files by scenario, condition, seed, and policy. For new offline evaluations with upstream fixtures, follow the [benchmark reproduction guide](benchmark-reproduction.md).

## Read the engineering measurements

The showcase includes a sanitized extract of the archived hardware and offline profiling reports. The connection and concurrency measurements were made on a local Ryzen 7 5700U host with synthetic repetition of scoped retail workloads. The separately monitored live sample reports worker counters over the sampled window. Measurements from these two environments are kept separate.

## Inspect recorded demonstrations

Use the animations to inspect the recorded decisions and the [offline viewer](getting-started.md#offline-viewer-and-evidence) for an event-by-event inspection. Playback makes no inference calls.

| Demo | Evidence type | Media |
|---|---|---|
| D1 · Silent failure recovery | Controlled fixture-agent saved-trace playback | [Animation](assets/demo/silent-failure-recovery.gif) |
| D2 · Dynamic recovery | Separate controlled fixture-agent rerun, rendered from saved events | [Animation](assets/demo/dynamic-recovery.gif) |
| D3 · Independent discrepancy detection | Labeled reconstruction from documented controlled tests | [Animation](assets/demo/independent-source-verification.gif) |
| D4 · Safe termination | Controlled fixture-agent saved-trace playback | [Animation](assets/demo/safe-termination.gif) |
| D5 · Historical live inference | Offline playback from a saved GPT-OSS-120B execution | [Animation](assets/demo/live-llm-execution.gif) |

## D1 · Silent failure detection and recovery

The request lists retail records for France in January 2011. REST reported success with 473 rows and no next cursor. The SQL fingerprint independently checked the retrieval path against the same database and found 675 matching rows. The planner diagnosed missing rows and selected the SQL fallback. After revalidation, the framework verified the 675-row answer and recorded a recovered verdict. Excel verification was inactive.

Select **Missing records** in the Execution Lab. Inspect the initial tool result, fingerprint, plan, reconciliation and final outcome. Dashboard counters derive the gap as 675 − 473.

## D2 · Replanning after a recovery attempt

A separate controlled fixture replay of `retail_02 / omit_30 / seed 0 / B5` recorded missing rows and two eligible candidates. REST continuation and SQL fallback each estimated one call, with planner benefits 10 and 9 respectively. Python selected continue, revalidated, detected missing rows again and selected the remaining SQL fallback. The collection and final 675-row answer were verified. These scores are ranking inputs.

Review the animation or upload the [sanitized fixture replay](../examples/traces/dynamic-recovery.jsonl). Its strategy order differs from D1.

## D3 · Detecting a shared snapshot discrepancy

In `shared_incomplete`, both retail paths observed incomplete database contents. Without the reference, path agreement missed the discrepancy. With workbook evidence, the framework returned an unverified shared snapshot mismatch and withheld the answer. This was detection and safe withholding. The fixture did not restore data. The published matrix does not contain scenario-level counts or fingerprint payloads.

Review the animation alongside the [recorded fixture outcomes](../evidence/outcomes/source-integrity/source-integrity.json) and [integrity tests](../tests/test_source_integrity.py). This asset reconstructs the recorded outcome. There is no published viewer-ready event trace for this case.

## D4 · Persistent failure and safe termination

The initial REST read timed out. A REST retry and then SQL fallback also timed out. The final plan had no eligible action after three dispatched tools, including two recovery calls. The saved terminal verdict is **failed**, reason **timeout**, with no answer. It is a safe stop without a verified result. There was no recorded budget breach.

Select **Persistent outage** in the Execution Lab. Inspect the diagnosis and plan events. The budgets shown in the animation are the fixture runner's defaults.

## D5 · Saved live timeout recovery

In the held-out live execution `retail_09 / timeout / seed 0 / B5`, GPT-OSS-120B proposed REST, which was selected and timed out. Python selected retry, the REST retry succeeded and scoped SQL evidence confirmed 620 records. The final verification and exact local grader passed. The saved trace records two model events, 445 input tokens and 262 output tokens.

Review the animation and [held-out aggregate evidence](../evidence/summaries/local-live-held-out.json). The animation is based on the held-out retail live journal. Upload the [sanitized saved trace](../examples/traces/live-llm-execution.jsonl) for offline inspection. The trace manifest preserves the source hash and the public evidence summary provides cohort provenance. Playback makes no model requests.

## Regression checks

Run `uv run --locked pytest -q -rs` for the offline suite and a list of skipped checks. These opt-in checks use fixture agents and make no model requests.

| Checks | Setup |
|---|---|
| Six retail integration cases | Set `RUN_RETAIL_INTEGRATION=1` and point `DATABASE_URL` at the reader role on an ingested PostgreSQL snapshot. |
| Ten isolated source-integrity cases | Set `SOURCE_INTEGRITY_TEST_DSN` to an admin connection on a disposable PostgreSQL server initialized with the project roles. The fixture creates and drops a randomly named test database. |
| Full-workbook source-reference check | Set `SOURCE_INTEGRITY_FULL_READER_DSN` to the reader role on an isolated copy of the ingested workbook. |
| Fixture timing sample | Set `MEASURE_SOURCE_INTEGRITY=1`. With PostgreSQL enabled, this also repeats the database integrity measurements. |
