.PHONY: help up up-cpu up-gpu down logs ps test

help:
	@echo "NotebookLM Clone - Service Management"
	@echo "====================================="
	@echo "  make up          - Start stack in CPU mode (default)"
	@echo "  make up-cpu      - Start stack in CPU mode"
	@echo "  make up-gpu      - Start stack with NVIDIA GPU acceleration"
	@echo "  make down        - Stop all containers"
	@echo "  make logs        - Follow container logs"
	@echo "  make ps          - Show running containers"
	@echo "  make test        - Run test suite"

up: up-cpu

up-cpu:
	docker compose up --build -d

up-gpu:
	docker compose -f docker-compose.gpu.yml up --build -d

down:
	docker compose down

logs:
	docker compose logs -f

ps:
	docker compose ps

test:
	FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest worker/tests apps/api/tests -v
