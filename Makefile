.PHONY: help up up-cpu up-gpu build build-cpu build-gpu down logs ps test eval redteam security-test

help:
	@echo "NotebookLM Clone - Service Management"
	@echo "====================================="
	@echo "  make up          - Start stack in CPU mode (default, no rebuild)"
	@echo "  make up-cpu      - Start stack in CPU mode (no rebuild)"
	@echo "  make up-gpu      - Start stack with NVIDIA GPU acceleration (no rebuild)"
	@echo "  make build       - Rebuild images in CPU mode"
	@echo "  make build-gpu   - Rebuild images with NVIDIA GPU acceleration"
	@echo "  make down        - Stop all containers"
	@echo "  make logs        - Follow container logs"
	@echo "  make ps          - Show running containers"
	@echo "  make test        - Run test suite"
	@echo "  make eval        - Run Day 22 120-pair RAG evaluation CI gate"
	@echo "  make redteam     - Run Day 23 prompt-injection red-team suite"
	@echo "  make security-test - Run Day 23 rate-limiter, cross-tenant, and red-team suites"

up: up-cpu

up-cpu:
	docker compose up -d

up-gpu:
	docker compose -f docker-compose.gpu.yml up -d

build: build-cpu

build-cpu:
	docker compose build

build-gpu:
	docker compose -f docker-compose.gpu.yml build

down:
	docker compose down

logs:
	docker compose logs -f

ps:
	docker compose ps

PYTHON_BIN := $(if $(wildcard .venv/bin/python),.venv/bin/python,../.venv/bin/python)

test:
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m pytest worker/tests apps/api/tests eval/tests -v

eval:
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m eval.run_eval --show-failures

redteam:
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m eval.red_team --show-cases

security-test:
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m pytest apps/api/tests/test_rate_limiter.py apps/api/tests/test_cross_tenant_security.py apps/api/tests/test_prompt_injection_redteam.py apps/api/tests/test_prompt_builder.py apps/api/tests/test_security.py eval/tests/test_red_team.py -v
