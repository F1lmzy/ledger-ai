# RunPod Serverless vLLM worker for ibm-granite/granite-docling-v2-2b
# Uses RunPod's OpenAI-compatible vLLM serverless handler so ledger-ai calls:
#   POST https://api.runpod.ai/v2/<RUNPOD_ENDPOINT_ID>/openai/v1/chat/completions
# with skip_special_tokens=False (mandatory for DocLang structural + 512x512 location tokens).

FROM runpod/worker-v1-vllm:v2.11.3-cuda12.4.1

# Ensure transformers>=5.23.0 for granite-docling-v2-2b --model-impl transformers support
RUN pip install --no-cache-dir --upgrade "transformers>=5.23.0"

ENV MODEL_NAME="ibm-granite/granite-docling-v2-2b" \
    MAX_MODEL_LEN="16384" \
    DTYPE="bfloat16" \
    GPU_MEMORY_UTILIZATION="0.90" \
    TRUST_REMOTE_CODE="true" \
    RAW_OPENAI_OUTPUT="1" \
    VLLM_EXTRA_ARGS="--model-impl transformers --speculative-config {\"method\":\"mtp\",\"num_speculative_tokens\":3}"
