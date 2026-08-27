# agentbase

Reusable local AI agent framework base — LangGraph + Gemini + Chroma + Postgres, fully Dockerized. Not tied to any specific hackathon problem.

## Local setup

1. `cp .env.example .env` and fill in `GEMINI_API_KEY` (this step is required to run the integration test below, but the base builds, migrates, and unit-tests cleanly even with it left empty).
2. `cd base` then `docker compose up -d --build`
3. `docker compose exec app alembic upgrade head`
4. `docker compose exec app pytest -v` — unit tests should all pass with no API key needed (the `integration`-marked test is deselected by default).
5. `docker compose exec app pytest -m integration -v` — requires a real `GEMINI_API_KEY` in `.env`; runs the toy multi-agent demo end-to-end against the live Gemini API.

Steps 1–4 have been verified from a cold start (`docker compose down -v` + `up -d --build`, fresh volumes): both containers come up healthy, migrations apply cleanly, and the full unit suite (18 tests) passes with 1 test correctly deselected. Step 5 has not yet been run end-to-end in this environment — no `GEMINI_API_KEY` was available — though `pytest -m integration --collect-only -v` confirms the test collects without error. Running step 5 with a real key is the one remaining verification step before the base is fully proven.

## Day-of-hackathon checklist

1. Confirm the base still works: steps 1–5 above.
2. Read the real problem statement's Hard/Soft criteria table; translate it into a YAML file under `src/agentbase/eval/` (see `demo/toy_criteria.yaml` for the format).
3. Replace `demo/toy_data/` and the example Postgres tables in `db/models.py` with real ingestion for the real domain.
4. Replace the toy workers/tools with real ones; pick `graphs/pipeline.py` or `graphs/supervisor.py` (or mix) based on the problem's shape.
5. Wire structured output schemas per the problem's required output fields, using the patterns in `schemas/common.py`.
6. Iterate against `eval/runner.py` until all hard criteria pass.
7. Frontend/demo UI is not part of this base — build it separately once the pipeline works.
