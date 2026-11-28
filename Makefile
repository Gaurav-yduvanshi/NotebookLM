.PHONY: help up up-cpu up-gpu up-observability down-observability build build-cpu build-gpu down logs ps test eval redteam security-test observability-test smoke-test smoke-live latency-bench release-check verify-containers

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
	@echo "  make smoke-test       - Run Day 25 offline smoke and latency-bench pytest suites"
	@echo "  make smoke-live       - Run Day 25 8-stage end-to-end smoke test against live stack"
	@echo "  make latency-bench    - Run Day 25 live latency SLA benchmark (retrieval < 400ms, TTFT < 2.0s)"
	@echo "  make release-check    - Run full offline pre-release quality, eval, security, and smoke gates"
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

smoke-test:
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m pytest eval/tests/test_smoke.py eval/tests/test_latency_bench.py -v

smoke-live:
	$(PYTHON_BIN) -m eval.smoke_test --mode live

latency-bench:
	$(PYTHON_BIN) -m eval.latency_bench --backend live-api --queries 8 --warmup 1 --max-p95-retrieval-ms 400 --max-p95-ttft-ms 2000

release-check:
	FAST_EMBEDDING_FALLBACK=1 LLM_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b $(PYTHON_BIN) -m pytest worker/tests apps/api/tests eval/tests -m "not integration" -q
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m eval.validate_dataset
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m eval.run_eval --show-failures
	FAST_EMBEDDING_FALLBACK=1 $(PYTHON_BIN) -m eval.red_team --show-cases

verify-containers:
	docker compose --profile observability config -q
	POSTGRES_PASSWORD=ci MINIO_ROOT_USER=ci MINIO_ROOT_PASSWORD=ci JWT_SECRET_KEY=ci-secret docker compose -f docker-compose.prod.yml config -q
	docker build -f infra/docker/Dockerfile.api -t notebook-clone/api:ci .
	docker build -f infra/docker/Dockerfile.worker-io -t notebook-clone/worker-io:ci .
	docker build -f infra/docker/Dockerfile.worker-ml.cpu -t notebook-clone/worker-ml:ci .
	docker build -f infra/docker/Dockerfile.web -t notebook-clone/web:ci .
