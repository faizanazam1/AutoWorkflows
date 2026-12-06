.PHONY: test test-python test-frontend load lint typecheck fmt migrate up

test: test-python test-frontend

test-python:
	uv run pytest

# Queue throughput, webhook intake and the noisy-tenant lag (tests/load). Real clock, several
# worker processes, Docker for Postgres. Not part of `make test` or CI. Results: docs/design.md 9.
load:
	uv run pytest -m load tests/load -s -q

test-frontend:
	cd frontend && npm test

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run lint-imports
	uv run python scripts/lint_no_now.py

typecheck:
	uv run pyright

fmt:
	uv run ruff format .
	uv run ruff check --fix .

migrate:
	uv run alembic upgrade head

up:
	docker compose up --build
