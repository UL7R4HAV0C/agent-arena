# Agent Framework Base — Design Spec

**Date:** 2026-08-27
**Author:** Pranshu (with Claude Code)
**Status:** Approved for implementation planning

## Purpose

A reusable, working AI-agent framework base to seed the next Collections AI hackathon (topic unknown, revealed ~1 month before the event; generic collections domain). Goal: walk into the 36-hour window with multi-agent orchestration, tool-use, RAG, structured-data access, and an eval harness already wired and proven to work together, so hackathon time goes into the domain-specific logic, not scaffolding.

**Non-goals:** no cloud deployment, no frontend (deferred to later, out of scope for this spec), no domain-specific logic (that's filled in once the real problem statement drops). Runs entirely locally via Docker.

## Context

An earlier hackathon entry was EchoIQ — a sequential AWS Lambda pipeline (Gemini + librosa + Claude/Bedrock) for collections-call emotion/dialect intelligence. This year's hackathon (same company) will present a new set of problem statements in the same domain (collections/lending), each following the same shape: Business Context → Objective → Input Spec → domain requirement tables → **Hard (must-pass) acceptance criteria** → Soft/bonus → Out of Scope.

## Architecture

Single local Python package (`base/`), orchestrated via LangGraph, running fully inside Docker Compose (app + Postgres). No AWS, no external deploy target — this is a dev-time accelerator copied into the actual hackathon repo on day one.

### Directory structure

```
base/
├── pyproject.toml            # uv-managed, Python 3.13
├── uv.lock
├── Dockerfile                 # python:3.13-slim, uv-installed deps
├── docker-compose.yml
├── .dockerignore
├── .env.example
├── alembic.ini
├── README.md                  # setup + "day-of-hackathon" adaptation checklist
├── src/agentbase/
│   ├── config.py               # pydantic Settings, loads .env (GEMINI_API_KEY, DATABASE_URL, etc.)
│   ├── llm/
│   │   ├── factory.py          # get_llm(model=None, temperature=None) -> BaseChatModel
│   │   └── providers.py        # Gemini wired via langchain-google-genai; docstring shows 3-line pattern to add another provider later
│   ├── tools/
│   │   ├── registry.py         # @register_tool decorator (wraps LangChain @tool) + call-trace logging
│   │   └── examples.py         # 2-3 illustrative, non-domain-specific tools
│   ├── schemas/
│   │   └── common.py           # reusable Pydantic patterns: ConfidenceField, DisclaimerMixin, etc.
│   ├── rag/
│   │   ├── ingest.py           # ingest_path(path, collection_name) -> chunk -> embed -> Chroma
│   │   └── retriever.py        # retrieve(query, collection_name, k=5) -> ranked chunks
│   ├── db/
│   │   ├── models.py           # SQLAlchemy 2.0 declarative models — illustrative example tables
│   │   ├── session.py          # engine + session factory, reads DATABASE_URL
│   │   ├── tools.py            # sql_query tool — read-only by construction, registered like the RAG retriever
│   │   └── alembic/            # migration env + versions/
│   ├── graphs/
│   │   ├── state.py            # shared base state (Pydantic/TypedDict) used by both templates
│   │   ├── supervisor.py       # supervisor + N worker agents template
│   │   └── pipeline.py         # fixed sequential-stage template
│   ├── eval/
│   │   ├── runner.py           # loads criteria YAML, runs checks, prints pass/fail table
│   │   ├── checks.py           # check types: threshold, required-fields, set-coverage
│   │   └── judge.py            # LLM-as-judge: rubric in, structured Verdict out
│   └── demo/
│       ├── toy_graph.py        # minimal supervisor-workers demo wired through every module
│       ├── toy_data/           # a few fake "documents" to RAG over
│       └── toy_criteria.yaml   # example eval criteria for the toy demo
└── tests/
    └── test_toy_demo.py        # proves the whole stack runs end-to-end
```

### LLM layer

`get_llm(model=None, temperature=None) -> BaseChatModel` — Gemini-only for now (`langchain-google-genai` ^4.2, default model `gemini-3.1-flash`, overridable via `AGENT_LLM_MODEL` env var). `providers.py` carries a short docstring showing the exact pattern (add a provider module + one branch in `factory.py`) to add Claude/OpenAI later without restructuring anything — deliberately not built now since only Gemini is needed.

### Tools

`@register_tool` wraps LangChain's `@tool` and appends every invocation (name, args, result) to a shared in-memory trace list — useful for debugging agent behavior and for showing judges what the agent actually did. `examples.py` ships 2-3 non-domain tools (e.g. a calculator, a stub "lookup" tool) purely to demonstrate the registration pattern.

### RAG

Chroma (`chromadb` ^1.5), embedded mode, persisted to a Docker-volume-backed local directory (`chroma_data/`) so embeddings survive container restarts. `ingest_path` handles txt/md/csv/json/pdf via a pluggable loader map; `retrieve` returns ranked chunks with metadata. Embedding model also Gemini-backed by default, swappable via config.

### Relational DB

Postgres 17 in Docker Compose, SQLAlchemy 2.0.52 (declarative models + typed session), Alembic 1.19.1 for migrations. `models.py` ships a couple of illustrative example tables (not domain-specific) purely to prove the ORM + migration + query loop. `db/tools.py` exposes a `sql_query` tool that is **read-only by construction** — it validates that the incoming statement parses as a `SELECT` (or runs against a Postgres role granted `SELECT` only) before executing, so an agent can never accidentally mutate data through this path.

### Structured output

`schemas/common.py` holds reusable Pydantic building blocks (a `ConfidenceField` type alias with a paired `confidence_note` requirement, a `DisclaimerMixin`, etc.) since nearly every one of the prior 25 problem statements demanded strict output schemas with per-field confidence scores and disclaimers. All graph nodes, tool outputs, and eval-harness inputs are expected to be Pydantic models enforced via `.with_structured_output()`, not raw text parsing.

### Orchestration graphs

Two ready-to-run LangGraph (`^1.2`) templates sharing one base state shape (`graphs/state.py`):

- **`supervisor.py`** — a router node classifies/delegates to N worker nodes (each a bound LLM, optionally with tools and/or RAG/DB access), then a synthesis step combines worker outputs into the final structured result. Worker list is populated per-problem.
- **`pipeline.py`** — a fixed linear `StateGraph` (stage1 → stage2 → ... → stageN), each stage a plain `(state) -> state` function. Mirrors EchoIQ's proven sequential-pipeline shape for problems that are clearly staged rather than delegated.

Pick or mix templates depending on the actual problem's shape once it's known.

### Eval harness

Two complementary pieces, mirroring the Hard/Soft criteria format every prior problem statement used:

- **`runner.py` + `checks.py`** — loads a criteria YAML (e.g. `- name: dialect_accuracy\n  type: threshold\n  path: results.dialect_acc\n  min: 0.70`), runs it against a results dict, prints a pass/fail table. Check types: `threshold` (numeric ≥/≤), `required_fields` (schema/key presence), `set_coverage` (e.g. "≥6 of 9 dialect groups covered").
- **`judge.py`** — `judge(output, rubric: str) -> Verdict` (Pydantic: `score`, `reasoning`, `passed`) for criteria that need subjective LLM grading (e.g. "is this guidance ≤20 words and actionable").

### Toy demo

A real, minimal supervisor-workers graph proving every module wires together: a "research" worker RAGs over `toy_data/`, a "lookup" worker queries the seeded example Postgres table via the `sql_query` tool, an "analysis" worker calls a plain tool, the supervisor synthesizes a structured result, and `test_toy_demo.py` runs the graph and checks its output against `toy_criteria.yaml` via the eval runner. One `pytest` run proves LLM + tools + RAG + DB + orchestration + eval all click together before any real problem statement is touched.

### Docker

- `Dockerfile`: `python:3.13-slim`, `uv` installed, deps synced from `pyproject.toml`/`uv.lock`, source copied.
- `docker-compose.yml`:
  - `postgres`: `postgres:17`, named volume for data, `pg_isready` healthcheck, port 5432 exposed for local `psql` inspection.
  - `app`: builds from `Dockerfile`, `depends_on: postgres (service_healthy)`, bind-mounts the repo (`.:/app`) for hot changes without rebuilds, named volume for `chroma_data/`, `env_file: .env`. Default command is a no-op long-running shell (`tail -f /dev/null`) — you `docker compose exec app <cmd>` to run things, since hackathon dev loop is "run this script / run pytest," not a persistent server.
- `DATABASE_URL` in `.env` points at `postgres:5432` (the Compose service name), not `localhost`.
- Local setup: `docker compose up -d` → `docker compose exec app alembic upgrade head` → `docker compose exec app pytest` → `docker compose exec app python -m agentbase.demo.toy_graph`.

### Dependency versions (pinned via `uv.lock`, targets as of Aug 2026)

| Package | Target |
|---|---|
| Python | 3.13 |
| langgraph | ^1.2 |
| langchain-google-genai | ^4.2 (model: `gemini-3.1-flash`, override via env) |
| chromadb | ^1.5 (pin exact — migrations are one-way) |
| SQLAlchemy | 2.0.52 |
| alembic | 1.19.1 |
| postgres (Docker tag) | `postgres:17` (numeric tag, never `:latest`) |
| pydantic | 2.13.x |
| pytest | 9.1.1 |
| python-dotenv, pyyaml | latest via uv resolution |

## Testing

`tests/test_toy_demo.py` runs the full toy supervisor graph against seeded Postgres + Chroma data and asserts the eval runner reports all toy criteria passing. This is the base's own proof of correctness — no unit tests for individual modules beyond what's needed to keep the toy demo green (YAGNI; hackathon time is scarce, and the toy demo already exercises every module's real interface).

## README contents (day-of-hackathon checklist)

1. `docker compose up -d`, run migrations, run `pytest` to confirm the base works.
2. Read the real problem statement's Hard/Soft criteria table; translate it into `criteria.yaml`.
3. Replace `toy_data/` and the example Postgres tables with real ingestion.
4. Replace toy workers/tools with real ones; pick `supervisor.py` or `pipeline.py` (or mix) based on the problem's shape.
5. Wire structured output schemas per the problem's required output fields (confidence scores, disclaimers, etc. via `schemas/common.py` patterns).
6. Iterate against the eval runner until hard criteria pass.
7. (Later, out of scope here) build the frontend/demo layer.

## Open questions / explicitly deferred

- Frontend/demo UI — deferred entirely, addressed once the real problem statement is known.
- Multi-provider LLM support (Claude/OpenAI) — pattern documented but not built; add only if a future problem needs it.
- Cloud deployment — out of scope; this base never leaves localhost/Docker.
