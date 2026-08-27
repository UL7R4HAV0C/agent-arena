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
