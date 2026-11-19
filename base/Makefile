# Arena dev commands. All run against the Docker Compose stack in this directory.
COMPOSE = docker compose
EXEC    = $(COMPOSE) exec -T arena

.PHONY: up down ps logs migrate test lint smoke demo record-demo load-test calibrate aa-test gate seed-data reset

up:        ## build and start everything, wait until healthy
	$(COMPOSE) up -d --build --wait

down:
	$(COMPOSE) down

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100 arena agents mock-lender

migrate:   ## apply Alembic migrations
	$(EXEC) alembic upgrade head

test:      ## unit, contract and integration tests (fake LLM, no keys needed)
	$(EXEC) pytest -q

lint:
	$(EXEC) ruff check .

# Arena CLI wrappers: `make <name> ARGS="..."`. Each runs `python -m agentbase.arena.cli <name>`.
smoke demo record-demo calibrate aa-test gate seed-data reset:
	$(EXEC) python -m agentbase.arena.cli $@ $(ARGS)

load-test:  ## removed (Part 3 amendment): use the timed-eval CLI command
	@echo "load-test was removed; use timed-eval" >&2; exit 2
