COMPOSE ?= docker compose
# macOS engines run inside a Linux VM: the processor broker has to run as a
# container and publish its socket through the named jobs volume.
ifeq ($(shell uname -s),Darwin)
COMPOSE_FILE ?= docker-compose.yml:docker-compose.darwin.yml
export COMPOSE_FILE
endif
CF = infra/cloudflare
PYTHON ?= .venv/bin/python
EVAL_APP ?= backend.app
TEST_DATABASE_URL ?= postgresql://ledger:ledger@localhost:$(or $(PG_PORT),5432)/ledger_infra_test
UI = $(if $(wildcard frontend/package.json),--profile ui)

.PHONY: up down doctor draft test-infra eval eval-live eval-docker check-cf deploy-cf

.PHONY: demo
demo:
	bash infra/demo.sh

up:
	$(COMPOSE) $(UI) up --build -d

down:
	$(COMPOSE) --profile ui down

doctor:
	$(COMPOSE) config -q
	$(COMPOSE) ps
	$(COMPOSE) exec -T postgres pg_isready -U ledger
	$(COMPOSE) exec -T temporal temporal operator cluster health
	curl -fsS http://localhost:8000/_health
	curl -fsS http://localhost:$(or $(OFFICE_PORT),8082)/healthcheck | grep true

draft:
	@test -n "$(MATTER_ID)" -a -n "$(DOCUMENT_ID)" || (echo 'Set MATTER_ID and DOCUMENT_ID'; exit 1)
	curl --fail-with-body -H 'Content-Type: application/json' -d '{"target_document_id":"$(DOCUMENT_ID)"}' http://localhost:8000/api/matters/$(MATTER_ID)/runs

test-infra:
	$(COMPOSE) up -d --wait postgres temporal
	$(COMPOSE) exec -T postgres psql -U ledger -Atc "select datname from pg_database" | grep -qx ledger_infra_test || $(COMPOSE) exec -T postgres createdb -U ledger ledger_infra_test
	$(COMPOSE) run --rm -e PGDATABASE=ledger_infra_test migrate
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) $(PYTHON) -m pytest -q backend/workflows/tests packages/contracts/tests

eval eval-live:
	@test -f evals/runner.py || (echo 'Blocked: evals/runner.py is not present; use make test-infra for Agent 1'; exit 1)
	DATA_ROOM="$$(bash infra/resolve_data_room.sh)" && DATA_ROOM_DIR="$$DATA_ROOM" EVAL_APP=$(EVAL_APP) $(PYTHON) -m evals.runner $(if $(filter eval-live,$@),--live)

eval-docker:
	DATA_ROOM="$$(bash infra/resolve_data_room.sh)" && \
	$(COMPOSE) build api && \
	$(COMPOSE) up -d --wait postgres temporal && \
	($(COMPOSE) exec -T postgres psql -U ledger -Atc "select datname from pg_database" | grep -qx ledger_infra_test || $(COMPOSE) exec -T postgres createdb -U ledger ledger_infra_test) && \
	$(COMPOSE) run --rm -e PGDATABASE=ledger_infra_test migrate && \
	$(COMPOSE) run --rm --no-deps -v "$$(pwd -P)/evals:/app/evals" -v "$$DATA_ROOM:/app/data-room:ro" -e "DATA_ROOM_DIR=/app/data-room" -e TEST_DATABASE_URL=postgresql://ledger:ledger@postgres:5432/ledger_infra_test -e TEMPORAL_ADDRESS=temporal:7233 -e EVAL_APP=$(EVAL_APP) -e USE_DURABLE_WORKFLOWS=0 api sh -ec "pip install -q --no-cache-dir pytest pytest-asyncio reportlab && python -m evals.runner && (chown $$(id -u):$$(id -g) /app/evals/latest_results.json 2>/dev/null || true)"

benchmark benchmark-live:
	DATA_ROOM="$$(bash infra/resolve_data_room.sh)" && \
	$(COMPOSE) build api && \
	mkdir -p outputs && \
	$(COMPOSE) run --rm --no-deps $(if $(filter benchmark-live,$@),--env-from-file .env -e OCR_HTTP_TIMEOUT=$(or $(OCR_HTTP_TIMEOUT),600)) -e USE_DURABLE_WORKFLOWS=0 -e BLOB_ROOT= -e OCR_LIVE_PAGE_BUDGET="$(OCR_LIVE_PAGE_BUDGET)" -e EVAL_MODE=$(if $(filter benchmark-live,$@),live,offline) -e "DATA_ROOM_DIR=/app/data-room" -v "$$(pwd -P)/evals:/app/evals:ro" -v "$$(pwd -P)/outputs:/app/outputs" -v "$$DATA_ROOM:/app/data-room:ro" api sh -ec "python -m evals.benchmark && (chown -R $$(id -u):$$(id -g) /app/outputs 2>/dev/null || true)"

RECOVERY_ENV = $(foreach file,$(wildcard .env .env.recovery.local),--env-file $(file))
RECOVERY_PROJECT ?= ledger-recovery
RECOVERY_DIR ?= outputs/reliability
RECOVERY_COMPOSE = PG_PORT=$(or $(PG_PORT),15432) API_PORT=$(or $(API_PORT),18000) TEMPORAL_PORT=$(or $(TEMPORAL_PORT),17233) TEMPORAL_UI_PORT=$(or $(TEMPORAL_UI_PORT),18233) OFFICE_PORT=$(or $(OFFICE_PORT),18082) RECOVERY_TEST=1 $(COMPOSE) $(RECOVERY_ENV) -p $(RECOVERY_PROJECT)
.PHONY: migrate benchmark-recovery test-concurrency eval-reliability test-editor test-dispatch test-lifecycle recovery-editor-config

recovery-editor-config:
	$(RECOVERY_COMPOSE) up -d --no-deps api

migrate:
	$(COMPOSE) run --rm migrate

benchmark-recovery:
	$(PYTHON) -m evals.recovery

test-concurrency:
	$(RECOVERY_COMPOSE) up -d --build api peer
	$(PYTHON) -m evals.concurrency

test-dispatch:
	$(RECOVERY_COMPOSE) up -d --build api worker
	$(PYTHON) -m evals.dispatch

test-lifecycle:
	$(RECOVERY_COMPOSE) up -d --build api worker
	mkdir -p $(RECOVERY_DIR)
	$(RECOVERY_COMPOSE) run --rm --no-deps -v "$$(pwd -P)/evals:/app/evals:ro" api python -m evals.lifecycle > $(RECOVERY_DIR)/Lifecycle_Report.json

test-editor:
	DATA_ROOM="$$(bash infra/resolve_data_room.sh)" && \
	$(RECOVERY_COMPOSE) up -d --build api onlyoffice && \
	(cd frontend && DATA_ROOM_DIR="$$DATA_ROOM" API_PROXY=http://127.0.0.1:$(or $(API_PORT),18000) NATIVE_EDITOR=1 npx playwright test tests/native.spec.ts)

eval-reliability:
	$(MAKE) benchmark-recovery
	$(MAKE) test-concurrency
	$(MAKE) test-lifecycle
	$(MAKE) test-dispatch
	$(MAKE) test-editor

.PHONY: processor-image processor-broker
processor-image:
	docker build -t ledger-processor:6a -f backend/Dockerfile .

processor-broker:
	@test -n "$(PROCESSOR_DIR)" || (echo 'Export PROCESSOR_DIR to a private runtime directory'; exit 1)
	$(PYTHON) -m backend.broker

.PHONY: inventory-cf candidate-preflight candidate-deploy
inventory-cf:
	$(PYTHON) -m evals.inventory "$$SERVING_ENV"

.PHONY: candidate-migrate candidate-verify candidate-rollback
candidate-rollback:
	$(PYTHON) -m evals.candidate rollback

candidate-migrate:
	$(PYTHON) -m evals.candidate migrate

candidate-verify:
	$(PYTHON) -m evals.candidate verify

candidate-deploy: check-cf
	$(PYTHON) -m evals.candidate deploy

candidate-preflight:
	$(PYTHON) -m evals.candidate preflight

.PHONY: editor-review editor-preflight editor-migrate editor-deploy
editor-review editor-preflight editor-migrate editor-deploy:
	$(PYTHON) -m evals.editor_release $(@:editor-%=%)

.PHONY: test-phase3 preflight-cf verify-cf rollback-cf
test-phase3:
	$(PYTHON) -m evals.phase3

.PHONY: test-recovery6b demo-7a-local demo-7a-candidate certify-7b
test-recovery6b:
	$(PYTHON) -m pytest -q backend/tests/test_recovery.py evals/test_recovery_pg.py
	$(PYTHON) -m evals.recovery6b

demo-7a-local:
	$(PYTHON) -m evals.observability_demo --mode local

demo-7a-candidate:
	$(PYTHON) -m evals.observability_demo --mode candidate --target "$$CANDIDATE_URL" --confirm "$$CONFIRM_CANDIDATE_URL" --serving-env "$$SERVING_ENV"

certify-7b:
	$(PYTHON) -m pytest -q evals/certify
	$(PYTHON) -m evals.certify.decision --bundle "$$CERTIFY_BUNDLE" $(if $(CERTIFY_OUT),--out "$(CERTIFY_OUT)")

.PHONY: check-ingestion
check-ingestion:
	DATA_ROOM="$$(bash infra/resolve_data_room.sh)" && \
	(cd frontend && npm run build && DATA_ROOM_DIR="$$DATA_ROOM" WORKBENCH_URL= REAL_API= npx --no-install playwright test tests/ingestion.spec.ts tests/workbench.spec.ts)
	cd $(CF) && npx --no-install tsc && node --experimental-strip-types --test src/*.test.mjs
	TEST_INGESTION_PG=1 TEST_INGESTION_DRY_RUN=1 $(PYTHON) -m pytest -q \
		backend/tests/test_parallel_storage.py evals/test_ingestion_pg.py evals/test_cf_candidate.py evals/test_editor_release.py

check-cf:
	cd frontend && npm run build
	cd $(CF) && npm ci --no-audit && npx tsc && npx wrangler deploy --dry-run

# The former unqualified targets wrote to the serving Worker. No promotion alias.
preflight-cf: candidate-preflight
verify-cf: candidate-verify

deploy-cf rollback-cf:
	@echo 'Disabled: use candidate-deploy or candidate-rollback with a verified private manifest.'
	@exit 1
