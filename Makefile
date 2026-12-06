.PHONY: test lint typecheck fmt migrate up

test:
	uv run pytest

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
