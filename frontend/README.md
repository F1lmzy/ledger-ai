# Ledger AI web interface

The React application displays a matter, its documents, and the evidence for each proposed change.
Use the [local application](../README.md) for a complete review.

## Run the interface separately

Use Node.js 22.22 or later and npm. Start the API on port 8000.
Use a free port for Vite if the local application already uses port 5173.

Run these commands in `frontend/`:

```sh
npm ci
npm run dev
```

Open the address that Vite prints. Vite sends `/api` requests to the local API.
Set `API_PROXY` to change the destination. The Docker service uses `http://api:8000`.

## Find the code

| Task | Files |
| --- | --- |
| Create a matter or start a run | [main.tsx](src/main.tsx), [api.ts](src/api.ts) |
| Check a source or workbook | [Source.tsx](src/Source.tsx), [SheetPreview.tsx](src/SheetPreview.tsx) |
| Inspect a document | [WordPages.tsx](src/WordPages.tsx), [PdfEditor.tsx](src/PdfEditor.tsx), [Editor.tsx](src/Editor.tsx) |
| Check changes and versions | [Queue.tsx](src/Queue.tsx), [History.tsx](src/History.tsx), [Approval.tsx](src/Approval.tsx) |

## Build and test

```sh
npm run build
npx playwright install chromium
npm test
```

The build checks TypeScript and writes assets to `dist/`.
The default browser tests use simulated services. A successful test does not verify a deployed editor.
Use `REAL_API=1 npm test` only with a disposable local API. The tests can create matters and upload files.

## Serve the application

Use HTTPS or localhost for Web Crypto. Serve the interface and `/api` from the same origin.
Permit browser `PUT` and `GET` requests from that origin for direct file transfers.
Use only a trusted document server. The browser runs its editor script.
Refer to the [editor guide](../docs/editor-pilot.md) before you enable native editing.
