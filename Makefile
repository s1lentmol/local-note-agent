UV ?= uv
COMPOSE ?= docker compose
# Existing SQLite/ORM tests require the prototype extra; CI runs them separately.
PROTOTYPE_TESTS := tests/test_migrations.py tests/test_mvp.py tests/test_notes.py tests/test_web.py tests/test_worker_process.py

.PHONY: setup init up down status logs restart lint test migrate test-db
setup:
	$(UV) sync --project backend --locked --python 3.11
init:
	sh scripts/init-env.sh
up:
	$(COMPOSE) up --build --wait --wait-timeout "$$($(COMPOSE) config --environment | sed -n 's/^COMPOSE_WAIT_TIMEOUT=//p' | awk '{value=$$0} END {print (value != "" ? value : 1800)}')"
down:
	$(COMPOSE) down
status:
	$(COMPOSE) ps -a
restart:
	$(MAKE) down
	$(MAKE) up
logs:
	$(COMPOSE) logs --follow
lint:
	$(UV) run --directory backend --locked ruff check .
	$(UV) run --directory backend --locked ruff format --check .
test:
	$(UV) run --directory backend --locked pytest tests $(addprefix --ignore=,$(PROTOTYPE_TESTS)) --ignore=tests/postgres

# Run the same schema migration explicitly when needed.
migrate:
	$(COMPOSE) run --rm --no-deps migrate
test-db:
	sh scripts/test-postgres.sh

.PHONY: eval
eval:
	NOTE_AGENT_EVAL=1 sh scripts/test-postgres.sh -q -s -k test_quality_eval
