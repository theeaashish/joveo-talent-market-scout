.DEFAULT_GOAL := help

UV := uv run --locked

.PHONY: checkpoints help install db up down dev logs migrate upgrade downgrade migrate-check lint lint-fix format format-check typecheck test test-cov check clean

help: ## List available commands
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Install dependencies from the lockfile
	uv sync --locked --all-groups

clean: ## Remove Python and tool caches
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -type f \( -name '*.py[co]' -o -name '.coverage*' \) -delete
	rm -rf .pytest_cache .ruff_cache .mypy_cache .pyright htmlcov coverage.xml dist build

db: ## Start PostgreSQL only for local host development
	docker compose up --detach --wait db

up: ## Start the Compose API and PostgreSQL
	docker compose up --build --detach --wait

down: ## Stop the Compose services
	docker compose down

dev: ## Run the API locally with reload
	$(UV) uvicorn app.main:app --reload

logs: ## Follow persistent logs with ANSI colors
	$(UV) python -m app.core.log_viewer logs/app.log -f

migrate: export MIGRATION_MESSAGE := $(value msg)
migrate: ## Generate a migration with msg="description"
	@if [ -z "$${MIGRATION_MESSAGE}" ]; then printf '%s\n' 'Usage: make migrate msg="description"' >&2; exit 2; fi
	$(UV) alembic revision --autogenerate --message="$${MIGRATION_MESSAGE}"

checkpoints: ## Bootstrap LangGraph checkpoints and preferences after migrations
	$(UV) python -m app.agent.checkpoints

upgrade: ## Apply migrations through head
	$(UV) alembic upgrade head

downgrade: ## Revert one migration
	$(UV) alembic downgrade -1

migrate-check: ## Verify migrations apply and match models
	$(UV) alembic upgrade head
	$(UV) alembic check

lint: ## Run Ruff lint checks
	$(UV) ruff check .

lint-fix: ## Apply Ruff lint fixes
	$(UV) ruff check --fix .

format: ## Format Python code with Ruff
	$(UV) ruff format .

format-check: ## Check Python formatting
	$(UV) ruff format --check .

typecheck: ## Type-check the app and tests
	$(UV) pyright

test: ## Run tests against the dedicated test database
	$(UV) pytest

test-cov: ## Run tests with coverage
	$(UV) pytest --cov=app --cov-report=term-missing

check: lint format-check typecheck test ## Run lint, format, type, and test checks
