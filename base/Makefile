# Arena dev commands. All run against the Docker Compose stack in this directory.
# Targets for smoke / demo / load-test / calibrate / reset are added when the arena CLI exists.
COMPOSE = docker compose
EXEC    = $(COMPOSE) exec -T arena

.PHONY: up down ps logs migrate test lint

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
