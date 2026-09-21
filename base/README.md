# agentbase

Reusable local AI agent framework base — LangGraph + Gemini + Chroma + Postgres, fully Dockerized. Not tied to any specific hackathon problem.

## CI

`.gitlab-ci.yml` (repo root, not `base/`) runs on any push touching `base/**/*`: a `lint` stage (`ruff check .`) and a `test` stage (`alembic upgrade head` + full `pytest -v` against a real `postgres:17` CI service, same as local Docker Compose). No `GEMINI_API_KEY` needed — all LLM-touching unit tests construct with a fake key via `monkeypatch`.

## Local setup

All commands below run from inside `base/` (including step 1).

1. `cd base`, then `cp .env.example .env` and fill in `GEMINI_API_KEY` (this step is required to run the integration test below, but the base builds, migrates, and unit-tests cleanly even with it left empty).
2. `docker compose up -d --build`
3. `docker compose exec app alembic upgrade head`
4. `docker compose exec app pytest -v` — unit tests should all pass with no API key needed (the `integration`-marked test is deselected by default).
5. `docker compose exec app pytest -m integration -v` — requires a real `GEMINI_API_KEY` in `.env`; runs the toy multi-agent demo end-to-end against the live Gemini API.
6. `docker compose exec app python -m agentbase.demo.toy_graph` — runs the same toy demo directly and prints an eval report (see `demo/toy_criteria.yaml`); also requires a real `GEMINI_API_KEY`, otherwise it fails cleanly at the Gemini call with an "API key required" error.
7. MLflow UI (traces, once `agentbase.llm.tracing.enable_tracing()` has been called): [http://localhost:5000](http://localhost:5000).
8. `docker compose exec app python scripts/demo_check.py` — demo-day readiness check: confirms Postgres/Chroma/MLflow are all reachable, prints PASS/FAIL per service, exits non-zero on any failure. Add `--reset` to wipe and re-seed the toy demo data first (requires a real `GEMINI_API_KEY`) for a known-clean state right before judges arrive. Update it when the toy demo is replaced with the real problem.

Steps 1–4 have been verified from a cold start (`docker compose down -v` + `up -d --build`, fresh volumes): all three containers (`postgres`, `mlflow`, `app`) come up healthy, migrations apply cleanly, and the full unit suite passes (36 tests) with 1 test correctly deselected. Step 5/6 have not been run end-to-end in this environment — no `GEMINI_API_KEY` was available — though `pytest -m integration --collect-only -v` confirms the test collects without error, and step 6 was confirmed to fail at the expected point (Gemini API key check), not with an import error.

**If step 2 fails with `error getting credentials - err: exec: "docker-credential-desktop.exe": executable file not found in $PATH`** (common on WSL + Docker Desktop when pulling from a registry other than Docker Hub, e.g. `ghcr.io` for the `mlflow` service): this is a WSL/Docker Desktop credential-helper integration issue in `~/.docker/config.json` (`credsStore: "desktop.exe"`), not specific to this project. Either fix the WSL↔Docker Desktop credential helper integration, or scope around it for just this build: `DOCKER_CONFIG=$(mktemp -d) sh -c 'echo "{}" > $DOCKER_CONFIG/config.json && docker compose up -d --build'`.

## Module map

- `llm/` — Gemini-backed `get_llm()`. Always use this instead of calling a provider client directly, so provider swaps stay in one place (see `llm/providers.py`). Retries (exponential backoff on transient errors) are already built into `ChatGoogleGenerativeAI` itself via the underlying Google GenAI SDK — `agent_llm_max_retries` (`Settings`, default 6, matching the library default) just makes that count visible/tunable rather than relying on a hidden default. `llm/tracing.py`'s `enable_tracing()` points MLflow at the `mlflow` service and turns on LangChain autologging — call it once at process start to get every LLM/tool call traced, visible at `http://localhost:5000`.
- `tools/` — `register_tool` decorator (wraps a function as a LangChain tool, logs every call — and any error — to `call_trace`) plus a couple of example tools in `tools/examples.py`.
- `rag/` — Chroma-backed ingest/retrieve. Handles `.txt`/`.md`/`.csv`/`.json`/`.pdf` (see Known limitations below).
- `db/` — SQLAlchemy models/session (`db/session.py`), a read-only `sql_query` tool (`db/tools.py`) that runs on a separate connection-level-read-only engine, never the main read-write one, and a Postgres-backed LangGraph checkpointer (`db/checkpointer.py`'s `get_checkpointer()`) for stateful/multi-turn graphs — `with get_checkpointer() as cp: graph = builder.compile(checkpointer=cp)`.
- `graphs/` — `pipeline.py` (fixed sequential stages) and `supervisor.py` (router-driven workers + synthesize) templates, both built on the shared `graphs/state.py` `AgentState`.
- `eval/` — criteria-driven checks (`eval/checks.py` + `eval/runner.py`, YAML-defined) and an LLM-as-judge helper (`eval/judge.py`) for subjective criteria.
- `demo/` — the toy end-to-end proof (`demo/toy_graph.py` + `demo/toy_criteria.yaml` + `demo/toy_data/`). Replace this whole directory's content with the real problem on hackathon day; run it directly with `python -m agentbase.demo.toy_graph`.

## Open-source stack

The full LangChain OSS stack is installed and ready to use directly — no wiring needed beyond `import`:

- **LangChain** (`langchain`, pinned `>=1.4.2`) — core agent loops (`langchain.agents.create_agent`), model abstractions, integrations. Installed with the `mcp` extra, so `langchain.mcp.MCPAdapter` (built on FastMCP) is available for connecting agents to MCP servers — see [LangChain MCP docs](https://docs.langchain.com/mcp).
- **LangGraph** (`langgraph`, pinned `>=1.2,<2.0`) — the graph orchestration runtime this base's `graphs/` module is already built on.
- **Deep Agents** (`deepagents`, pinned `>=0.7.15`) — higher-level harness on top of LangChain/LangGraph for autonomous, long-horizon tasks (planning, filesystem tools). Use `deepagents.create_deep_agent` when a worker needs to plan across many steps rather than run a single fixed graph.
- **MLflow Tracing** (`mlflow-tracing`, pinned `>=3.16.1` in the `app` service; a separate `mlflow` Docker Compose service runs the full `mlflow` server, `ghcr.io/mlflow/mlflow:v3.16.1` + `psycopg2-binary`, see `Dockerfile.mlflow`) — self-hosted, fully open-source alternative to LangSmith (which is proprietary SaaS, not OSS). One-line `mlflow.langchain.autolog()` traces every LangChain/LangGraph call: prompts, responses, tool calls, latency, token usage. The `app` service only needs `mlflow-tracing` (the lightweight tracing-only SDK — plain `mlflow`/`mlflow-skinny` pull in pandas via the LangChain model-logging flavor, which isn't needed here). UI at `http://localhost:5000`.

All four are declared in `pyproject.toml` / locked in `uv.lock`, so `docker compose up -d --build` picks them up automatically.

## Known limitations

- **RAG ingestion** handles `.txt`, `.md`, `.csv`, `.json`, and `.pdf` (via `rag/ingest.py`'s `LOADERS` map; PDF text extraction uses `pypdf`, page-by-page, no OCR). Unsupported files under an ingested directory are counted and reported (`Skipped N unsupported file(s): [...]`), not silently dropped.
- **`db/checkpointer.py`'s `get_checkpointer()`** creates its own Postgres tables (`checkpoints`, `checkpoint_writes`, `checkpoint_migrations`) via `PostgresSaver.setup()` on every call — idempotent (migration-versioned), separate from the Alembic-managed app schema in `db/models.py`. No Alembic migration needed for these tables.
- **`toy_graph.py`'s `_seed()`** is idempotent by checking `get_vectorstore(...)._collection.count() == 0` before re-ingesting the toy notes, so re-running the demo doesn't duplicate chunks in Chroma. This relies on a private `_collection` attribute of the installed `langchain-chroma` version — if a future upgrade removes it, fall back to calling `get_vectorstore(...).delete_collection()` before every `ingest_path()` call for a guaranteed-clean re-seed instead.
- **The supervisor router** (`toy_graph.py`'s `router`) is state-driven — it derives the next step from `len(state["worker_outputs"])` — rather than closure-counter-driven, so the compiled graph is safe to invoke more than once.
- **`config.py`'s `Settings`** uses `env_file=".env"`, which resolves relative to the process's current working directory, not this package's location. Works today since every documented command runs from `/app` inside the container.
- **`db-init/01-create-mlflow-db.sh`** (creates the separate `mlflow` Postgres database) only runs via Postgres's `docker-entrypoint-initdb.d` convention on a *fresh* `pgdata` volume. If you already had a `pgdata` volume before this file was added, it won't fire — run `docker compose exec postgres psql -U agentbase -d agentbase_dev -c "CREATE DATABASE mlflow;"` once manually, or `docker compose down -v` for a clean re-init (destroys existing local dev data).
- **MLflow server's `--allowed-hosts`** is pinned to `mlflow:5000,mlflow,localhost:5000,127.0.0.1:5000` (`docker-compose.yml`'s `mlflow` service command) — MLflow 3.x rejects requests whose `Host` header isn't in this list (DNS-rebinding protection), and setting `--allowed-hosts` *replaces* the default rather than extending it. If you rename the service or add another caller, add its host:port here too.

## Day-of-hackathon checklist

1. Confirm the base still works: steps 1–5 above.
2. Read the real problem statement's Hard/Soft criteria table; translate it into a YAML file under `src/agentbase/eval/` (see `demo/toy_criteria.yaml` for the format).
3. Replace `demo/toy_data/` and the example Postgres tables in `db/models.py` with real ingestion for the real domain.
4. Replace the toy workers/tools with real ones; pick `graphs/pipeline.py` or `graphs/supervisor.py` (or mix) based on the problem's shape.
5. Wire structured output schemas per the problem's required output fields, using the patterns in `schemas/common.py`.
6. Iterate against `eval/runner.py` until all hard criteria pass.
7. Frontend/demo UI is not part of this base — build it separately once the pipeline works.
