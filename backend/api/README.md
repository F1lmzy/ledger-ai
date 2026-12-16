# Ledger API

The [local application](../../README.md) uses [the workflow server](../workflows/server.py).
It connects the FastAPI routes to PostgreSQL, file storage, and Temporal.
The [worker](../workflows/worker.py) runs drafting activities separately from HTTP requests.

## Start the integrated API

Run `make demo` from the repository root. Wait for the services to start.

```sh
curl -fsS http://localhost:8000/_health
```

The launcher starts the host broker. Do not use `make up` alone for isolated document jobs.
For a separate broker, follow the [processor setup](../../docs/processor.md).

## Trace a request

Use the [shared contracts](../../packages/contracts/) for request fields.
Replace `{mid}` with the matter ID and `{rid}` with the run ID.

1. Send `POST /api/matters` to create a matter.
2. Request an upload address with `POST /api/matters/{mid}/upload-url`. Send the bytes with `PUT` and the specified headers.
3. Register the file with `POST /api/matters/{mid}/documents`. Supply the issued URI, role, byte count, and SHA-256 digest.
4. Wait for indexing. Send `POST /api/matters/{mid}/runs` with `target_document_id`. Use `"mode": "audit_only"` for a check without edits.
5. Read `GET /api/runs/{rid}/events`. Send the last event ID in `Last-Event-ID` when you reconnect.

Closing a conflict does not select a value. Record the decision explicitly.
A save from the editor creates a review version. It does not replace the current approved text automatically.

## Run the preview for API development

Use Python 3.12 and a separate virtual environment. Stop the integrated API first.
Run these commands from the repository root:

```sh
uv venv --python 3.12
uv pip install -r backend/requirements.txt pytest pytest-asyncio reportlab
.venv/bin/python -m pytest -q backend/api/tests packages/contracts/tests
.venv/bin/python -m uvicorn backend.api:app --host 127.0.0.1
```

Open [the API schema](http://127.0.0.1:8000/docs).
The preview keeps state in memory and has no authentication. A restart removes the state.
Use only trusted test files. The preview cannot replace the worker, office applications, or scan service.

## Connect a service

Use `create_app(Services(...), state=...)` for integration tests. An explicit state supplies its own services.
The preview returns HTTP 503 for unavailable operations.

- **Storage:** Check the upload key before you read the bytes. Keep the original file and each new version separately.
- **Indexing:** Return an `IndexedDocument` with source locations, claims, and review information. Include the input cells for calculated values.
- **Drafting:** Create one agent per run. Check citations and permissions before publication. Reject changes if the inputs no longer match.
- **Editor:** Check the signed callback. Limit the download size and disable redirects. Retain the conversion report with the export.

Refer to [workflow recovery](../../docs/phase-2.md) and [access controls](../../docs/phase-3.md).
