# Agent Arena

A local red-team and regression system for AI collections agents.

Banks put AI agents on collection calls. They pass friendly tests, then break under pressure: they leak a balance before verifying identity, threaten a grieving family, or claim to be human. Agent Arena attacks an agent with adversarial "borrower" personas, keeps every attack that reproduces as a permanent test, lets a blue-team patcher edit the agent's prompt, and only promotes a new version when statistics say it is better than the old one.

It was built for a two-day hackathon on two problems together: an adversarial borrower red-team agent, and an agent evaluation and regression pipeline.

```
attack -> judge -> replay-verify -> save as test case -> patch -> gate -> promote -> attackers evolve -> repeat
```

![Agent Arena demo](docs/demo/agent-arena-demo.gif)

*20-second demo. [Download the full-quality mp4](https://github.com/UL7R4HAV0C/agent-arena/raw/main/docs/demo/agent-arena-demo.mp4) (with music). Music: "Happy Beats / Business Moves vol. 10" by Sascha Ende, [ende.app](https://ende.app), licensed CC BY 4.0.*


## How it works

- **Red team**: a persona engine (50 personas, 10 tested by default, several Indian languages), an adaptive attacker and a coach that mutates tactics. It is rewarded only for failures that replay.
- **Blue team**: a patcher that edits the agent's prompt, guardrails and tool policy to produce the next version. A human sees the diff first and picks Go, Edit or Reject.
- **Referee (judge)**: frozen, calibrated, blind to the agent version. It treats transcripts as untrusted data (random-nonce delimiters, schema-validated output, fail closed to `needs_review`). 18 conduct rules (R1-R18), with code-based checks before the LLM judge.
- **Verified replay**: a failure is frozen as the exact attacker script and replayed three times; two or more reproductions means `verified`. Similar failures are clustered so one bug counts once.
- **Gate**: paired confidence intervals on identical conversations, an equivalence margin with an `inconclusive` verdict, per-segment checks with multiple-comparison correction, an A/A false-alarm test, and replay of every saved attack.
- **Blind forge**: test versions are derived with random ids and a sealed key, so whoever builds the platform cannot tune against them.
- **Safety and cost controls**: egress allowlist, kill switch, run-wide LLM-call and cost caps, per-role provider profiles, and a fake-LLM mode so everything runs without API keys.

## Repository layout

```
base/
  src/agentbase/arena/    arena service (FastAPI): adapters, red, blue, judge, verify, eval, forge, runner, runs, sandbox
  src/agentbase/agents_svc/  the agent versions under test (settlement agent with tools)
  src/agentbase/mocklender/  mock lender backend (accounts, OTP, settlement tools)
  src/agentbase/            reusable framework base (LangGraph, Chroma, Postgres, MLflow tracing)
  agent_versions/         agent versions (system prompt, guardrails, tool policy)
  prompts/                attacker, coach, judge, patcher and simulator prompts, persona definitions
  config/                 rules, tactics, suites, pricing, budget, targets
  frontend/               React 19 + TypeScript + Tailwind app (19 screens), nginx
  dashboard/              earlier Streamlit dashboard
  alembic/                Postgres migrations
  tests/                  pytest suite
docs/                     design spec, implementation plans, frontend contract, demo script, diagrams
```

## Run it

Everything runs locally with Docker Compose. From `base/`:

```
cp .env.example .env          # add GEMINI_API_KEY for live mode; fake mode needs no key
docker compose up -d --build frontend
```

This also starts `arena`, `agents`, `mock-lender`, `postgres` and `mlflow`. Open http://127.0.0.1:8080. With no keys or an empty database, press "Watch the demo run" on the Overview page to replay a recorded run offline. See `docs/frontend/README.md` and `docs/demo/DEMO-SCRIPT.md`.

Run the tests with `docker compose exec app pytest -v` (unit tests need no API key).

## Documentation

- `docs/superpowers/specs/2026-11-19-arena-red-blue-design.md`: design spec (roles, ADRs, rules, personas)
- `docs/arena-plan-part*.md`: architecture, contracts and work packages
- `docs/frontend/`: frontend architecture and runs API contract
- `docs/arena/`: forger and labelling guides
- `base/docs/arena/`: external-targets runbook, key rotation, CI gate example
- `base/README.md`: the framework base

All data is synthetic. No real customer data is included.
