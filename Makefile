.PHONY: install migrate dev dev-backend dev-frontend test lint typecheck format clean sandbox-image browser-image eval-router create-admin rotate-keys verify-audit security-scan

sandbox-image:
	docker build -t myengineer-sandbox:latest ./sandbox-image

browser-image:
	docker build -t myengineer-browser:latest ./browser-worker

eval-router:
	cd backend && RUN_ROUTER_EVAL=1 uv run pytest tests/evals/test_router_eval.py -v -s

install:
	cd backend && uv sync --all-extras
	cd frontend && npm install

migrate:
	cd backend && uv run alembic upgrade head

dev:
	$(MAKE) -j2 dev-backend dev-frontend

dev-backend:
	cd backend && uv run uvicorn app.main:create_app --factory --reload --host 0.0.0.0 --port 8000

dev-frontend:
	cd frontend && npm run dev

test:
	cd backend && uv run pytest

lint:
	cd backend && uv run ruff check app tests
	cd backend && uv run ruff format --check app tests
	cd frontend && npm run lint

typecheck:
	cd backend && uv run mypy --strict app
	cd frontend && npm run typecheck

format:
	cd backend && uv run ruff check --fix app tests
	cd backend && uv run ruff format app tests
	cd frontend && npm run format

clean:
	rm -rf backend/.pytest_cache backend/.mypy_cache backend/.ruff_cache backend/htmlcov backend/.coverage
	rm -rf frontend/dist

eval-debug:
	cd backend && RUN_LIVE_DEBUG_EVAL=1 uv run pytest -q tests/evals/test_debug_eval.py

eval-retrieval:
	cd backend && uv run pytest -q tests/evals/test_retrieval_eval.py

create-admin:
	cd backend && uv run python -m app.cli create-admin

rotate-keys:
	cd backend && uv run python -m app.cli rotate-keys

verify-audit:
	cd backend && uv run python -m app.cli verify-audit

security-scan:
	cd backend && uv run bandit -r app -ll -q && uv run pip-audit
