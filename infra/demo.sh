#!/usr/bin/env bash
# Run from the repository root. The broker alone can start disposable Docker jobs.
set -eu
umask 077
export COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME:-ledger-pearson}
export COMPOSE_DISABLE_ENV_FILE=1
if [ -f .env ]; then
    for key in STATIC_SOURCES_DIR LEDGER_RULES_PATH LEDGER_PROVIDERS_PATH NVIDIA_NIM_API_KEY LLM_API_BASE \
        DURABLE_OCR_PRIVATE_HOST DURABLE_OCR_PRIVATE_PATH DURABLE_OCR_PRIVATE_KEY \
        DURABLE_OCR_PRIVATE_REVISION DURABLE_OCR_PRIVATE_MICROS_PER_TOKEN \
        DURABLE_OCR_PRIVATE_CROSSCHECK_HOST DURABLE_OCR_PRIVATE_CROSSCHECK_PATH \
        DEEPSEEK_API_KEY OPENAI_API_KEY ANTHROPIC_API_KEY GEMINI_API_KEY OPENCODE_GO_API_KEY OPENCODE_API_KEY ADVISORY_REMOTE_KEY ADVISORY_REMOTE_MICROS_PER_TOKEN LLM_MODEL EVAL_MODE OCR_BACKEND OCR_MODEL_ID OCR_HTTP_TIMEOUT RUNPOD_ENDPOINT_ID RUNPOD_API_KEY DURABLE_OCR_REMOTE_HOST DURABLE_OCR_REMOTE_PATH DURABLE_OCR_REMOTE_REVISION DURABLE_OCR_REMOTE_KEY DURABLE_OCR_REMOTE_MICROS_PER_TOKEN DURABLE_OCR_HTTP_TIMEOUT DURABLE_OCR_CALL_TIMEOUT DURABLE_OCR_CROSSCHECK_HOST DURABLE_OCR_CROSSCHECK_PATH DURABLE_OCR_CROSSCHECK_MODEL DURABLE_OCR_CROSSCHECK_REVISION DURABLE_OCR_CROSSCHECK_KEY CROSSCHECK_CONCURRENCY; do
        val=$(grep -E "^${key}=" .env | tail -n 1 | cut -d= -f2- || true)
        if [ -n "$val" ] && [ -z "${!key:-}" ]; then
            export "$key=$val"
        fi
    done
fi
runtime=$(mktemp -d /tmp/ledger-demo.XXXXXXXX)
export PROCESSOR_DIR="$runtime/jobs"
mkdir "$PROCESSOR_DIR"
unset PROCESSOR_BIND
broker=
started=no

cleanup() {
    if [ "$started" = yes ]; then
        docker compose --profile ui down || echo 'Check docker compose ps before restarting.' >&2
    fi
    if [ -n "$broker" ]; then
        kill "$broker" 2>/dev/null || true
        wait "$broker" 2>/dev/null || true
    fi
    rm -rf -- "$runtime"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

if [ -n "$(docker compose --profile ui ps -q)" ]; then
    echo "Compose project $COMPOSE_PROJECT_NAME is already running. Stop it before starting a new broker." >&2
    exit 1
fi

python="$runtime/venv/bin/python"
deps=('httpx>=0.27,<0.30' 'pydantic>=2.9,<3')
if command -v uv >/dev/null; then
    uv venv --python 3.12 "$runtime/venv"
    uv pip install --python "$python" "${deps[@]}"
else
    python3 -m venv "$runtime/venv"
    "$python" -m pip install -q "${deps[@]}"
fi
docker build -f backend/Dockerfile --iidfile "$runtime/image" .
PROCESSOR_IMAGE=$(docker image inspect -f '{{.Id}}' "$(<"$runtime/image")")
export PROCESSOR_IMAGE
"$python" -m backend.broker &
broker=$!
for _ in {1..100}; do
    kill -0 "$broker"
    if [ -S "$PROCESSOR_DIR/processor.sock" ]; then break; fi
    sleep 0.1
done
test -S "$PROCESSOR_DIR/processor.sock"

started=yes
docker compose --profile ui up --build -d
# A stale socket can exist even when no broker is listening.
docker compose exec -T api python -m backend.probe >/dev/null || {
    echo "Document isolation failed. Check the broker and PROCESSOR_DIR before uploading." >&2
    exit 1
}
if [ -n "${DEEPSEEK_API_KEY:-${ADVISORY_REMOTE_KEY:-${OPENCODE_GO_API_KEY:-${OPENCODE_API_KEY:-}}}}" ]; then
    docker compose exec -T postgres psql -U ledger -c "UPDATE organizations SET provider='remote', policy_revision=nextval('policy_revisions') WHERE org='Alder';" >/dev/null
fi
if [ -n "${RUNPOD_ENDPOINT_ID:-}" ] && [ -n "${RUNPOD_API_KEY:-}" ]; then
    docker compose exec -T postgres psql -U ledger -c "UPDATE organizations SET ocr_provider='remote', policy_revision=nextval('policy_revisions') WHERE org='Alder';" >/dev/null
elif [ -n "${DURABLE_OCR_REMOTE_HOST:-}" ] && [ -n "${DURABLE_OCR_REMOTE_KEY:-}" ]; then
    docker compose exec -T postgres psql -U ledger -c "UPDATE organizations SET ocr_provider='remote', policy_revision=nextval('policy_revisions') WHERE org='Alder';" >/dev/null
fi
echo "Open http://localhost:${UI_PORT:-5173} after the frontend install. Keep this terminal open. Ctrl+C stops the demo and keeps matter volumes."
wait "$broker"
