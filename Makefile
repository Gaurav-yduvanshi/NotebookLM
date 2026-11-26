.PHONY: help up up-cpu up-gpu build build-cpu build-gpu down logs ps test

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

test:
	FAST_EMBEDDING_FALLBACK=1 .venv/bin/pytest worker/tests apps/api/tests eval/tests -v
