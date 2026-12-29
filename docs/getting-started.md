# Getting started

Use Python 3.12 or 3.13 and uv. Docker with Compose is required for the model-enabled retail path and database integration tests. Commands run from the repository root. Local integration was tested. End-to-end setup from a clean checkout remains unverified.

## Offline viewer and evidence

```sh
uv sync --locked
uv run --locked streamlit run demo.py
python evidence/verify.py
```

Open the local URL printed by Streamlit. In **Interactive Execution Lab**, choose **Explore a saved run** and play **Missing records**. Choose **Run a new controlled test** to execute both policies on synthetic data, or **Open a trace file** to inspect your own JSONL. **Benchmark Explorer** provides published results and selected external playbacks. The showcase and evidence verifier work without provider calls or a database. [Demo guide](demo.md)

Run representative offline unit tests and lint with:

```sh
uv run --locked pytest -q tests/test_execution.py tests/test_recovery.py tests/test_external_infrastructure.py
uv run --locked ruff check --extend-exclude evidence/verify.py .
```

The [CI definition](../.github/workflows/ci.yml) shows the wider integration sequence. Some tests require a disposable database, ingest, API or opt-in flags. Hosted CI remains unverified.

## Run the model-enabled retail path

1. Start Docker. Copy [.env.example](../.env.example) to `.env` locally and set `GROQ_API_KEY`. Keep the local loopback DB/API endpoints for this walkthrough. The reader and ingestion DSNs have distinct roles. Keep the local file private.
2. Install dependencies and start PostgreSQL. Compose initializes the database from [init.sql](../infra/init.sql) when creating a fresh volume. Ingest fetches the pinned UCI ZIP if needed, verifies the checksum, loads both sheets and writes the dataset profile.

```sh
uv sync --locked
docker compose up -d --wait db
uv run --locked python -m agent_reliability.ingest
```

3. Start the FastAPI read service. The Compose database binds to loopback port 5434. The optional Compose API and manual Uvicorn both bind to loopback port 8000. If the Compose API is already running, stop it with `docker compose stop api` before starting Uvicorn, or keep using the containerized API and skip the command below. Open the running API’s loopback `/ready` endpoint to confirm startup and database access.

```sh
uv run --locked uvicorn agent_reliability.api:create_app --factory --host 127.0.0.1 --port 8000
```

4. In a second terminal, run the [reviewed JSON intent](../examples/france-january-2011.json). **This command uses live Groq inference and may consume quota.**

```sh
uv run --locked python -m agent_reliability examples/france-january-2011.json --trace france-trace.jsonl
```

Expect structured output with intent, verdict, reason and value when available. The trace contains JSONL events visible in the offline viewer. The CLI may exit with status 1 for an unverified or failed result. The question-drafting route `--question` also uses live inference. It returns an intent for human review before a later execution. [CLI](../src/agent_reliability/__main__.py) · [FastAPI](../src/agent_reliability/api.py)

### Enable workbook verification

After intake has made the ZIP available, generate the manifest locally with the following command. It reads the original workbook and makes no inference requests.

```sh
uv run --locked python -m agent_reliability.source_reference
```

To require this evidence when running the typed intent, pass `--source-manifest data/source-reference.json`. Use B4 or B5 and a supported month scope. Choose a new path for any trace output. Executing the intent with this flag still uses live inference. [Data and scope](data.md#original-workbook-verification)

## Troubleshooting

| Symptom | Check |
|---|---|
| Viewer opens without results | Upload the saved JSONL or set RELIABILITY_DEMO_RESULTS to a readable local file before launch. Use the retail fixture and local evaluation formats. |
| API readiness fails | Check Compose database health, ingestion and the reader DSN. Existing volumes do not reapply bootstrap SQL automatically. Use a fresh isolated development volume when testing changed grants. |
| Ingestion rejects the source | Check the pinned archive and use the canonical bytes. Leave the checksum validation enabled. |
| CLI exits before the run or rejects an output | Check the Groq variable name and the reviewed JSON schema. Trace/export paths must be new and distinct. |
| Manifest rejected or scope unverified | Confirm archive/version equality and use a full month with an optional country filter. Stock-code scopes are outside reference coverage. |

For historic benchmark reproduction and external input requirements, see the [evaluation guide](evaluation.md) and [evidence index](../evidence/index.md).
