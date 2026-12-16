# Makefile

.PHONY: up down build rebuild logs test tests requirements demo monitoring rag-up local-llm-up ingest eval eval-live eval-hybrid eval-review eval-local-llm

# Commit of the inspected checkout, recorded in review reports.
export SUT_REVISION ?= $(shell git rev-parse HEAD 2>/dev/null)

.DEFAULT_GOAL := up

define show_urls
	@printf '%s\n' '' \
		'✅ Services started. Available URLs:' \
		'   Streamlit:        http://localhost:8501' \
		'   Assistant API:    http://localhost:8000/docs' \
		'   Authentication:   http://localhost:8001/docs' \
		'   LiteLLM:          http://localhost:4000' \
		'   Meilisearch:      http://localhost:7700 (only after make rag-up)' \
		'   Prometheus:       http://localhost:9090 (optional; start with make monitoring)' \
		'   LiteLLM and Meilisearch listen on localhost only.' \
		'   TEI and Redis are available only inside the Docker network.'
endef

help:
	@printf '%s\n' \
		'🚕 QA Assistant commands:' \
		'   make up            Start services and show URLs' \
		'   make rag-up        Start Meilisearch and the embedding server (RAG profile)' \
		'   make local-llm-up  Start the optional local Qwen model server' \
		'   make eval-hybrid   Compare lexical and TEI hybrid retrieval on the dev set' \
		'   make eval-local-llm  Evaluate the local Qwen model on a dev ticket' \
		'   make down          Stop services (keep volumes)' \
		'   make build         Build service images' \
		'   make rebuild       Stop, build, and start services' \
		'   make logs          Follow service logs' \
		'   make tests         Build and run tests' \
		'   make requirements  Regenerate service requirements'

up:
	@echo "🚀 Starting QA Assistant services..."
	docker compose up -d auth assistant streamlit
	$(show_urls)

# Optional retrieval stack: Meilisearch, its index setup and the TEI embedding server.
# The first start downloads the embedding model.
rag-up:
	docker compose --profile rag up -d meilisearch meili-init tei-embeddings

# Optional CPU model server; the first start downloads the quantized weights.
local-llm-up:
	docker compose --profile local-llm up -d local-llm

# Index the specification, the user stories and the existing tests (idempotent).
# Runs on the host against the published Meilisearch port; needs make rag-up first.
ingest:
	MEILI_URL=$${MEILI_URL_HOST:-http://localhost:7700} uv run python -m backend.api.assistant_api.rag.ingest

# Retrieval evaluation on the dev set (recall@k, MRR). eval is simulated (in memory);
# eval-live queries the Meilisearch index filled by make ingest.
eval:
	SUT_CHECKOUT_PATH=$${SUT_CHECKOUT_PATH:-..} uv run python -m backend.api.assistant_api.evaluation.retrieval

eval-live:
	MEILI_URL=$${MEILI_URL_HOST:-http://localhost:7700} SUT_CHECKOUT_PATH=$${SUT_CHECKOUT_PATH:-..} uv run python -m backend.api.assistant_api.evaluation.retrieval --live

# Evaluate against the live index and internal TEI without changing running services.
eval-hybrid:
	docker compose run --rm --no-deps -T \
		-v "$(CURDIR)/backend/api/assistant_api:/app/backend/api/assistant_api:ro" \
		-v "$(CURDIR)/backend/adapters:/app/backend/adapters:ro" \
		assistant python -m backend.api.assistant_api.evaluation.hybrid $(EVAL_HYBRID_ARGS)

# Compare live review context with the full specification using a local model.
eval-review:
	LANGSMITH_TRACING=false LANGSMITH_TRACING_V2=false LANGCHAIN_TRACING_V2=false MEILI_URL=$${MEILI_URL_HOST:-http://localhost:7700} SUT_CHECKOUT_PATH=$${SUT_CHECKOUT_PATH:-..} uv run python -m backend.api.assistant_api.evaluation.review $(EVAL_REVIEW_ARGS)

# Evaluate the Docker model directly, without LiteLLM callbacks or persistent reviews.
eval-local-llm:
	docker compose run --rm --no-deps -T \
		-e LANGSMITH_TRACING=false -e LANGSMITH_TRACING_V2=false -e LANGCHAIN_TRACING_V2=false \
		-e LANGSMITH_API_KEY= -e LANGCHAIN_API_KEY= \
		-v "$(CURDIR)/backend/api/assistant_api:/app/backend/api/assistant_api:ro" \
		-v "$(CURDIR)/backend/adapters:/app/backend/adapters:ro" \
		assistant python -m backend.api.assistant_api.evaluation.review \
		--base-url http://local-llm:8080/v1 --model qwen3.5-4b-q4 --timeout 600 $(EVAL_REVIEW_ARGS)

down:
	@echo "⏹️  Stopping QA Assistant services..."
	docker compose --profile monitoring --profile rag --profile local-llm down

build:
	@echo "🏗️  Building service images..."
	docker compose build

rebuild:
	@echo "🔄 Rebuilding QA Assistant services..."
	docker compose down
	docker compose build
	docker compose up -d
	$(show_urls)

logs:
	@echo "📄 Following service logs..."
	docker compose logs -f --tail=50

# Prometheus on http://localhost:9090, scraping the assistant API.
monitoring:
	docker compose --profile monitoring up -d prometheus
	@echo "Prometheus: http://localhost:9090"

# Simulated review of TX-101, TX-109 and TX-999; no service or model needed.
demo:
	uv run python -m backend.api.assistant_api.workflow.demo

tests:
	@echo "🧪 Running tests..."
	docker compose up -d --build auth assistant
	docker compose run --build --rm tests
	docker compose stop auth assistant

# Regenerate each service requirements.txt from pyproject.toml (uv.lock versions)
requirements:
	@echo "📦 Regenerating service requirements..."
	uv lock
	uv export --frozen --no-default-groups --group auth --no-hashes --no-emit-project -o backend/api/authentication_api/requirements.txt
	uv export --frozen --no-default-groups --group assistant --no-hashes --no-emit-project -o backend/api/assistant_api/requirements.txt
	uv export --frozen --no-default-groups --group streamlit --no-hashes --no-emit-project -o frontend/requirements.txt
