# Architecture

The retail application verifies an authorized, scoped read before treating the data as suitable for a final answer. The live model proposes the starting tool and supplies a typed answer draft. Python evaluates the proposal, executes tools, collects evidence, selects recovery actions and validates the final value.

![Read-only workflow, model boundary, shared database and independent workbook](assets/architecture/system-architecture.svg)

## Execution lifecycle

1. **Review scope.** The CLI accepts a Pydantic Intent with an operation and date scope. The question mode drafts an intent for review and returns before reading retail data. Execute the reviewed JSON in a separate invocation. [CLI](../src/agent_reliability/__main__.py) · [Contracts](../src/agent_reliability/contracts.py)
2. **Choose.** The first LangGraph node calls LiveAgent.choose with GPT-OSS-120B. The runtime checks registration and reconciles scope against the original intent under the verifying policy. Evaluation can enforce a controlled starting adapter. [Graph and live agent](../src/agent_reliability/runtime.py)
3. **Retrieve.** The second node calls Recovery.retrieve through the gateway. Verification, diagnosis, strategy selection, execution and revalidation happen inside this node. Their trace transition names expose substeps of the recovery loop. [Recovery](../src/agent_reliability/recovery.py)
4. **Finalize.** The third node computes the expected typed answer from the collection. Under a verifying policy it compares the draft with that value, records contradictions and returns the verified value. An unresolved diagnosis can terminate before asking for an answer draft. [Finalization](../src/agent_reliability/runtime.py)

The graph is START → choose → retrieve → finalize → END. REST reaches FastAPI and direct SQL reaches the same PostgreSQL snapshot. An optional reference built directly from the workbook adds independent source evidence for eligible scopes. [Data architecture](data.md)

## Implemented features

| Feature | Input → mechanism → output | Boundary and interactions |
|---|---|---|
| F1 · Tool interception | Call and purpose → Gateway.blocked and Gateway.call checks registration, action and limits → typed Observation and event | REST adapter normalizes failures; the SQL reader has restricted grants. Unsupported tools stay outside the runtime. [Gateway](../src/agent_reliability/execution.py) · [Grants](../infra/init.sql) |
| F2 · Detection and diagnosis | Collection and scope → Recovery.verify with count/fingerprint evidence → Diagnosis with cause and certainty | Read errors, missing rows and conflicting evidence produce different outcomes. Path agreement has a shared-database limit. [Verification](../src/agent_reliability/recovery.py) |
| F3 · Dynamic recovery | Diagnosis and available tools → Recovery.plan and apply → retried, continued, targeted or fallback collection | Candidate eligibility depends on capabilities, repeated actions and limits. Revalidation feeds the next pass. The planner can stop without a verified result. [Recovery flow](assets/architecture/dynamic-recovery-flow.svg) |
| F4 · Response validation | Typed draft and expected value → runtime finalize and retail.answer → verdict and scoped value when available | B4/B5 enforce evidence-backed comparison. B1/B2 follow the baseline completion path. External graders have separate contracts. [Runtime](../src/agent_reliability/runtime.py) · [Retail computation](../src/agent_reliability/retail.py) |
| F5 · Execution control | Run and TrialModel state → purpose-specific controls and admission → bounded tool/model use or stop | Local and external budgets differ. Recovery can use extra local reads to avoid additional model turns. [Local controls](../src/agent_reliability/execution.py) · [External controls](../src/agent_reliability/eval/external/common.py) |
| F6 · Evaluation and observability | Run events and trial records → JSONL traces, verdicts, usage and resumable journals → inspection and aggregate verification | External quota state and full traces are private operational evidence. Local viewer supports saved retail traces. [Journal](../src/agent_reliability/eval/external/journal.py) · [Demo guide](demo.md) |

See [engineering design decisions](design-notes.md) for alternatives and trade-offs, and [evaluation methodology](evaluation.md) for benchmark boundaries.
