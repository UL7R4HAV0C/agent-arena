# Agent Framework Base Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a working, locally-run (Docker Compose) AI agent framework base — LangGraph orchestration, Gemini LLM, Chroma RAG, Postgres/SQLAlchemy/Alembic structured data, and a criteria-driven eval harness — proven end-to-end by a toy multi-agent demo, so the next Collections AI hackathon starts from working scaffolding instead of zero.

**Architecture:** A single local Python package `agentbase` under `base/src/`. Every capability (LLM, tools, RAG, DB, orchestration, eval) is its own small module with a narrow interface; two LangGraph templates (`pipeline.py`, `supervisor.py`) consume them. Everything runs inside Docker Compose (`app` + `postgres`); Chroma runs embedded inside the `app` container against a volume-mounted directory — no Chroma service needed.

**Tech Stack:** Python 3.13, uv, LangGraph ^1.2, LangChain + langchain-google-genai ^4.2 (Gemini only), langchain-chroma + chromadb ^1.5, SQLAlchemy 2.0.52, Alembic 1.19.1, Postgres 17 (Docker), pydantic 2.13.x + pydantic-settings, pytest 9.1.1, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-08-27-agent-framework-base-design.md`

## Global Constraints

- Runs fully locally via Docker Compose — no cloud deployment, no AWS.
- LLM provider: Gemini only (`langchain-google-genai`), via a `get_llm()` factory whose only job is to be trivially extendable to another provider later — do not wire Claude/OpenAI now.
- Python 3.13, dependency versions per the spec's pinned table (langgraph ^1.2, langchain-google-genai ^4.2, chromadb ^1.5 pinned exact, SQLAlchemy 2.0.52, alembic 1.19.1, postgres:17, pydantic 2.13.x, pytest 9.1.1).
- Every structured agent/tool output goes through a Pydantic model — no raw text parsing of LLM output.
- The `sql_query` tool must be read-only by construction (rejects any statement that isn't a `SELECT`).
- No unit test in the default `pytest` run may require a live `GEMINI_API_KEY` or network access — tests exercising real Gemini calls are marked `@pytest.mark.integration` and skipped by default. Tests that need Postgres do NOT need this marker — Postgres is always available inside the `app` container per `docker-compose.yml`.
- Package name: `agentbase`. Project root: `base/` (inside the existing repo at `/path/to/agent-arena`).
- Follow this repo's git conventions from the global CLAUDE.md: commit after each task, `git add <specific paths>`, author is already configured — do not touch git config.

---

### Task 1: Project scaffold + settings

**Files:**
- Create: `base/pyproject.toml`
- Create: `base/.env.example`
- Create: `base/.dockerignore`
- Create: `base/Dockerfile`
- Create: `base/docker-compose.yml`
- Create: `base/README.md`
- Create: `base/src/agentbase/__init__.py`
- Create: `base/src/agentbase/config.py`
- Test: `base/tests/test_config.py`
- Modify: `.gitignore` (repo root) — add `base/.venv/`, `base/chroma_data/`

**Interfaces:**
- Produces: `agentbase.config.settings` — a `Settings` instance (pydantic-settings) with fields `gemini_api_key: str`, `agent_llm_model: str`, `agent_embedding_model: str`, `database_url: str`, `chroma_persist_dir: str`. All later tasks import `settings` from here.

- [ ] **Step 1: Create the project directory and initialize uv**

Run in WSL from the repo root:
```bash
mkdir -p base/src/agentbase base/tests
cd base
uv init --no-workspace --python 3.13 --lib --name agentbase
```
This creates a starter `pyproject.toml` and `src/agentbase/__init__.py` — you'll overwrite `pyproject.toml`'s contents in the next step.

- [ ] **Step 2: Write `base/pyproject.toml`**

```toml
[project]
name = "agentbase"
version = "0.1.0"
description = "Reusable local AI agent framework base for hackathons"
requires-python = ">=3.13"
dependencies = [
    "langgraph>=1.2,<2.0",
    "langchain-core>=0.4",
    "langchain-google-genai>=4.2,<5.0",
    "langchain-text-splitters>=0.4",
    "langchain-chroma>=0.2",
    "chromadb>=1.5,<2.0",
    "sqlalchemy>=2.0.52,<2.1",
    "alembic>=1.19.1,<2.0",
    "psycopg[binary]>=3.2",
    "pydantic>=2.13,<3.0",
    "pydantic-settings>=2.6",
    "pyyaml>=6.0",
    "python-dotenv>=1.0",
]

[dependency-groups]
dev = [
    "pytest>=9.1.1",
]

[tool.pytest.ini_options]
markers = [
    "integration: requires a live GEMINI_API_KEY and network access",
]
testpaths = ["tests"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/agentbase"]
```

- [ ] **Step 3: Write `base/.env.example`**

```bash
GEMINI_API_KEY=
AGENT_LLM_MODEL=gemini-3.1-flash
AGENT_EMBEDDING_MODEL=models/text-embedding-004
DATABASE_URL=postgresql+psycopg://agentbase:agentbase@postgres:5432/agentbase_dev
CHROMA_PERSIST_DIR=/app/chroma_data
```

- [ ] **Step 4: Write `base/src/agentbase/config.py`**

```python
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""
    agent_llm_model: str = "gemini-3.1-flash"
    agent_embedding_model: str = "models/text-embedding-004"
    database_url: str = "postgresql+psycopg://agentbase:agentbase@postgres:5432/agentbase_dev"
    chroma_persist_dir: str = "./chroma_data"


settings = Settings()
```

- [ ] **Step 5: Write the failing test `base/tests/test_config.py`**

```python
import os

from agentbase.config import Settings


def test_settings_reads_env_vars(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setenv("AGENT_LLM_MODEL", "gemini-3.1-pro")

    s = Settings()

    assert s.gemini_api_key == "test-key-123"
    assert s.agent_llm_model == "gemini-3.1-pro"


def test_settings_has_sane_defaults():
    s = Settings(_env_file=None)

    assert s.agent_llm_model == "gemini-3.1-flash"
    assert "agentbase" in s.database_url
```

- [ ] **Step 6: Install deps and run the test**

```bash
cd base
uv sync
uv run pytest tests/test_config.py -v
```
Expected: both tests PASS. If `Settings(_env_file=None)` errors, drop that kwarg and instead `monkeypatch.delenv` the relevant vars before constructing — adjust the test, not `config.py`.

- [ ] **Step 7: Write `base/Dockerfile`**

```dockerfile
FROM python:3.13-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl \
    && rm -rf /var/lib/apt/lists/*

RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.local/bin:${PATH}"

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --no-install-project

COPY . .
RUN uv sync

ENV PATH="/app/.venv/bin:${PATH}"
CMD ["tail", "-f", "/dev/null"]
```

- [ ] **Step 8: Write `base/docker-compose.yml`**

```yaml
services:
  postgres:
    image: postgres:17
    environment:
      POSTGRES_USER: agentbase
      POSTGRES_PASSWORD: agentbase
      POSTGRES_DB: agentbase_dev
    ports:
      - "5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U agentbase"]
      interval: 5s
      timeout: 5s
      retries: 10

  app:
    build: .
    depends_on:
      postgres:
        condition: service_healthy
    volumes:
      - .:/app
      - chroma_data:/app/chroma_data
    env_file:
      - .env
    command: ["tail", "-f", "/dev/null"]

volumes:
  pgdata:
  chroma_data:
```

- [ ] **Step 9: Write `base/.dockerignore`**

```
.venv
__pycache__
*.pyc
.git
chroma_data
.env
```

- [ ] **Step 10: Write `base/README.md`**

```markdown
# agentbase

Reusable local AI agent framework base — LangGraph + Gemini + Chroma + Postgres, fully Dockerized. Not tied to any specific hackathon problem.

## Local setup

1. `cp .env.example .env` and fill in `GEMINI_API_KEY`.
2. `docker compose up -d`
3. `docker compose exec app alembic upgrade head`
4. `docker compose exec app pytest` — unit tests should all pass with no API key needed.
5. `docker compose exec app pytest -m integration` — requires `GEMINI_API_KEY` set; runs the real toy multi-agent demo end-to-end.

## Day-of-hackathon checklist

1. Confirm the base still works: steps 1–5 above.
2. Read the real problem statement's Hard/Soft criteria table; translate it into a YAML file under `src/agentbase/eval/` (see `demo/toy_criteria.yaml` for the format).
3. Replace `demo/toy_data/` and the example Postgres tables in `db/models.py` with real ingestion for the real domain.
4. Replace the toy workers/tools with real ones; pick `graphs/pipeline.py` or `graphs/supervisor.py` (or mix) based on the problem's shape.
5. Wire structured output schemas per the problem's required output fields, using the patterns in `schemas/common.py`.
6. Iterate against `eval/runner.py` until all hard criteria pass.
7. Frontend/demo UI is not part of this base — build it separately once the pipeline works.
```

- [ ] **Step 11: Update repo root `.gitignore`**

Add these lines (append, don't duplicate existing entries):
```
base/.venv/
base/chroma_data/
```

- [ ] **Step 12: Commit**

```bash
cd "/path/to/agent-arena"
git add base/pyproject.toml base/uv.lock base/.env.example base/.dockerignore base/Dockerfile base/docker-compose.yml base/README.md base/src/agentbase/__init__.py base/src/agentbase/config.py base/tests/test_config.py .gitignore
git commit -m "feat(base): scaffold agentbase project, settings, and Docker Compose setup"
```

---

### Task 2: LLM factory (Gemini)

**Files:**
- Create: `base/src/agentbase/llm/__init__.py`
- Create: `base/src/agentbase/llm/providers.py`
- Create: `base/src/agentbase/llm/factory.py`
- Test: `base/tests/test_llm_factory.py`

**Interfaces:**
- Consumes: `agentbase.config.settings` (Task 1).
- Produces: `agentbase.llm.factory.get_llm(model: str | None = None, temperature: float | None = None) -> BaseChatModel`. All later tasks needing an LLM call this function — never instantiate a chat model directly.

- [ ] **Step 1: Write `base/src/agentbase/llm/__init__.py`** (empty file)

- [ ] **Step 2: Write `base/src/agentbase/llm/providers.py`**

```python
"""
Provider registry for the LLM factory.

To add a new provider (e.g. Claude, OpenAI) later:
1. Add a branch here returning the right LangChain chat model class,
   reading its own API key from `agentbase.config.Settings`.
2. Add the matching field to `Settings`.
That's the whole pattern — no other module needs to change.
"""
from langchain_google_genai import ChatGoogleGenerativeAI

from agentbase.config import settings


def get_chat_model(model: str | None = None, temperature: float | None = None) -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=model or settings.agent_llm_model,
        google_api_key=settings.gemini_api_key,
        temperature=temperature if temperature is not None else 0.2,
    )
```

- [ ] **Step 3: Write `base/src/agentbase/llm/factory.py`**

```python
from langchain_core.language_models.chat_models import BaseChatModel

from agentbase.llm.providers import get_chat_model


def get_llm(model: str | None = None, temperature: float | None = None) -> BaseChatModel:
    """Return a ready-to-use chat model. Gemini-backed by default; see providers.py to add another provider."""
    return get_chat_model(model=model, temperature=temperature)
```

- [ ] **Step 4: Write the failing test `base/tests/test_llm_factory.py`**

```python
from langchain_core.language_models.chat_models import BaseChatModel

from agentbase.llm.factory import get_llm


def test_get_llm_returns_base_chat_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-construction-only")

    llm = get_llm()

    assert isinstance(llm, BaseChatModel)


def test_get_llm_respects_model_override(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-construction-only")

    llm = get_llm(model="gemini-3.1-pro", temperature=0.0)

    assert llm.model == "models/gemini-3.1-pro" or llm.model == "gemini-3.1-pro"
    assert llm.temperature == 0.0
```

- [ ] **Step 5: Run the tests**

```bash
cd base
uv run pytest tests/test_llm_factory.py -v
```
Expected: PASS. These construct the client object only — no network call happens at construction, so no real API key is needed. If `ChatGoogleGenerativeAI` normalizes the model name (e.g. prefixes `models/`), adjust the assertion in Step 4 to match what you observe rather than changing `providers.py`.

- [ ] **Step 6: Commit**

```bash
git add base/src/agentbase/llm/ base/tests/test_llm_factory.py
git commit -m "feat(base): add Gemini-backed LLM factory"
```

---

### Task 3: Structured-output schema helpers

**Files:**
- Create: `base/src/agentbase/schemas/__init__.py`
- Create: `base/src/agentbase/schemas/common.py`
- Test: `base/tests/test_schemas_common.py`

**Interfaces:**
- Produces: `agentbase.schemas.common.Confidence` (Literal type), `ConfidenceField` (annotated type), `DisclaimerMixin` (Pydantic BaseModel with `confidence` + `confidence_note`). Later schemas (toy demo, per-problem schemas on hackathon day) subclass or embed `DisclaimerMixin`.

- [ ] **Step 1: Write `base/src/agentbase/schemas/__init__.py`** (empty file)

- [ ] **Step 2: Write `base/src/agentbase/schemas/common.py`**

```python
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Confidence = Literal["low", "medium", "high"]

ConfidenceField = Annotated[
    Confidence,
    Field(description="How confident this value is: low, medium, or high."),
]


class DisclaimerMixin(BaseModel):
    confidence: ConfidenceField
    confidence_note: str = Field(
        description=(
            "Plain-language caveat: this is probabilistic guidance only, "
            "never a factual determination or basis for differential treatment."
        )
    )
```

- [ ] **Step 3: Write the failing test `base/tests/test_schemas_common.py`**

```python
import pytest
from pydantic import ValidationError

from agentbase.schemas.common import DisclaimerMixin


class ExampleField(DisclaimerMixin):
    value: str


def test_disclaimer_mixin_accepts_valid_confidence():
    field = ExampleField(value="36-50", confidence="medium", confidence_note="Inferred from vocabulary only.")

    assert field.confidence == "medium"


def test_disclaimer_mixin_rejects_invalid_confidence():
    with pytest.raises(ValidationError):
        ExampleField(value="36-50", confidence="super-sure", confidence_note="...")


def test_disclaimer_mixin_requires_note():
    with pytest.raises(ValidationError):
        ExampleField(value="36-50", confidence="high")
```

- [ ] **Step 4: Run the tests**

```bash
cd base
uv run pytest tests/test_schemas_common.py -v
```
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add base/src/agentbase/schemas/ base/tests/test_schemas_common.py
git commit -m "feat(base): add reusable confidence/disclaimer schema helpers"
```

---

### Task 4: Tool registry and example tools

**Files:**
- Create: `base/src/agentbase/tools/__init__.py`
- Create: `base/src/agentbase/tools/registry.py`
- Create: `base/src/agentbase/tools/examples.py`
- Test: `base/tests/test_tools_registry.py`

**Interfaces:**
- Produces: `agentbase.tools.registry.register_tool(func) -> BaseTool` (decorator), `agentbase.tools.registry.call_trace: list[dict]`, `agentbase.tools.registry.clear_trace() -> None`. `agentbase.tools.examples.calculator`, `agentbase.tools.examples.lookup_stub` — both `BaseTool` instances. The toy demo (Task 13) uses `calculator` and the trace list.

- [ ] **Step 1: Write `base/src/agentbase/tools/__init__.py`** (empty file)

- [ ] **Step 2: Write `base/src/agentbase/tools/registry.py`**

```python
from collections.abc import Callable
from typing import Any

from langchain_core.tools import BaseTool, tool

call_trace: list[dict[str, Any]] = []


def register_tool(func: Callable) -> BaseTool:
    """Wrap a function as a LangChain tool and log every invocation to `call_trace`."""

    def wrapped(*args, **kwargs):
        result = func(*args, **kwargs)
        call_trace.append({"tool": func.__name__, "args": args, "kwargs": kwargs, "result": result})
        return result

    wrapped.__name__ = func.__name__
    wrapped.__doc__ = func.__doc__
    return tool(wrapped)


def clear_trace() -> None:
    call_trace.clear()
```

- [ ] **Step 3: Write `base/src/agentbase/tools/examples.py`**

```python
from agentbase.tools.registry import register_tool


@register_tool
def calculator(expression: str) -> str:
    """Evaluate a simple arithmetic expression, e.g. '2 + 3 * 4'. Digits and + - * / ( ) . only."""
    allowed = set("0123456789+-*/(). ")
    if not set(expression) <= allowed:
        raise ValueError("Expression contains disallowed characters.")
    return str(eval(expression, {"__builtins__": {}}, {}))  # noqa: S307 — input is character-allowlisted above


@register_tool
def lookup_stub(term: str) -> str:
    """Stub lookup tool — replace with a real API/DB call per-problem on hackathon day."""
    return f"No real lookup wired up yet for '{term}' — replace this tool with a real one."
```

- [ ] **Step 4: Write the failing test `base/tests/test_tools_registry.py`**

```python
from agentbase.tools.examples import calculator
from agentbase.tools.registry import call_trace, clear_trace


def test_calculator_evaluates_expression():
    clear_trace()

    result = calculator.invoke({"expression": "2 + 3 * 4"})

    assert result == "14"
    assert call_trace[-1]["tool"] == "calculator"


def test_calculator_rejects_disallowed_characters():
    clear_trace()

    result = calculator.invoke({"expression": "__import__('os')"})

    assert "Error" in result or result == ""  # StructuredTool wraps raised errors; assert it did NOT evaluate
```

- [ ] **Step 5: Run the tests, fix the error-path assertion if needed**

```bash
cd base
uv run pytest tests/test_tools_registry.py -v
```
Expected: `test_calculator_evaluates_expression` PASSes. For `test_calculator_rejects_disallowed_characters`, run it and read what `.invoke()` actually returns/raises for a tool whose underlying function raises `ValueError` — LangChain's `StructuredTool.invoke` re-raises by default. If it raises instead of returning an error string, rewrite the test to use `pytest.raises(ValueError)` around the `.invoke(...)` call instead of asserting on a return value. Fix the test to match observed behavior; do not change `examples.py`'s validation logic.

- [ ] **Step 6: Commit**

```bash
git add base/src/agentbase/tools/ base/tests/test_tools_registry.py
git commit -m "feat(base): add tool registry with call tracing and example tools"
```

---

### Task 5: RAG — ingestion and retrieval (Chroma)

**Files:**
- Create: `base/src/agentbase/rag/__init__.py`
- Create: `base/src/agentbase/rag/ingest.py`
- Create: `base/src/agentbase/rag/retriever.py`
- Test: `base/tests/test_rag.py`

**Interfaces:**
- Consumes: `agentbase.config.settings` (Task 1).
- Produces: `agentbase.rag.ingest.ingest_path(path: str, collection_name: str, embeddings=None) -> int` (returns chunk count), `agentbase.rag.ingest.get_vectorstore(collection_name: str, embeddings=None) -> Chroma`, `agentbase.rag.retriever.retrieve(query: str, collection_name: str, k: int = 5, embeddings=None) -> list[dict]` (each dict has `text` and `metadata`). The toy demo (Task 13) calls `ingest_path` once at setup and `retrieve` from a worker node.

- [ ] **Step 1: Write `base/src/agentbase/rag/__init__.py`** (empty file)

- [ ] **Step 2: Write `base/src/agentbase/rag/ingest.py`**

```python
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from agentbase.config import settings


def _default_embeddings() -> Embeddings:
    return GoogleGenerativeAIEmbeddings(model=settings.agent_embedding_model, google_api_key=settings.gemini_api_key)


def get_vectorstore(collection_name: str, embeddings: Embeddings | None = None) -> Chroma:
    return Chroma(
        collection_name=collection_name,
        embedding_function=embeddings or _default_embeddings(),
        persist_directory=settings.chroma_persist_dir,
    )


def ingest_path(path: str, collection_name: str, embeddings: Embeddings | None = None) -> int:
    """Chunk every .txt/.md file under `path` (or the file itself) and add it to a Chroma collection.

    Returns the number of chunks ingested.
    """
    p = Path(path)
    files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file() and f.suffix in {".txt", ".md"})

    splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)
    texts: list[str] = []
    metadatas: list[dict] = []
    for file in files:
        content = file.read_text(encoding="utf-8")
        for chunk in splitter.split_text(content):
            texts.append(chunk)
            metadatas.append({"source": str(file)})

    if not texts:
        return 0

    store = get_vectorstore(collection_name, embeddings)
    store.add_texts(texts, metadatas=metadatas)
    return len(texts)
```

- [ ] **Step 3: Write `base/src/agentbase/rag/retriever.py`**

```python
from langchain_core.embeddings import Embeddings

from agentbase.rag.ingest import get_vectorstore


def retrieve(query: str, collection_name: str, k: int = 5, embeddings: Embeddings | None = None) -> list[dict]:
    """Return up to k chunks most relevant to `query` from a Chroma collection."""
    store = get_vectorstore(collection_name, embeddings)
    docs = store.similarity_search(query, k=k)
    return [{"text": d.page_content, "metadata": d.metadata} for d in docs]
```

- [ ] **Step 4: Write the failing test `base/tests/test_rag.py`**

Uses a deterministic fake `Embeddings` implementation so the test needs no API key or network.

```python
from langchain_core.embeddings import Embeddings

from agentbase.rag.ingest import ingest_path
from agentbase.rag.retriever import retrieve


class FakeEmbeddings(Embeddings):
    """Deterministic, hash-based fake embeddings — same text always maps to the same vector."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float((hash(t) + i) % 97) for i in range(8)] for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def test_ingest_and_retrieve_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    import agentbase.config as config_module
    monkeypatch.setattr(config_module, "settings", config_module.Settings())
    import agentbase.rag.ingest as ingest_module
    monkeypatch.setattr(ingest_module, "settings", config_module.settings)

    doc = tmp_path / "note.txt"
    doc.write_text("Borrower Asha Rao lost her job and cannot pay this week.")

    embeddings = FakeEmbeddings()
    chunk_count = ingest_path(str(doc), "test_collection", embeddings=embeddings)

    assert chunk_count == 1

    results = retrieve("Asha Rao job loss", "test_collection", k=1, embeddings=embeddings)

    assert len(results) == 1
    assert "Asha Rao" in results[0]["text"]
    assert results[0]["metadata"]["source"] == str(doc)
```

- [ ] **Step 5: Run the test**

```bash
cd base
uv run pytest tests/test_rag.py -v
```
Expected: PASS. If `Chroma(...)` construction fails because `persist_directory` doesn't yet exist, add `Path(settings.chroma_persist_dir).mkdir(parents=True, exist_ok=True)` at the top of `get_vectorstore` in `ingest.py` and re-run. If the monkeypatching of `settings` proves awkward with the installed `langchain-chroma` version, simplify the test to pass `persist_directory` directly into a locally-constructed `Chroma(...)` instead of going through `get_vectorstore`, and only test `ingest_path`'s chunking logic and `retrieve`'s querying logic separately — keep the same assertions.

- [ ] **Step 6: Commit**

```bash
git add base/src/agentbase/rag/ base/tests/test_rag.py
git commit -m "feat(base): add Chroma-backed RAG ingestion and retrieval"
```

---

### Task 6: Database models and session

**Files:**
- Create: `base/src/agentbase/db/__init__.py`
- Create: `base/src/agentbase/db/models.py`
- Create: `base/src/agentbase/db/session.py`
- Test: `base/tests/test_db_models.py`

**Interfaces:**
- Consumes: `agentbase.config.settings` (Task 1).
- Produces: `agentbase.db.models.Base` (SQLAlchemy `DeclarativeBase`), `agentbase.db.models.Account`, `agentbase.db.models.Payment`; `agentbase.db.session.engine`, `agentbase.db.session.get_session() -> Session`. Task 7 (Alembic) autogenerates migrations from `Base.metadata`. Task 8 (`sql_query` tool) uses `get_session`.

- [ ] **Step 1: Write `base/src/agentbase/db/__init__.py`** (empty file)

- [ ] **Step 2: Write `base/src/agentbase/db/models.py`**

```python
from datetime import date

from sqlalchemy import Date, ForeignKey, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Account(Base):
    """Illustrative example table — replace with real domain tables on hackathon day."""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(String(50), unique=True)
    borrower_name: Mapped[str] = mapped_column(String(200))

    payments: Mapped[list["Payment"]] = relationship(back_populates="account")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_fk: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    amount: Mapped[float] = mapped_column(Numeric(10, 2))
    paid_on: Mapped[date] = mapped_column(Date)

    account: Mapped["Account"] = relationship(back_populates="payments")
```

- [ ] **Step 3: Write `base/src/agentbase/db/session.py`**

```python
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from agentbase.config import settings

engine = create_engine(settings.database_url, future=True)
SessionLocal = sessionmaker(bind=engine, future=True, expire_on_commit=False)


def get_session() -> Session:
    return SessionLocal()
```

- [ ] **Step 4: Write the failing test `base/tests/test_db_models.py`**

This test runs against the real Postgres service (always available inside the `app` container per `docker-compose.yml`), using a transaction that's rolled back so it leaves no data behind.

```python
from datetime import date

from agentbase.db.models import Account, Payment
from agentbase.db.session import get_session


def test_account_payment_roundtrip():
    with get_session() as session:
        try:
            account = Account(account_id="TEST-001", borrower_name="Test Borrower")
            session.add(account)
            session.flush()

            payment = Payment(account_fk=account.id, amount=1500.50, paid_on=date(2026, 8, 1))
            session.add(payment)
            session.flush()

            fetched = session.get(Account, account.id)
            assert fetched.borrower_name == "Test Borrower"
            assert fetched.payments[0].amount == 1500.50
        finally:
            session.rollback()
```

- [ ] **Step 5: Run the test — expect a table-does-not-exist failure**

```bash
docker compose up -d
docker compose exec app pytest tests/test_db_models.py -v
```
Expected: FAIL with something like `relation "accounts" does not exist` — there's no migration yet. This confirms the test is exercising the real DB. Proceed to Task 7 to create the schema, then return and re-run this test.

- [ ] **Step 6: Commit** (test committed now, will pass after Task 7)

```bash
git add base/src/agentbase/db/models.py base/src/agentbase/db/session.py base/src/agentbase/db/__init__.py base/tests/test_db_models.py
git commit -m "feat(base): add SQLAlchemy models and session for example account/payment tables"
```

---

### Task 7: Alembic migrations

**Files:**
- Create: `base/alembic.ini`
- Create: `base/alembic/env.py`
- Create: `base/alembic/script.py.mako`
- Create: `base/alembic/versions/` (initial revision file, generated)

**Interfaces:**
- Consumes: `agentbase.db.models.Base` (Task 6), `agentbase.config.settings` (Task 1).
- Produces: a runnable `alembic upgrade head` that creates the `accounts` and `payments` tables. Task 6's `test_db_models.py` passes after this task.

- [ ] **Step 1: Initialize Alembic**

```bash
cd base
uv run alembic init alembic
```

- [ ] **Step 2: Edit `base/alembic.ini`**

Find the line `sqlalchemy.url = driver://user:pass@localhost/dbname` and delete it — the URL will be set dynamically from `Settings` in `env.py` instead (so it works both on host and inside the `app` container without editing this file).

- [ ] **Step 3: Edit `base/alembic/env.py`**

Near the top, after the existing imports, add:

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentbase.config import settings
from agentbase.db.models import Base

target_metadata = Base.metadata
config.set_main_option("sqlalchemy.url", settings.database_url)
```

Remove or leave commented out the pre-existing `target_metadata = None` line that Alembic's template generates — replace it with the block above (search for `target_metadata` in the generated file; there should be exactly one assignment to replace).

- [ ] **Step 4: Generate the initial migration**

```bash
docker compose up -d
docker compose exec app alembic revision --autogenerate -m "init accounts and payments"
```
Expected: a new file appears under `base/alembic/versions/` containing `op.create_table("accounts", ...)` and `op.create_table("payments", ...)`. Open it and confirm both tables and their columns are present — if autogenerate produced an empty migration, re-check Step 3's `target_metadata` wiring before proceeding.

- [ ] **Step 5: Apply the migration**

```bash
docker compose exec app alembic upgrade head
```
Expected: no errors. Verify with `docker compose exec postgres psql -U agentbase -d agentbase_dev -c '\dt'` — should list `accounts`, `payments`, and `alembic_version`.

- [ ] **Step 6: Re-run Task 6's test — it should now pass**

```bash
docker compose exec app pytest tests/test_db_models.py -v
```
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add base/alembic.ini base/alembic/
git commit -m "feat(base): add Alembic migrations, initial accounts/payments schema"
```

---

### Task 8: Read-only `sql_query` tool

**Files:**
- Create: `base/src/agentbase/db/tools.py`
- Test: `base/tests/test_db_tools.py`

**Interfaces:**
- Consumes: `agentbase.db.session.get_session` (Task 6), `agentbase.tools.registry.register_tool` (Task 4).
- Produces: `agentbase.db.tools.sql_query` (BaseTool), `agentbase.db.tools.NonSelectQueryError`. The toy demo's "lookup" worker (Task 13) calls this.

- [ ] **Step 1: Write `base/src/agentbase/db/tools.py`**

```python
from sqlalchemy import text

from agentbase.db.session import get_session
from agentbase.tools.registry import register_tool


class NonSelectQueryError(ValueError):
    pass


def _assert_select_only(query: str) -> None:
    stripped = query.strip().rstrip(";").lower()
    if not stripped.startswith("select"):
        raise NonSelectQueryError("Only SELECT statements are allowed through sql_query.")


@register_tool
def sql_query(query: str) -> list[dict]:
    """Run a read-only SQL SELECT query against the app database and return matching rows as dicts."""
    _assert_select_only(query)
    with get_session() as session:
        result = session.execute(text(query))
        columns = result.keys()
        return [dict(zip(columns, row)) for row in result.fetchall()]
```

- [ ] **Step 2: Write the failing test `base/tests/test_db_tools.py`**

```python
import pytest

from agentbase.db.tools import NonSelectQueryError, sql_query
from agentbase.db.models import Account
from agentbase.db.session import get_session


def test_sql_query_rejects_non_select():
    with pytest.raises(NonSelectQueryError):
        sql_query.func("DELETE FROM accounts")


def test_sql_query_returns_rows():
    with get_session() as session:
        try:
            session.add(Account(account_id="SQLTEST-001", borrower_name="Query Test Borrower"))
            session.flush()

            rows = sql_query.func("SELECT account_id, borrower_name FROM accounts WHERE account_id = 'SQLTEST-001'")

            assert rows == [{"account_id": "SQLTEST-001", "borrower_name": "Query Test Borrower"}]
        finally:
            session.rollback()
```

- [ ] **Step 3: Run the tests**

```bash
docker compose exec app pytest tests/test_db_tools.py -v
```
Expected: PASS. Note: `sql_query.func(...)` calls the *undecorated* function directly (LangChain's `tool()` exposes the original callable as `.func`) — this is deliberate so the test doesn't have to shape input as a `.invoke({"query": ...})` dict; either works, `.func` is just more direct for a plain unit test. If `.func` isn't available on the version of `langchain-core` installed, switch both calls to `sql_query.invoke({"query": "..."})` instead.

- [ ] **Step 4: Commit**

```bash
git add base/src/agentbase/db/tools.py base/tests/test_db_tools.py
git commit -m "feat(base): add read-only sql_query tool"
```

---

### Task 9: Graph state and sequential pipeline template

**Files:**
- Create: `base/src/agentbase/graphs/__init__.py`
- Create: `base/src/agentbase/graphs/state.py`
- Create: `base/src/agentbase/graphs/pipeline.py`
- Test: `base/tests/test_graphs_pipeline.py`

**Interfaces:**
- Produces: `agentbase.graphs.state.AgentState` (TypedDict: `input: str`, `worker_outputs: list[dict]` (accumulating), `result: dict`); `agentbase.graphs.pipeline.build_pipeline(stages: list[tuple[str, Callable[[AgentState], dict]]]) -> CompiledGraph`. Task 13's toy demo may use either this or Task 10's supervisor template.

- [ ] **Step 1: Write `base/src/agentbase/graphs/__init__.py`** (empty file)

- [ ] **Step 2: Write `base/src/agentbase/graphs/state.py`**

```python
import operator
from typing import Annotated, TypedDict


class AgentState(TypedDict, total=False):
    input: str
    worker_outputs: Annotated[list[dict], operator.add]
    result: dict
```

- [ ] **Step 3: Write `base/src/agentbase/graphs/pipeline.py`**

```python
from collections.abc import Callable

from langgraph.graph import END, StateGraph

from agentbase.graphs.state import AgentState

Stage = tuple[str, Callable[[AgentState], dict]]


def build_pipeline(stages: list[Stage]):
    """Build a fixed sequential pipeline graph from an ordered list of (name, fn) stages."""
    graph = StateGraph(AgentState)
    for name, fn in stages:
        graph.add_node(name, fn)

    graph.set_entry_point(stages[0][0])
    for (name, _), (next_name, _) in zip(stages, stages[1:]):
        graph.add_edge(name, next_name)
    graph.add_edge(stages[-1][0], END)

    return graph.compile()
```

- [ ] **Step 4: Write the failing test `base/tests/test_graphs_pipeline.py`**

Uses fake stage functions — no LLM, no network.

```python
from agentbase.graphs.pipeline import build_pipeline


def stage_one(state: dict) -> dict:
    return {"worker_outputs": [{"stage": "one", "note": f"saw input: {state['input']}"}]}


def stage_two(state: dict) -> dict:
    return {"result": {"final": True, "stage_count": len(state["worker_outputs"])}}


def test_pipeline_runs_stages_in_order():
    graph = build_pipeline([("stage_one", stage_one), ("stage_two", stage_two)])

    final_state = graph.invoke({"input": "hello", "worker_outputs": []})

    assert final_state["worker_outputs"] == [{"stage": "one", "note": "saw input: hello"}]
    assert final_state["result"] == {"final": True, "stage_count": 1}
```

- [ ] **Step 5: Run the test**

```bash
cd base
uv run pytest tests/test_graphs_pipeline.py -v
```
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add base/src/agentbase/graphs/__init__.py base/src/agentbase/graphs/state.py base/src/agentbase/graphs/pipeline.py base/tests/test_graphs_pipeline.py
git commit -m "feat(base): add shared graph state and sequential pipeline template"
```

---

### Task 10: Supervisor-workers graph template

**Files:**
- Create: `base/src/agentbase/graphs/supervisor.py`
- Test: `base/tests/test_graphs_supervisor.py`

**Interfaces:**
- Consumes: `agentbase.graphs.state.AgentState` (Task 9).
- Produces: `agentbase.graphs.supervisor.build_supervisor(workers: dict[str, Callable], router: Callable[[AgentState], str], synthesize: Callable[[AgentState], dict]) -> CompiledGraph`. Task 13's toy demo uses this template.

- [ ] **Step 1: Write `base/src/agentbase/graphs/supervisor.py`**

```python
from collections.abc import Callable

from langgraph.graph import END, StateGraph

from agentbase.graphs.state import AgentState

Worker = Callable[[AgentState], dict]
Router = Callable[[AgentState], str]


def build_supervisor(workers: dict[str, Worker], router: Router, synthesize: Worker):
    """Build a supervisor graph: `router` picks the next worker (by name) or 'synthesize' after each step."""
    graph = StateGraph(AgentState)

    for name, fn in workers.items():
        graph.add_node(name, fn)
    graph.add_node("synthesize", synthesize)

    routes = {name: name for name in workers}
    routes["synthesize"] = "synthesize"

    graph.set_conditional_entry_point(router, routes)
    for name in workers:
        graph.add_conditional_edges(name, router, routes)
    graph.add_edge("synthesize", END)

    return graph.compile()
```

- [ ] **Step 2: Write the failing test `base/tests/test_graphs_supervisor.py`**

Fake router/workers — no LLM. The router visits `research`, then `analysis`, then synthesizes.

```python
from agentbase.graphs.supervisor import build_supervisor


def research(state: dict) -> dict:
    return {"worker_outputs": [{"worker": "research", "note": "found context"}]}


def analysis(state: dict) -> dict:
    return {"worker_outputs": [{"worker": "analysis", "note": "computed something"}]}


def synthesize(state: dict) -> dict:
    visited = [o["worker"] for o in state["worker_outputs"]]
    return {"result": {"visited": visited}}


def make_router():
    plan = ["research", "analysis", "synthesize"]
    calls = {"i": 0}

    def router(state: dict) -> str:
        step = plan[calls["i"]]
        calls["i"] += 1
        return step

    return router


def test_supervisor_visits_workers_then_synthesizes():
    graph = build_supervisor(
        workers={"research": research, "analysis": analysis},
        router=make_router(),
        synthesize=synthesize,
    )

    final_state = graph.invoke({"input": "case #1", "worker_outputs": []})

    assert final_state["result"] == {"visited": ["research", "analysis"]}
```

- [ ] **Step 3: Run the test**

```bash
cd base
uv run pytest tests/test_graphs_supervisor.py -v
```
Expected: PASS. If `set_conditional_entry_point` or `add_conditional_edges` signatures differ from the installed `langgraph` ^1.2 (API names can shift between minor versions), check `uv run python -c "import langgraph.graph; help(langgraph.graph.StateGraph)"` for the exact method names/signatures and adjust `supervisor.py` accordingly — keep the same `build_supervisor` public signature.

- [ ] **Step 4: Commit**

```bash
git add base/src/agentbase/graphs/supervisor.py base/tests/test_graphs_supervisor.py
git commit -m "feat(base): add supervisor-workers graph template"
```

---

### Task 11: Eval harness — threshold/structural checks and runner

**Files:**
- Create: `base/src/agentbase/eval/__init__.py`
- Create: `base/src/agentbase/eval/checks.py`
- Create: `base/src/agentbase/eval/runner.py`
- Test: `base/tests/test_eval_runner.py`

**Interfaces:**
- Produces: `agentbase.eval.checks.CheckResult` (Pydantic: `name`, `passed`, `detail`), `agentbase.eval.checks.CHECKS` (dict of check-type name → function); `agentbase.eval.runner.load_criteria(path) -> list[dict]`, `agentbase.eval.runner.run_eval(results: dict, criteria_path: str) -> list[CheckResult]`, `agentbase.eval.runner.print_report(outcomes: list[CheckResult]) -> bool`. Task 13's toy demo test calls `run_eval` + `print_report`.

- [ ] **Step 1: Write `base/src/agentbase/eval/__init__.py`** (empty file)

- [ ] **Step 2: Write `base/src/agentbase/eval/checks.py`**

```python
from typing import Any

from pydantic import BaseModel


class CheckResult(BaseModel):
    name: str
    passed: bool
    detail: str


def _get_path(data: dict, path: str) -> Any:
    value: Any = data
    for part in path.split("."):
        value = value[part]
    return value


def check_threshold(data: dict, name: str, path: str, min: float | None = None, max: float | None = None) -> CheckResult:
    value = _get_path(data, path)
    ok = True
    if min is not None and value < min:
        ok = False
    if max is not None and value > max:
        ok = False
    return CheckResult(name=name, passed=ok, detail=f"{path}={value} (min={min}, max={max})")


def check_required_fields(data: dict, name: str, path: str, fields: list[str]) -> CheckResult:
    value = _get_path(data, path)
    missing = [f for f in fields if f not in value]
    return CheckResult(name=name, passed=not missing, detail=f"missing={missing}" if missing else "all present")


def check_set_coverage(data: dict, name: str, path: str, min_count: int) -> CheckResult:
    value = _get_path(data, path)
    count = len(set(value))
    return CheckResult(name=name, passed=count >= min_count, detail=f"covered={count} (min={min_count})")


CHECKS = {
    "threshold": check_threshold,
    "required_fields": check_required_fields,
    "set_coverage": check_set_coverage,
}
```

- [ ] **Step 3: Write `base/src/agentbase/eval/runner.py`**

```python
from pathlib import Path

import yaml

from agentbase.eval.checks import CHECKS, CheckResult


def load_criteria(path: str) -> list[dict]:
    return yaml.safe_load(Path(path).read_text())


def run_eval(results: dict, criteria_path: str) -> list[CheckResult]:
    criteria = load_criteria(criteria_path)
    outcomes = []
    for c in criteria:
        check_fn = CHECKS[c["type"]]
        kwargs = {k: v for k, v in c.items() if k != "type"}
        outcomes.append(check_fn(results, **kwargs))
    return outcomes


def print_report(outcomes: list[CheckResult]) -> bool:
    all_passed = True
    for o in outcomes:
        status = "PASS" if o.passed else "FAIL"
        print(f"[{status}] {o.name}: {o.detail}")
        all_passed = all_passed and o.passed
    return all_passed
```

- [ ] **Step 4: Write the failing test `base/tests/test_eval_runner.py`**

```python
from agentbase.eval.runner import print_report, run_eval


def test_run_eval_mixed_pass_fail(tmp_path):
    criteria_file = tmp_path / "criteria.yaml"
    criteria_file.write_text(
        """
- name: accuracy_ok
  type: threshold
  path: metrics.accuracy
  min: 0.7
- name: has_summary_fields
  type: required_fields
  path: result
  fields: [summary, confidence]
- name: dialects_covered
  type: set_coverage
  path: dialects
  min_count: 6
"""
    )

    results = {
        "metrics": {"accuracy": 0.82},
        "result": {"summary": "ok"},
        "dialects": ["a", "b", "c"],
    }

    outcomes = run_eval(results, str(criteria_file))

    assert outcomes[0].passed is True
    assert outcomes[1].passed is False
    assert outcomes[2].passed is False
    assert print_report(outcomes) is False
```

- [ ] **Step 5: Run the test**

```bash
cd base
uv run pytest tests/test_eval_runner.py -v
```
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add base/src/agentbase/eval/__init__.py base/src/agentbase/eval/checks.py base/src/agentbase/eval/runner.py base/tests/test_eval_runner.py
git commit -m "feat(base): add threshold/structural eval checks and criteria runner"
```

---

### Task 12: LLM-as-judge

**Files:**
- Create: `base/src/agentbase/eval/judge.py`
- Test: `base/tests/test_eval_judge.py`

**Interfaces:**
- Consumes: `agentbase.llm.factory.get_llm` (Task 2).
- Produces: `agentbase.eval.judge.Verdict` (Pydantic: `score: float`, `reasoning: str`, `passed: bool`), `agentbase.eval.judge.judge(output: str, rubric: str, llm=None) -> Verdict`.

- [ ] **Step 1: Write `base/src/agentbase/eval/judge.py`**

```python
from pydantic import BaseModel, Field

from agentbase.llm.factory import get_llm


class Verdict(BaseModel):
    score: float = Field(ge=0, le=1)
    reasoning: str
    passed: bool


def judge(output: str, rubric: str, llm=None) -> Verdict:
    """Grade `output` against `rubric` using an LLM, returning a structured Verdict."""
    model = (llm or get_llm()).with_structured_output(Verdict)
    prompt = (
        f"Rubric:\n{rubric}\n\nOutput to grade:\n{output}\n\n"
        "Score it from 0 to 1, explain your reasoning briefly, and decide pass/fail."
    )
    return model.invoke(prompt)
```

- [ ] **Step 2: Write the failing test `base/tests/test_eval_judge.py`**

Uses a fake LLM so no real Gemini call happens.

```python
from agentbase.eval.judge import Verdict, judge


class FakeStructuredModel:
    def __init__(self, verdict: Verdict):
        self._verdict = verdict

    def invoke(self, prompt: str) -> Verdict:
        return self._verdict


class FakeLLM:
    def __init__(self, verdict: Verdict):
        self._verdict = verdict

    def with_structured_output(self, schema):
        return FakeStructuredModel(self._verdict)


def test_judge_returns_verdict_from_llm():
    fake_verdict = Verdict(score=0.9, reasoning="Concise and actionable.", passed=True)
    fake_llm = FakeLLM(fake_verdict)

    result = judge(output="Offer a 3-month EMI deferral.", rubric="Must be <=20 words and actionable.", llm=fake_llm)

    assert result == fake_verdict
```

- [ ] **Step 3: Run the test**

```bash
cd base
uv run pytest tests/test_eval_judge.py -v
```
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add base/src/agentbase/eval/judge.py base/tests/test_eval_judge.py
git commit -m "feat(base): add LLM-as-judge for subjective eval criteria"
```

---

### Task 13: Toy end-to-end demo

**Files:**
- Create: `base/src/agentbase/demo/__init__.py`
- Create: `base/src/agentbase/demo/toy_data/note1.txt`
- Create: `base/src/agentbase/demo/toy_data/note2.txt`
- Create: `base/src/agentbase/demo/toy_criteria.yaml`
- Create: `base/src/agentbase/demo/toy_graph.py`
- Test: `base/tests/test_toy_demo.py`

**Interfaces:**
- Consumes: everything from Tasks 2–12.
- Produces: `agentbase.demo.toy_graph.run_toy_demo() -> dict` (the graph's final `result` dict). This is the base's own proof of correctness.

- [ ] **Step 1: Write `base/src/agentbase/demo/__init__.py`** (empty file)

- [ ] **Step 2: Write toy data files**

`base/src/agentbase/demo/toy_data/note1.txt`:
```
Borrower Asha Rao mentioned during the call that she lost her job last month and cannot pay this week. She sounded distressed.
```

`base/src/agentbase/demo/toy_data/note2.txt`:
```
Borrower Vikram Shah agreed to pay the full outstanding amount by Friday. He sounded cooperative.
```

- [ ] **Step 3: Write `base/src/agentbase/demo/toy_criteria.yaml`**

```yaml
- name: has_summary_and_confidence
  type: required_fields
  path: result
  fields: [summary, confidence, confidence_note]
- name: workers_ran
  type: threshold
  path: worker_count
  min: 3
```

- [ ] **Step 4: Write `base/src/agentbase/demo/toy_graph.py`**

```python
from agentbase.db.models import Account
from agentbase.db.session import get_session
from agentbase.db.tools import sql_query
from agentbase.graphs.state import AgentState
from agentbase.graphs.supervisor import build_supervisor
from agentbase.llm.factory import get_llm
from agentbase.rag.ingest import ingest_path
from agentbase.rag.retriever import retrieve
from agentbase.schemas.common import DisclaimerMixin
from agentbase.tools.examples import calculator
from pathlib import Path


class ToyResult(DisclaimerMixin):
    summary: str


TOY_DATA_PATH = str(Path(__file__).parent / "toy_data")
TOY_COLLECTION = "toy_demo_notes"
TOY_ACCOUNT_ID = "TOY-DEMO-001"
TOY_OVERDUE_DAYS = 22
TOY_GRACE_PERIOD_DAYS = 30


def _seed() -> None:
    ingest_path(TOY_DATA_PATH, TOY_COLLECTION)
    with get_session() as session:
        existing = session.query(Account).filter_by(account_id=TOY_ACCOUNT_ID).first()
        if not existing:
            session.add(Account(account_id=TOY_ACCOUNT_ID, borrower_name="Asha Rao"))
            session.commit()


def research_worker(state: AgentState) -> dict:
    chunks = retrieve(state["input"], TOY_COLLECTION, k=2)
    return {"worker_outputs": [{"worker": "research", "chunks": [c["text"] for c in chunks]}]}


def lookup_worker(state: AgentState) -> dict:
    rows = sql_query.func(f"SELECT account_id, borrower_name FROM accounts WHERE account_id = '{TOY_ACCOUNT_ID}'")
    return {"worker_outputs": [{"worker": "lookup", "rows": rows}]}


def analysis_worker(state: AgentState) -> dict:
    days_remaining = calculator.invoke({"expression": f"{TOY_GRACE_PERIOD_DAYS} - {TOY_OVERDUE_DAYS}"})
    return {"worker_outputs": [{"worker": "analysis", "days_remaining_in_grace_period": days_remaining}]}


def make_synthesize():
    llm = get_llm().with_structured_output(ToyResult)

    def synthesize(state: AgentState) -> dict:
        context = "\n".join(str(o) for o in state["worker_outputs"])
        prompt = (
            f"Borrower case: {state['input']}\n\nGathered context:\n{context}\n\n"
            "Summarize the borrower's situation in one sentence and give a confidence "
            "level with a disclaimer note, per the required schema."
        )
        result: ToyResult = llm.invoke(prompt)
        return {"result": result.model_dump()}

    return synthesize


def make_router():
    plan = ["research", "lookup", "analysis", "synthesize"]
    state_holder = {"i": 0}

    def router(state: AgentState) -> str:
        step = plan[state_holder["i"]]
        state_holder["i"] += 1
        return step

    return router


def run_toy_demo() -> dict:
    _seed()

    graph = build_supervisor(
        workers={"research": research_worker, "lookup": lookup_worker, "analysis": analysis_worker},
        router=make_router(),
        synthesize=make_synthesize(),
    )

    final_state = graph.invoke({"input": "What is Asha Rao's situation?", "worker_outputs": []})
    result = dict(final_state["result"])
    result["worker_count"] = len(final_state["worker_outputs"])
    return result
```

- [ ] **Step 5: Write the failing test `base/tests/test_toy_demo.py`**

```python
from pathlib import Path

import pytest

from agentbase.demo.toy_graph import run_toy_demo
from agentbase.eval.runner import print_report, run_eval

TOY_CRITERIA_PATH = str(
    Path(__file__).resolve().parents[1] / "src" / "agentbase" / "demo" / "toy_criteria.yaml"
)


@pytest.mark.integration
def test_toy_demo_end_to_end():
    results = run_toy_demo()

    outcomes = run_eval(results, TOY_CRITERIA_PATH)

    assert print_report(outcomes) is True
```

- [ ] **Step 6: Run the unit suite (no API key needed) to confirm this new test is correctly skipped by default**

```bash
docker compose exec app pytest -v
```
Expected: all previous tasks' tests PASS; `test_toy_demo_end_to_end` is deselected (not run) because it's marked `integration` and the default `testpaths`/no `-m integration` flag excludes it. If pytest is configured to run all tests regardless of markers, add `addopts = "-m 'not integration'"` to the `[tool.pytest.ini_options]` table in `pyproject.toml` (Task 1) so the default run truly excludes it, then re-run.

- [ ] **Step 7: Run the integration test with a real key**

Ensure `GEMINI_API_KEY` is set in `base/.env`, then:
```bash
docker compose exec app pytest -m integration -v
```
Expected: PASS, with a printed `[PASS]`/`[FAIL]` report from `print_report`. If it fails, read the printed detail lines — they'll tell you which criterion failed and why (e.g. Gemini's structured output didn't include a required field). Iterate on `toy_graph.py`'s prompt or `ToyResult` schema until it passes; this loop is exactly what the eval harness is for.

- [ ] **Step 8: Commit**

```bash
git add base/src/agentbase/demo/ base/tests/test_toy_demo.py base/pyproject.toml
git commit -m "feat(base): add toy end-to-end multi-agent demo proving the full stack"
```

---

### Task 14: Final full-stack smoke test and README polish

**Files:**
- Modify: `base/README.md`

**Interfaces:**
- None — this task verifies the whole base works from a cold start, matching what you'd actually do on hackathon morning.

- [ ] **Step 1: From a clean state, bring the whole stack up**

```bash
cd base
docker compose down -v
docker compose up -d --build
```
Expected: both `postgres` and `app` containers become healthy/running.

- [ ] **Step 2: Run migrations**

```bash
docker compose exec app alembic upgrade head
```
Expected: no errors.

- [ ] **Step 3: Run the full unit suite**

```bash
docker compose exec app pytest -v
```
Expected: every test from Tasks 1–13 (except the `integration`-marked one) PASSes.

- [ ] **Step 4: Run the integration test**

```bash
docker compose exec app pytest -m integration -v
```
Expected: PASS (requires `GEMINI_API_KEY` set in `base/.env`).

- [ ] **Step 5: Review and tighten `base/README.md`**

Re-read the file written in Task 1, Step 10. Confirm every command in it matches what you actually ran in Steps 1–4 above (paths, flags, order). Fix any drift.

- [ ] **Step 6: Commit**

```bash
git add base/README.md
git commit -m "docs(base): verify full-stack cold start and finalize README"
```
