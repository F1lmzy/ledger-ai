import assert from "node:assert/strict";
import test from "node:test";
import { acceptedToken, deliver, recover } from "./ingestion.ts";

const id = "11111111-2222-3333-4444-555555555555";

test("only accepted upload PUTs produce an opaque ticket", () => {
  const path = "/api/uploads/" + id;
  assert.equal(acceptedToken("PUT", path, 202), id);
  assert.equal(acceptedToken("PUT", path, 204), undefined);
  assert.equal(acceptedToken("POST", path, 202), undefined);
  assert.equal(acceptedToken("PUT", path + "/other", 202), undefined);
});

test("private delivery acknowledges success and retries a failed gateway", async () => {
  let ack = 0, retry = 0;
  const msg = { body: id, ack: () => ack++, retry: () => retry++ };
  const fetch = async (url, init) => {
    assert.equal(url, "https://engine/_internal/ingest/" + id);
    assert.equal(init.headers.Authorization, "Bearer test");
    return Response.json({ outcome: "ready" });
  };
  await deliver(msg, { fetch }, "test");
  await deliver(msg, { fetch: async () => new Response(null, { status: 503 }) }, "test");
  await deliver({ ...msg, body: "../bad" }, { fetch: assert.fail }, "test");
  const transient = { fetch: async () => Response.json({ outcome: "retry" }) };
  await deliver(msg, transient, "test");
  assert.deepEqual([ack, retry], [2, 2]);
});

test("cron resends only validated IDs", async () => {
  const sent = [];
  const queue = { sendBatch: async (items) => sent.push(...items) };
  const engine = (rows) => ({ fetch: async () => Response.json(rows) });
  await recover(queue, engine([id]), "test");
  await assert.rejects(recover(queue, engine([{ filename: "x" }]), "test"));
  assert.deepEqual(sent, [{ body: id }]);
});
