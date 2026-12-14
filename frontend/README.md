# Ledger workbench

Use Node 22.22+ and npm. From this directory:
```sh
npm ci
npm run dev
# Production assets in dist/
npm run build
```

Vite proxies /api to localhost:8000 (api:8000 inside Docker). Override with
API_PROXY. In production serve /api from the same origin as the UI. Use HTTPS
or localhost for Web Crypto. Presigned object storage must allow browser PUT
and GET from that origin. Treat the configured document server as trusted:
the workbench loads its editor script.

1. Create a matter. Bookmark the matter URL to reopen it.
2. Add a DOCX/XLSX draft and source files. Choose Audit only on the preview API.
3. Select a reference in review or Deal integrity to inspect its evidence.
   When metadata lacks a version ID the workbench searches current inventory
   heads. Historical versions need an explicit metadata_json.version_id.
4. **Edit in ONLYOFFICE** opens a draft. **View in ONLYOFFICE** opens sources and exports read-only. Branch saves are
   not canonical HEAD changes. Back to review returns to structured text.
   ONLYOFFICE Docs CE is AGPL-3.0. Review commercial licensing for enterprise use.

## Tests
```sh
npx playwright install chromium
npm test
# Optional: also exercise the local preview API (creates a matter and uploads the benchmark draft)
REAL_API=1 npm test
```

The default browser test intercepts REST, SSE and the editor script. It renders
the supplied PDF with real PDF.js and checks a highlighted pixel. The optional
test requires the Agent 5 API. Neither test requires paid model calls.
