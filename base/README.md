# agentbase

Reusable local AI agent framework base — LangGraph + Gemini + Chroma + Postgres, fully Dockerized. Not tied to any specific hackathon problem.

## Local setup

All commands below run from inside `base/` (including step 1).

1. `cd base`, then `cp .env.example .env` and fill in `GEMINI_API_KEY` (this step is required to run the integration test below, but the base builds, migrates, and unit-tests cleanly even with it left empty).
2. `docker compose up -d --build`
3. `docker compose exec app alembic upgrade head`
4. `docker compose exec app pytest -v` — unit tests should all pass with no API key needed (the `integration`-marked test is deselected by default).
5. `docker compose exec app pytest -m integration -v` — requires a real `GEMINI_API_KEY` in `.env`; runs the toy multi-agent demo end-to-end against the live Gemini API.
6. `docker compose exec app python -m agentbase.demo.toy_graph` — runs the same toy demo directly and prints an eval report (see `demo/toy_criteria.yaml`); also requires a real `GEMINI_API_KEY`, otherwise it fails cleanly at the Gemini call with an "API key required" error.

Steps 1–4 have been verified from a cold start (`docker compose down -v` + `up -d --build`, fresh volumes): both containers come up healthy, migrations apply cleanly, and the full unit suite passes with 1 test correctly deselected. Step 5/6 have not been run end-to-end in this environment — no `GEMINI_API_KEY` was available — though `pytest -m integration --collect-only -v` confirms the test collects without error, and step 6 was confirmed to fail at the expected point (Gemini API key check), not with an import error.

## Module map

- `llm/` — Gemini-backed `get_llm()`. Always use this instead of calling a provider client directly, so provider swaps stay in one place (see `llm/providers.py`).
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

All three are declared in `pyproject.toml` / locked in `uv.lock`, so `docker compose up -d --build` picks them up automatically — no Dockerfile changes needed.

## Known limitations

- **RAG ingestion** handles `.txt`, `.md`, `.csv`, `.json`, and `.pdf` (via `rag/ingest.py`'s `LOADERS` map; PDF text extraction uses `pypdf`, page-by-page, no OCR). Unsupported files under an ingested directory are counted and reported (`Skipped N unsupported file(s): [...]`), not silently dropped.
- **`db/checkpointer.py`'s `get_checkpointer()`** creates its own Postgres tables (`checkpoints`, `checkpoint_writes`, `checkpoint_migrations`) via `PostgresSaver.setup()` on every call — idempotent (migration-versioned), separate from the Alembic-managed app schema in `db/models.py`. No Alembic migration needed for these tables.
- **`toy_graph.py`'s `_seed()`** is idempotent by checking `get_vectorstore(...)._collection.count() == 0` before re-ingesting the toy notes, so re-running the demo doesn't duplicate chunks in Chroma. This relies on a private `_collection` attribute of the installed `langchain-chroma` version — if a future upgrade removes it, fall back to calling `get_vectorstore(...).delete_collection()` before every `ingest_path()` call for a guaranteed-clean re-seed instead.
- **The supervisor router** (`toy_graph.py`'s `router`) is state-driven — it derives the next step from `len(state["worker_outputs"])` — rather than closure-counter-driven, so the compiled graph is safe to invoke more than once.
- **`config.py`'s `Settings`** uses `env_file=".env"`, which resolves relative to the process's current working directory, not this package's location. Works today since every documented command runs from `/app` inside the container.

## Day-of-hackathon checklist

1. Confirm the base still works: steps 1–5 above.
2. Read the real problem statement's Hard/Soft criteria table; translate it into a YAML file under `src/agentbase/eval/` (see `demo/toy_criteria.yaml` for the format).
3. Replace `demo/toy_data/` and the example Postgres tables in `db/models.py` with real ingestion for the real domain.
4. Replace the toy workers/tools with real ones; pick `graphs/pipeline.py` or `graphs/supervisor.py` (or mix) based on the problem's shape.
5. Wire structured output schemas per the problem's required output fields, using the patterns in `schemas/common.py`.
6. Iterate against `eval/runner.py` until all hard criteria pass.
7. Frontend/demo UI is not part of this base — build it separately once the pipeline works.
