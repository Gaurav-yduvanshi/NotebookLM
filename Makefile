.PHONY: help up up-cpu up-gpu up-observability down-observability build build-cpu build-gpu down logs ps test eval redteam security-test observability-test verify-containers

help:
	@echo "NotebookLM Clone - Service Management"
	@echo "====================================="
	@echo "  make up               - Start stack in CPU mode (default, no rebuild)"
	@echo "  make up-cpu           - Start stack in CPU mode (no rebuild)"
	@echo "  make up-gpu           - Start stack with NVIDIA GPU acceleration (no rebuild)"
	@echo "  make up-observability - Start CPU stack + Prometheus (:9090) + Jaeger (:16686)"
	@echo "  make down-observability - Stop stack including observability profile"
	@echo "  make build            - Rebuild images in CPU mode"
	@echo "  make build-gpu        - Rebuild images with NVIDIA GPU acceleration"
	@echo "  make down             - Stop all containers"
	@echo "  make logs             - Follow container logs"
	@echo "  make ps               - Show running containers"
	@echo "  make test             - Run test suite"
	@echo "  make eval             - Run Day 22 120-pair RAG evaluation CI gate"
	@echo "  make redteam          - Run Day 23 prompt-injection red-team suite"
	@echo "  make security-test    - Run Day 23 rate-limiter, cross-tenant, and red-team suites"
	@echo "  make observability-test - Run Day 24 metrics, tracing, usage, and CI workflow tests"
	@echo "  make verify-containers  - Validate Compose configs and build production images"

up: up-cpu

up-cpu:
	docker compose up -d

up-gpu:
	docker compose -f docker-compose.gpu.yml up -d

up-observability:
	OTEL_EXPORTER_TYPE=otlp docker compose --profile observability up -d

down-observability:
	docker compose --profile observability down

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

observability-test:
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m pytest apps/api/tests/test_metrics.py apps/api/tests/test_tracing.py apps/api/tests/test_usage.py worker/tests/test_worker_telemetry.py eval/tests/test_ci_workflows.py -v

verify-containers:
	docker compose --profile observability config -q
	POSTGRES_PASSWORD=ci MINIO_ROOT_USER=ci MINIO_ROOT_PASSWORD=ci JWT_SECRET_KEY=ci-secret docker compose -f docker-compose.prod.yml config -q
	docker build -f infra/docker/Dockerfile.api -t notebook-clone/api:ci .
	docker build -f infra/docker/Dockerfile.worker-io -t notebook-clone/worker-io:ci .
	docker build -f infra/docker/Dockerfile.worker-ml.cpu -t notebook-clone/worker-ml:ci .
	docker build -f infra/docker/Dockerfile.web -t notebook-clone/web:ci .
