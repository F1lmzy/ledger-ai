# Ledger AI

Ledger AI helps legal teams check a financing agreement against the records for a transaction.
It produces a Word draft with tracked changes, links to the evidence, and a list of open issues.

For example, the agreement gives the buyer 90 days to close. The term sheet specifies 120 days.
Ledger AI can flag the difference and preserve the lawyer’s earlier edit.
The reviewer checks both passages and decides which deadline to use.

**A review draft is not a signature copy.** Approval of a change does not authorize distribution.

## Language model

The current live setup uses **DeepSeek V4.1 Flash (1214)** through OpenCode Go (`opencode_go/deepseek-v4.1-flash`).
Gemini Hydrogen or other leading multimodal models may interpret complex page layouts more accurately and respond faster.
The project has no comparative benchmark results to confirm these gains.

## Start the local application

Use a private Linux host with Docker Engine, Compose v2, Make, and Bash.
Install `uv` or Python 3.12 with `venv` and `pip`.
The first build needs internet access. No model API key is necessary for local review.
Without a scan service, Ledger AI can read only scans with a stored transcript.

**Use fictional records only.** The local user selector does not authenticate users.
The launcher can enable remote services if it finds credentials in the shell or `.env`.
Remove these credentials from the test environment before you upload files.

1. Run `make demo` from the repository root.
2. Keep the terminal open.
3. Open [Ledger AI](http://localhost:5173) when the web server starts.

Press **Ctrl+C** to stop the application. The next start uses the same data volumes.

## Deployment profiles

The API and worker read the same operator-controlled files at startup.
Set these paths in the shell or demo `.env` **before** starting the stack.
Compose mounts them read-only. Restart both services after changes.
Do not select a configuration file from an upload or store API keys in it.

| Variable | Local default | Purpose |
| --- | --- | --- |
| `LEDGER_RULES_PATH` | [financing.json](backend/config/financing.json) | Drafting slots, notes, evidence extraction and workbook columns |
| `LEDGER_PROVIDERS_PATH` | [providers.toml](backend/config/providers.toml) | Non-secret model and inference endpoint defaults |
| `STATIC_SOURCES_DIR` | [docs/static-sources](docs/static-sources/approved.json) | Optional approved PDF manifest and passive copies; use an empty directory to disable |

A rules file **replaces** the default profile. For a document type without financing
rules, start with `{"version":1,"documents":[],"slots":[],"notes":[]}`.
The first matching document selector supplies the patterns. Each pattern captures
the fact value in group 1. Slot rules run in order; a null key excludes a match.
Note rules use case-insensitive `all` and `any` phrases. Refer to
[the profile schema](backend/core/rules.py) and [the lease example](backend/tests/test_deployment_rules.py).
Profiles do not replace signature checks, source verification or counsel-only decisions.

Explicit model settings and OCR environment overrides take precedence over provider defaults.
For private OCR, use `DURABLE_OCR_PRIVATE_HOST` and `DURABLE_OCR_PRIVATE_PATH`;
use `DURABLE_OCR_PRIVATE_CROSSCHECK_HOST` and `DURABLE_OCR_PRIVATE_CROSSCHECK_PATH`
for a separate private cross-check endpoint. Remote host overrides do not apply in private mode.
Use only trusted endpoints: they receive document data and provider credentials.

## Review an agreement

A **matter** contains the files, decisions, and versions for one transaction.

1. Select **Create matter**. Use **Add draft** to upload a Word agreement (DOCX).
2. Select **Add sources**. Upload the term sheet and supporting records (PDF, DOCX, or XLSX). Wait for the uploads to finish.
3. Select the agreement. Select **Full review**. Select **Run**. Check **Activity** for progress.
4. Open **Issues**. Follow a citation to the source passage or spreadsheet cell. Check scan text against the page image.
5. Check the version in **History**. Download the Word draft and the closing issues list.

Use **Audit only** to check records without changing the draft.
The review PDF shows the text as if you accepted the changes. It does not accept them in Word.

## System architecture

[![Ledger AI architecture: The drafting agent uses tools to check source records and propose changes. Independent checks precede human review.](docs/architecture.png)](docs/architecture.png)

[Open the full-size diagram](docs/architecture.png)

The drafting agent uses a language model to select tools and propose changes.
The application checks the evidence and document integrity. A reviewer decides which changes to approve.

The worker can continue after you close the browser. Reopen the matter to check the run.
The broker starts document jobs in containers without network access.

## Developer guides

| Task | Guide |
| --- | --- |
| Change the application | [Web interface](frontend/README.md) · [API](backend/api/README.md) · [Shared contracts](packages/contracts/) |
| Trace a proposed change | [Source evidence](backend/core/ingest/README.md) · [Word changes](backend/core/word/README.md) · [Excel and PDF](backend/core/conversion/README.md) |
| Test the application | [Engineering tests](evals/README.md) · [Drafting quality](evals/drafting/README.md) |
| Operate the services | [Observability](docs/observability-runbook.md) · [Staging](infra/cloudflare/README.md) |

## Review the results

[Architecture](docs/architecture.png) · [Demo video](docs/demo-video.mp4) · [Word redline](outputs/live/Helioform_SPA_Redlined.docx) · [Review PDF](outputs/live/Helioform_SPA.pdf) · [Open issues](outputs/live/Closing_Issues_List.md)

Run [`make eval-docker`](evals/README.md) with the supplied data room. [Saved offline results](evals/latest_results.json): 36 of 36 passed. These tests do not authorize signing.

## Design decisions

- **What I built:** Ledger AI drafts a Series A stock purchase agreement from Word, Excel and PDF files. It preserves prior edits and cites each change.
- **Scope:** I chose targeted edits over a full Office editor to preserve revisions, formulas and formatting.
- **What I cut:** The agent does not resolve conflicting terms. A lawyer must decide which term applies.
- **My feature:** The Deal Integrity Ledger compares sources before drafting. It flags conflicts that a single document cannot reveal.
- **Example:** The draft allows 90 days for additional closings. The term sheet allows 120. The ledger shows both sources.
- **Model:** I chose DeepSeek V4.1 Flash because I already had an API key for it. The model proposes edits. Code checks each quotation.

## Known failures and next steps

- **Scan checks:** DeepSeek reads cropped PNG images to check OCR results. The system flags mismatches for review. Both readings can contain the same error.
- The agent can quote a clause correctly but misinterpret it. Next, ask independent lawyers to assess drafts of unfamiliar agreements.
- PDF-to-Word conversion can change the layout. Next, compare rendered pages and flag differences in tables and numbering.
