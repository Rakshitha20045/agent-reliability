# Benchmark reproduction

Use the [results](results.md) for the recorded comparisons and the [evidence package](../evidence/index.md) for configurations, provenance and sanitized outcomes. From the project root, run `python evidence/verify.py` for an offline aggregate check. Independent regrading of live trials requires grader-sufficient private traces and pinned fixtures.

## Pinned benchmark inputs

Obtain each upstream checkout separately, under the ignored `.research/` directory or pass its path explicitly. Keep the upstream files under their original terms.

| Benchmark | Required input |
|---|---|
| RetryRealistic | [Checkout](https://github.com/Kingsford-Group/RetryRealistic/tree/9011bd626e76ec22c361d00d7d339b1e4eec82ca) at `9011bd626e76ec22c361d00d7d339b1e4eec82ca`, including its bundled fixtures and task definitions. Default checkout path is `.research/RetryRealistic`. |
| ToolMisuseBench | [Checkout](https://github.com/akgitrepos/toolmisusebench/tree/b6ee3412f98d2058ee487e182a72b26c58046d51) at `b6ee3412f98d2058ee487e182a72b26c58046d51`, and [v0.2 large public dataset](https://huggingface.co/datasets/sigdelakshey/ToolMisuseBench). Put the released v0.2 large public JSONL bytes at `.research/toolmisuse-v0.2/test_public/tasks.jsonl`. The default checkout path is `.research/ToolMisuseBench`. Compare the dataset digest in the emitted journal with the relevant [saved public manifest](../evidence/manifests/toolmisuse-deterministic.json) before comparing results. |

The external adapters check pinned Git revisions. Use a new scratch output path for each invocation. These are offline evaluation entry points. They do not reproduce hosted model samples or call a provider.

```sh
uv run --locked --with pyyaml python -m agent_reliability.eval.external.retryrealistic --split dev --audit-only --output .research/rr-audit.jsonl
uv run --locked python -m agent_reliability.eval.external.toolmisuse --split test_public --live-per-family 0 --output .research/tmb-fixed.jsonl
```

RetryRealistic audit mode checks scoped collection projections without the live Monitor path. ToolMisuseBench uses fixed policies and the official simulator and retrieval grader. The project retains live scores separately from these offline checks. The full historical live launchers and original journals are privately preserved. The release does not reconstruct a live cohort from aggregate outcome rows.

## Third-party sources

- RetryRealistic's pinned toolkit uses the MIT license. [Pinned license](https://github.com/Kingsford-Group/RetryRealistic/blob/9011bd626e76ec22c361d00d7d339b1e4eec82ca/LICENSE)
- ToolMisuseBench's pinned toolkit uses the MIT license, and the dataset card lists MIT separately. [Pinned toolkit license](https://github.com/akgitrepos/toolmisusebench/blob/b6ee3412f98d2058ee487e182a72b26c58046d51/LICENSE) · [Dataset card](https://huggingface.co/datasets/sigdelakshey/ToolMisuseBench)

The release ships project-generated counts, outcomes, and sanitized playback excerpts. Obtain the original toolkit code, fixtures, and datasets separately for reproduction.
