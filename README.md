# AI Agent Reliability & Recovery Framework

[![Live Demo on Streamlit](https://img.shields.io/badge/Live%20Demo-Streamlit-694A47?style=flat-square&logo=streamlit&logoColor=white)](https://agent-reliability-framework.streamlit.app/)

**Evidence-based recovery for read-only AI agents.** The framework intercepts tool calls, checks for successful-looking failures, and chooses a bounded recovery strategy based on what it finds. It rechecks recovered data and can withhold a verified answer when the available evidence is insufficient.

`agent-reliability` uses Python, LangGraph and Pydantic for orchestration and contracts, FastAPI and PostgreSQL for retail retrieval, Groq GPT-OSS-120B for live model decisions, and Streamlit for saved-trace playback. Its application scope is registered, read-only retail REST and SQL operations.

## Performance highlights

| Live evaluation | Baseline → framework | Scope |
|---|---:|---|
| RetryRealistic task completion | **41.7% → 100%** (25/60 → 60/60) | Complete adapted read-only SQL panel. Archived Monitor vs 60 fresh enhanced arms. |
| ToolMisuseBench task completion | **58.2% → 81.6%** (57/98 → 80/98) | Native baseline vs enhanced framework on 98 of 324 eligible public retrieval tasks. |
| RetryRealistic token use | **86.2% fewer reported tokens** (251,200 → 34,651) | Same 60 adapted scenarios, comparing recorded historical Monitor usage with enhanced execution. |

[Complete benchmark results](docs/results.md) · [Verified benchmark evidence](evidence/index.md) · [Open the live demo](https://agent-reliability-framework.streamlit.app/) · [Try the offline demo](#framework-demonstrations)

## The problem: successful calls can return incomplete data

A retail REST endpoint can return HTTP 200 with a valid list while silently dropping matching records. An agent that trusts the response may report an incomplete total. A retry can help with a transient timeout, but repeating a successful-looking read may return the same incomplete data.

The saved partial-read fixture demonstrates the distinction. The workflow detects the partial result, obtains stronger evidence, and validates the recovered collection before answering. [Saved example traces](results/validation/examples.jsonl)

![Saved retail recovery: REST returned 473 rows, SQL verified 675, and the fallback recovered all 675](docs/assets/architecture/silent-failure-recovery.svg)

*Controlled fixture. Scoped SQL evidence verified the result. The Excel reference was inactive.*

## Reliability workflow

Treat the first tool result as evidence to assess. Validate the call and its response, inspect the evidence needed for the query, and choose among eligible recovery actions within the remaining budget. Only then assign a verification status to the answer.

The standard and bounded-retry policies provide local comparators. Dense verification collects more evidence by design, while adaptive verification selects checks based on the task and observations. The external comparators are RetryRealistic's Monitor, which uses code and model-based oversight, and ToolMisuseBench's native agent, evaluated through its own simulator and grader. [Evaluation guide](docs/evaluation.md) · [Benchmark evidence](evidence/index.md)

## System architecture

A typed intent enters the LangGraph workflow. The live model selects a permitted read and helps format the answer. Python enforces the tool boundary and manages evidence, recovery and final validation. The REST adapter and direct SQL path read the same PostgreSQL snapshot. When explicitly enabled for a supported retail scope, a reference built from the original Excel workbook provides evidence independent of that database.

![LangGraph and the Python tool gateway, with shared PostgreSQL retrieval and an independent Excel reference](docs/assets/architecture/system-architecture.svg)

[Recovery decision flow](docs/assets/architecture/dynamic-recovery-flow.svg) · [Workbook verification architecture](docs/assets/architecture/independent-source-verification.svg)

[Runtime implementation](src/agent_reliability/runtime.py) · [Architecture and trade-offs](docs/architecture.md)

## Six core features

| Feature | Responsibility |
|---|---|
| **F1 — Interception and monitoring** | Gate tool calls and record typed observations, errors and execution metadata. |
| **F2 — Detection and diagnosis** | Check response validity and compare scoped evidence to flag missing, substituted or inconsistent data. |
| **F3 — Dynamic recovery** | Select an authorized retry or alternate read based on the diagnosis and remaining limits, then revalidate. |
| **F4 — Response validation** | Check typed final output against confirmed evidence and expose the verification verdict. |
| **F5 — Execution control** | Apply attempt, time and model-usage limits and stop when the applicable budget is exhausted. |
| **F6 — Evaluation and observability** | Record decision traces and grade controlled evaluations with durable checkpoints and usage accounting. |

## Engineering contributions

- **A typed read boundary.** Pydantic contracts and a registered gateway constrain tool selection, validate payloads and centralize accounting. The result is an inspectable boundary between model proposals and database access. [Contracts](src/agent_reliability/contracts.py) · [Gateway](src/agent_reliability/execution.py)
- **Scoped evidence and bounded decisions.** Counts flag volume mismatches. Identity and content fingerprints can uncover equal-count replacements and modified values. Adaptive verification controls evidence work; recovery considers the observed diagnosis, prior actions and remaining budget. Python checks the final answer against the resulting evidence. [Recovery](src/agent_reliability/recovery.py) · [Runtime](src/agent_reliability/runtime.py)
- **An independent source reference.** A manifest derived directly from UCI Online Retail II Excel data checks supported month scopes, optionally filtered by country, against a pinned dataset version. It can flag a shared mismatch even when REST and SQL agree. This verifies the database against the workbook snapshot. [Manifest builder](src/agent_reliability/source_reference.py) · [Dataset semantics](docs/data.md)
- **Resumable evaluations and repeatable delivery.** Structured JSONL traces capture decisions. The external journal separates terminal outcomes from deferred attempts, and persistent quota management lets a live run pause and resume. Automated tests, locked dependencies and a containerized database/API setup support local validation. [Journal](src/agent_reliability/eval/external/journal.py) · [Quota tracking](src/agent_reliability/eval/external/quota.py) · [Tests](tests/) · [Compose](compose.yaml)

The [workbook verification diagram](docs/assets/architecture/independent-source-verification.svg) shows the scope and version checks that precede reconciliation.

## Benchmark results and methodology

Live comparisons used GPT-OSS-120B through Groq. Paired arms used the same scenario and tool access under the ceilings defined for that cohort. The two local live panels applied a common Run configuration to B1, B2, B4 and B5. Adapted RetryRealistic capped each arm at 14,000 tokens, eight model requests, 150 seconds and five tool attempts. ToolMisuseBench live used 9,000 tokens, eight requests and 150 seconds per arm, plus native per-task tool caps. Policies can use different amounts of those budgets. [Evaluation protocol](docs/evaluation.md#external-studies) **Matched recovery** measures pairs that executed and encountered the same recorded fault exposure. Task completion includes unsuccessful terminal arms. RetryRealistic used exact grading of normalized raw answers against scoped SQLite fixtures. ToolMisuseBench used the official simulator and retrieval grader. The fixed-policy ToolMisuseBench run did not use a live model.

| Evaluation | Baseline → framework completion | Matched recovery | Evidence |
|---|---:|---:|---|
| Adapted RetryRealistic live | Monitor 25/60 → 60/60 | 13/33 → 33/33 | [Results](evidence/summaries/rr-enhanced-live.json) |
| ToolMisuseBench live public retrieval | Native 57/98 → 80/98 | 52/71 → 71/71 | [Results](evidence/summaries/toolmisuse-enhanced-live.json) |
| ToolMisuseBench deterministic public retrieval | Native 297/324 → 324/324 | 243/270 → 270/270 | [Results](evidence/summaries/toolmisuse-deterministic.json) |

![Task completion for adapted RetryRealistic, partial live ToolMisuseBench and deterministic ToolMisuseBench](docs/assets/benchmarks/task-completion.svg)

*The live and deterministic cohorts are separate. See the [matched fault recovery chart](docs/assets/benchmarks/matched-recovery.svg) for identical executed fault exposures.*

| Resource comparison | API requests | Reported tokens | Median active latency | Estimated cost |
|---|---:|---:|---:|---:|
| RetryRealistic Monitor → enhanced, 60 pairs | 251 → 60 | 251,200 → 34,651 | 3.408 → 0.734 s | $0.104074 → $0.016846 |
| ToolMisuseBench native → enhanced, **79 fresh pairs** | 152 → 79 | 56,356 → 24,777 | 1.048 → 0.574 s | $0.023939 → $0.010347 |

RetryRealistic recorded **76.1% fewer requests** and **83.8% lower estimated cost**. It dispatched more local tool calls (125 → 180). ToolMisuseBench's 98-pair result includes 19 reused native arms. Its resource comparison uses the 79 fresh pairs, with recorded latency for 77 native and 79 enhanced arms. Costs are usage equivalents rather than billed charges. [RetryRealistic usage](evidence/summaries/rr-enhanced-live.json) · [ToolMisuseBench fresh comparison](evidence/summaries/toolmisuse-enhanced-live.json)

[Resource efficiency chart](docs/assets/benchmarks/resource-efficiency.svg) · [Adaptive verification and source-integrity trade-offs](docs/assets/benchmarks/verification-tradeoffs.svg)

| Local verification comparison | Result | Trade-off |
|---|---|---|
| Dense → adaptive, deterministic | 19/20 → 19/20 correct | 1.9 → 1.1 mean evidence calls. [Fixture results](evidence/summaries/local-deterministic.json) |
| Dense → adaptive, live held-out | 11/11 → 11/11 correct | 2.00 → 1.45 mean evidence calls, about 79 ms higher p95 runtime. [Held-out results](evidence/summaries/local-live-held-out.json) |
| Source verification off → on, controlled fixtures | 1/7 → 7/7 unsafe cases detected; 0/2 false flags each | Six unsafe answers withheld. Both recovered the REST-only case. Median healthy-case time rose from 131 to 372 ms in the disposable PostgreSQL timing study. [Integrity results](evidence/summaries/source-integrity.json) · [Timing](evidence/summaries/source-integrity-overhead.json) |

Detection, recovery and withholding are distinct outcomes. The workbook reference was exercised in the local controlled tests. The external adapters did not use it. [Local live development results](evidence/summaries/local-live-development.json) · [Complete benchmark results](docs/results.md)

## Framework demonstrations

This saved-trace playback shows a controlled fixture-agent run on retail data. REST returned 473 rows with a successful status. A scoped SQL fingerprint found 675, then an authorized SQL fallback recovered the collection and the framework verified the final answer. Playback uses no live inference. The Excel reference was inactive in this run.

![Saved fixture playback: REST returns 473 rows, SQL evidence identifies 675, and the verified fallback recovers the full collection](docs/assets/demo/silent-failure-recovery.gif)

[Recovery replanning](docs/assets/demo/dynamic-recovery.gif) · [Workbook evidence reconstruction](docs/assets/demo/independent-source-verification.gif) · [Safe termination](docs/assets/demo/safe-termination.gif) · [Saved live LLM run](docs/assets/demo/live-llm-execution.gif)

To inspect the original timeline, open the [live demo](https://agent-reliability-framework.streamlit.app/) or start the [offline viewer](#quick-start), upload the [fixture JSONL](results/validation/examples.jsonl), and choose `retail_02 / omit_30 / B5`. The persistent-failure case is in the same file.

## Quick start

Run from the project root with [uv](https://docs.astral.sh/uv/) installed. Local integration was tested. End-to-end setup from a clean checkout remains unverified.

**Interactive benchmark.** Run standard and adaptive retrieval policies side by side. No Groq key or database is required.

```sh
uv sync --locked
uv run --locked streamlit run demo.py
```

Open the [live demo](https://agent-reliability-framework.streamlit.app/) or the local Streamlit URL and choose **Interactive Execution Lab → Explore a saved run**. Play the missing-record recovery to follow the tool response, evidence check, and fallback. To execute the framework yourself, choose **Run a new controlled test → Missing rows → Run comparison**. **Benchmark Explorer** compares the two external studies and includes selected saved case playbacks. [Showcase guide](docs/demo.md)

**Streamlit Community Cloud.** Select the published release branch, set the main file to `demo.py`, and select Python 3.13 in Advanced settings. Leave Secrets empty for this showcase. The root `uv.lock` supplies Streamlit and Altair. The showcase uses the included fixtures and evidence. [Community Cloud deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)

**Model-enabled retail application.** Start Docker and create a local `.env` from [the environment template](.env.example). Configure `GROQ_API_KEY` and leave the database settings at their loopback development values for this setup.

Ingestion downloads the pinned UCI Online Retail II archive to `data/raw/online-retail-ii.zip` when missing and checks its SHA-256 before loading it. To use an existing copy, put the canonical ZIP at that path before running ingestion. [Dataset acquisition and ingestion](docs/data.md#ingestion-storage-and-access)

Start only the Compose database, which binds to loopback port 5434. Run the API through Uvicorn on loopback port 8000. If the optional Compose API is already running, stop it with `docker compose stop api` before starting Uvicorn, or keep using the containerized API.

```sh
uv sync --locked
docker compose up -d --wait db
uv run --locked python -m agent_reliability.ingest
uv run --locked uvicorn agent_reliability.api:create_app --factory --host 127.0.0.1 --port 8000
```

Once the API is running, open a second terminal at the repository root. The CLI invocation below uses live inference and may consume quota. Choose a new output filename if the trace already exists.

```sh
uv run --locked python -m agent_reliability examples/france-january-2011.json --trace france-trace.jsonl
```

After ingestion, generate independent evidence with `uv run --locked python -m agent_reliability.source_reference`. To require it for the reviewed example, append `--source-manifest data/source-reference.json` to the CLI command. [Dataset setup](docs/data.md) · [Architecture guide](docs/architecture.md)

## Documentation and evidence

- [Architecture](docs/architecture.md) · [Engineering design decisions](docs/design-notes.md) · [Dataset and integrity verification](docs/data.md)
- [Evaluation methodology](docs/evaluation.md) · [Complete benchmark results](docs/results.md) · [Verified evidence package](evidence/index.md)
- [Getting started](docs/getting-started.md) · [Demonstration guide](docs/demo.md) · [Research Foundation and Related Work](docs/research.md)

## Limitations

- The application supports bounded read-only operations. Independent source integrity applies to supported retail scopes and a matching Excel snapshot. It can surface shared corruption and withhold a result, but does not repair the database.
- RetryRealistic covers six adapted SQL source tasks. ToolMisuseBench live covers 98/324 eligible retrieval tasks and two fault families, with no latest live clean controls. On 23 compatible cases, the original framework scored 18/23 and the enhanced version scored 16/23. [Overlap evidence](evidence/summaries/toolmisuse-original-enhanced-overlap.json)
- Hosted calls were independently sampled. Saved outcomes support aggregate verification, while independent regrading requires grader-sufficient traces and fixtures. The repository contains a CI workflow; hosted execution remains unverified.

## Research references and acknowledgements

The research began with a practical question: how can a read-only agent detect missing data when a tool reports success? The [research guide](docs/research.md) traces the literature review, benchmark selection and engineering decisions, with source findings kept separate from project measurements.

- Kingsford Group, *RetryRealistic*. [Pinned benchmark repository](https://github.com/Kingsford-Group/RetryRealistic/tree/9011bd626e76ec22c361d00d7d339b1e4eec82ca)
- *ToolMisuseBench*. [Paper](https://aclanthology.org/2026.realm-1.28/) · [Pinned benchmark repository](https://github.com/akgitrepos/toolmisusebench/tree/b6ee3412f98d2058ee487e182a72b26c58046d51) · [Public dataset](https://huggingface.co/datasets/sigdelakshey/ToolMisuseBench)
- Daqing Chen, *Online Retail II*, UCI Machine Learning Repository. DOI `10.24432/C5CG6D`. [Dataset and citation](https://archive.ics.uci.edu/dataset/502/online%2Bretail%2Bii) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
