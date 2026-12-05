.PHONY: setup up down test lint type-check run-api run-mcp

setup:
	python -m pip install -c requirements-ci.txt -e ".[dev]"

up:
	docker compose up -d --wait

down:
	docker compose down

test:
	python -m pytest

lint:
	ruff check .
	ruff format --check .

type-check:
	mypy src

run-api: up
	python -m uvicorn temporal_graph_memory.api:app --reload --reload-dir src --port 8001

run-mcp:
	python -m temporal_graph_memory.mcp_server
