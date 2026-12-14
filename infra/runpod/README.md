# RunPod Serverless OCR (`ibm-granite/granite-docling-v2-2b`)

Deploy `ibm-granite/granite-docling-v2-2b` on a single 24 GB GPU (RTX 4090 / L4 / A10G) via RunPod Serverless vLLM.

## 1. Create the RunPod Serverless Endpoint

1. Build and push [Dockerfile](Dockerfile), or select `runpod/worker-v1-vllm` in the RunPod Console with:
   - `MODEL_NAME=ibm-granite/granite-docling-v2-2b`
   - `DTYPE=bfloat16`
   - `MAX_MODEL_LEN=16384`
   - `TRUST_REMOTE_CODE=true`
   - GPU: 24 GB VRAM (RTX 4090 / L4 / A10G), idle timeout `60s`, active workers `0` (scale to zero).
2. Copy the Endpoint ID (`<RUNPOD_ENDPOINT_ID>`) and your RunPod API Key (`<RUNPOD_API_KEY>`).

## 2. Configure `.env`

```dotenv
OCR_BACKEND=vllm
RUNPOD_ENDPOINT_ID=<your-endpoint-id>
RUNPOD_API_KEY=<your-runpod-api-key>
# Or explicitly:
# OCR_VLLM_BASE_URL=https://api.runpod.ai/v2/<your-endpoint-id>/openai/v1
# OCR_API_KEY=<your-runpod-api-key>
```

`backend/core/ingest/ocr.py` automatically sends `temperature=0.0` and `skip_special_tokens=False` to preserve DocLang tags and $512 \times 512$ location tokens.

## 3. Verify Live OCR + Live Kimi K3.1 Pro

```bash
make eval-live
```
