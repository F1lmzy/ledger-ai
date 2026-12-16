# Document jobs: durable boundary inventory

Baseline dev 26857a5. Follow both the API and workflow worker; database
authorization, blob IO, provider calls, evidence gates and publication stay outside.

| Path | Baseline byte consumer | Destination |
|---|---|---|
| Upload, reindex, native callback, published versions | isolated_ingest child (app.make_ingest includes Word projection and workbook staging) | index |
| Scan selection, replay, live OCR | raster child; trusted service forwards bounded PNGs and receives transcripts | render, index |
| Word layout, batch and oracle | Pipeline/Plan worker; collaboration.patch API | layout, compile, verify |
| Selected proposals, Exhibit A, comment links | selection and financing.queue in API/worker | isolated compilation and verification |
| Branch comparison/reconciliation | collaboration.compare API, then patch | compare, compile |
| Excel pre-stage and ranges | Pipeline worker | stage (typed range index) |
| Excel snapshot, proposal and evidence preconditions | api.workbook and agent.workbook in API/worker | workbook inspection |
| Excel mutation | workbook child; verify_package and lineage in parent | workbook, separate verification |
| Conversion, approved clean PDF | convert/distribution children; API stores bytes | pdf, docx, distribution |
| Browser PDF preview and originals | browser receives stored bytes | enforce policy before release |

Native editor and model gateway are separate trust domains. Non-durable benchmark
engines and offline evaluation utilities use direct library calls, not this boundary.

## Linux quick start

Use a private Linux Docker host with cgroup v2, seccomp, tmpfs, Python 3.12
and the API dependencies. Never mount Docker's socket in the API or worker.
In the checkout with a fresh venv:

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt pytest pytest-asyncio reportlab
make processor-image
PROCESSOR_CANARY=synthetic .venv/bin/python -m backend.probe
.venv/bin/python -m pytest -q backend/api/tests/test_boundaries.py backend/api/tests/test_*jobs.py
make test-phase3
```

For Compose, run the fixed-command host broker as a trusted Docker operator.
Keep its directory private. Use a separate directory per project. The API and
worker get a read-only bind of this directory, **not** container engine access.

```sh
export PROCESSOR_DIR="$(mktemp -d)"
export PROCESSOR_IMAGE="$(docker image inspect -f '{{.Id}}' ledger-processor:6a)"
.venv/bin/python -m backend.broker &
broker=$!
make up
docker compose exec -T api python -m backend.probe
# After stopping this stack: kill "$broker"
```

Build the image from the same revision as the clients. Restart the broker
after changing the image. Without PROCESSOR_SOCKET a host-only client uses the
Docker CLI directly. With it there is no fallback, including on socket failure.
No image pulls at job time. The launcher and Docker daemon are trusted. A
disposable container shares the host kernel, not the host filesystem. Use a
dedicated VM for hostile inputs. Supervise the broker and reap orphaned
ledger-job-* containers after daemon or launcher loss. Use quota-backed temporary
storage on the broker host; its per-request files are not the child tmpfs.

## Contract for 4C–4E

Use backend.processing.request(action, doc, data, operation, candidate) inside
trusted adapters; do not send a database, gateway, filename path or token.
backend.job.Job pins a random nonce, matter, document, version, action,
expected kind and each input SHA-256. The original document hash does not
change on edit. Receipt binds the complete returned file set. This detects
mix-ups, not a malicious producer signing its own output. Always validate the
action-specific schema. Word verification derives the expected projection in
the parent, then checks revisions, untouched parts and comments in a new job.
Excel rechecks package invariants and Decimal lineage in a new job. Authorization,
citation decisions and conditional head changes stay outside both jobs.

## Enforced limits

- Two slots per broker, one private container per job, no host mounts, no
  capabilities, UID 65534, read-only root, fresh 1,200 MiB /tmp. Network none,
  private IPC/PID namespaces and seccomp denying non-Unix sockets. UNO uses
  a unique local pipe and profile. The image must contain no secrets.
- 3 GiB memory and 64 tasks per cgroup, one CPU quota, 240 s wall. Each process:
  3 GiB address space, 180 CPU seconds, 256 descriptors, no core, 512 MiB/file.
- 100 MiB per input, 320 MiB request payload, 512 MiB aggregate response,
  at most 4,096 output frames. Per OOXML package: 256 MiB expanded, 4,096
  members, 64 MiB per member and expansion-ratio checks. OCR raster response:
  64 MiB, 256 pages. PDF graph traversal: 500,000 visits. These are not global
  host quotas or a decoded byte counter for PDF streams.

## PDF policy

The same passive subset applies before indexing, rasterization, conversion,
browser and editor source access, original download and generated PDF release.
PDF.js paints a canvas, not interactive forms. Preserve the exact original
and its hash; never launch a handler. Accept ordinary HTTP(S)/mailto links,
local destinations and passive AcroForm fields. An external reader can still
follow links. Reject encrypted files, scripts, additional/open actions, XFA,
submissions, attachments, external streams and unsupported active media.
An active form is **not** a passive exhibit. Unknown active uploads still
return HTTP 422 and require a separate static copy; never silently rewrite the
signed original. Set `STATIC_SOURCES_DIR` to a trusted directory containing
`approved.json` and its pre-vetted passive copies. The manifest maps original
SHA-256 values to approved files and their expected hashes and sizes. Local
development defaults to [docs/static-sources](static-sources/approved.json).
Compose mounts this directory read-only; the image contains no customer PDFs.
A missing manifest disables substitution. The service selects
that copy automatically, retains the original bytes and hash as evidence, and
records the substitution in version metadata and the document audit note.
This is a parser policy, not proof of identical behavior in every third-party
PDF viewer.

## Cloudflare-native processor mode

To host the entire application on Cloudflare without an external Linux Docker VM, bind `PROCESSOR_CONTAINER` (`LedgerProcessorContainer` in `infra/cloudflare/src/index.ts`) and supply a distinct 32+ character `PROCESSOR_TOKEN` secret.

- Each job invokes `POST /_internal/process/{uuid}` with `Authorization: Bearer $PROCESSOR_TOKEN`, spawns a fresh internet-disabled (`enableInternet = false`), secret-free `LedgerProcessorContainer` microVM running `python -m backend.processor_http` on port `8001`, and destroys the microVM when the response stream finishes or cancels.
- Inside the microVM, `backend.processor_http` drops privileges to UID/GID `65534` and spawns one `python -m backend.processor` child per job with scrubbed env, `RLIMIT_AS=3 GiB`, `RLIMIT_CPU=180 s`, `RLIMIT_FSIZE=512 MiB`, `RLIMIT_NOFILE=256`, `RLIMIT_CORE=0`, and `libseccomp` denying non-Unix sockets.
- `backend.capabilities.limits()` verifies non-root UID, absent `/var/run/docker.sock`, `seccomp` IP denial, and zero leaked secrets under `PROCESSOR_RUNTIME=cloudflare`. Memory/CPU sizing is governed by the Cloudflare container `instance_type` (`standard-2`) plus child `RLIMIT_AS`, rather than Docker CLI `--tmpfs`/`--pids-limit` flags.

## Capability handoff to 6C

Local: overlapping Linux OCI probe passed with the above cgroup limits.
Without a broker, an isolated local API image returned 503 (negative control).
Staging: **unverified and unavailable**. No Cloudflare execution was performed.
Do not infer support from Linux or expose a Docker API to the edge. Supply a
private, authenticated equivalent job runner with these controls first.

Run this **inside each deployed API/worker runtime**, using its actual launcher,
not on the machine running the deployment CLI:

```sh
PROCESSOR_CANARY=synthetic python -m backend.probe
```

Record revision, image digest, platform, exit status and both JSON rows.
Require overlapping start/end intervals, CPU <= 1, tasks <= 64, memory <=
3221225472 and tmp <= 1258291200. The probe checks sibling and parent markers,
storage and credential visibility, IP denial and UNO import. Also run the
synthetic recovery and cancellation tests on the runner. Durable /_health
caches success for five minutes; worker startup requires the same challenge.
Failure must keep traffic fenced. Never send the private room to this probe.
