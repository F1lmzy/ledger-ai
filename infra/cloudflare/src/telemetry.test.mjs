import assert from "node:assert/strict";
import test from "node:test";
import { classifyRoute, correlationId, observeResponse } from "./telemetry.ts";

test("classifyRoute bounds paths and drops IDs/canaries", () => {
  const canary = "CANARY_SECRET_FILENAME_99";
  assert.equal(classifyRoute(`/api/matters/123/upload-url`), "upload_url");
  assert.equal(classifyRoute(`/api/uploads/${canary}`), "put_upload");
  assert.equal(classifyRoute(`/api/runs/abc/events`), "events");
  assert.equal(classifyRoute(`/_internal/process/11111111-2222-3333-4444-555555555555`), "internal_process");
  assert.equal(classifyRoute(`/api/matters/${canary}/unknown`), "other");
  assert.equal(classifyRoute(`/api/matters/${canary}/unknown`).includes(canary), false);
});

test("correlationId validates UUID and rejects canaries", () => {
  const valid = "11111111-2222-3333-4444-555555555555";
  assert.equal(correlationId(new Request("https://x.test/", { headers: { "X-Request-ID": valid } })), valid);
  const fallback = correlationId(new Request("https://x.test/", { headers: { "X-Request-ID": "CANARY_HDR" } }));
  assert.notEqual(fallback, "CANARY_HDR");
  assert.match(fallback, /^[0-9a-f-]{36}$/);
});

test("observeResponse streams SSE without buffering and records disconnects", async () => {
  const events = [];
  let push;
  const upstream = new ReadableStream({ start(c) { push = c; } });
  const res = observeResponse(
    new Response(upstream, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
    { cid: "11111111-2222-3333-4444-555555555555", route: "events", edgeStart: Date.now(), upstreamMs: 4 },
    (ev) => events.push(ev),
  );
  const reader = res.body.getReader();
  const chunk = new TextEncoder().encode("data: ping\n\n");
  push.enqueue(chunk);
  // First chunk must arrive immediately while stream is still open (no buffering).
  const first = await reader.read();
  assert.equal(first.done, false);
  assert.equal(first.value.byteLength, chunk.byteLength);
  assert.equal(events.length, 0);

  await reader.cancel("client closed");
  assert.equal(events.length, 1);
  assert.equal(events[0].op, "http.sse");
  assert.equal(events[0].status_class, "disconnect");
  assert.equal(events[0].sse_disconnect, true);
  assert.equal(events[0].bytes, chunk.byteLength);
});

test("collector failure never breaks response streaming and triggers onDone once", async () => {
  let destroyed = 0;
  const body = new TextEncoder().encode("published-bytes");
  const res = observeResponse(
    new Response(body, { status: 200 }),
    { cid: "11111111-2222-3333-4444-555555555555", route: "internal_process", edgeStart: Date.now(), upstreamMs: 2 },
    () => { throw new Error("collector down"); },
    () => { destroyed += 1; },
  );
  assert.equal(await res.text(), "published-bytes");
  assert.equal(destroyed, 1);
});
