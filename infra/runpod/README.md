# Remote scan recognition with RunPod

The local application can replay stored scan transcripts without a remote service.
Use RunPod for optical character recognition (OCR) of new page images.

**Obtain permission before you send page images to a remote service.**
The provider can charge for processing. Keep API keys out of version control and logs.

## Configure the service

1. Review the [worker image](Dockerfile). It permits remote model code.
2. Build the image. Publish it to a registry that the service can access.
3. Create a serverless vLLM endpoint with that image. Start with a GPU that has 24 GB of memory.
4. Record the endpoint ID and API key in a private location.

The image selects `ibm-granite/granite-docling-v2-2b`, `bfloat16`, and a context limit of 16,384 tokens.
Keep the structural and location tokens in the output. The [OCR client](../../backend/core/ingest/ocr.py) uses them to locate text.

## Connect the local application

Add these settings to the private `.env` file in the repository root. Replace the example values.

```dotenv
RUNPOD_ENDPOINT_ID=your-endpoint-id
RUNPOD_API_KEY=your-api-key
OCR_MODEL_ID=ibm-granite/granite-docling-v2-2b
```

Restart `make demo`. The launcher can enable remote OCR for the local organization when both credentials exist.
Use a fictional scan first. Compare the extracted text with the image in [scan review](../../docs/scan-review.md).

## Run a separate live evaluation

For the standalone OCR client, set `OCR_BACKEND=vllm` in the shell.
Supply the endpoint ID and key or use `OCR_VLLM_BASE_URL` and `OCR_API_KEY`.
The [live engineering tests](../../evals/README.md) also require a language model.
Do not use the full live suite to test only the OCR connection.
