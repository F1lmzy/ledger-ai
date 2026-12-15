// Queue payloads contain one opaque ticket, never URLs, principals, or files.
const ticket = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;

export function acceptedToken(method: string, path: string, status: number) {
  const prefix = "/api/uploads/";
  if (method !== "PUT" || status !== 202 || !path.startsWith(prefix)) return;
  const id = path.slice(prefix.length);
  if (ticket.test(id)) return id;
}

type Engine = Pick<Fetcher, "fetch">;

export async function deliver(
  message: Message<unknown>,
  engine: Engine,
  secret: string,
) {
  const token = message.body;
  if (typeof token !== "string" || !ticket.test(token)) {
    message.ack();
    return;
  }
  const res = await engine.fetch("https://engine/_internal/ingest/" + token, {
    method: "POST",
    headers: { Authorization: "Bearer " + secret },
  });
  if (!res.ok) {
    message.retry({ delaySeconds: 30 });
    return;
  }
  // The engine has durably recorded completion, failure or the next retry.
  const { outcome } = await res.json<{ outcome: string }>();
  if (outcome === "retry") {
    message.retry({ delaySeconds: 35 });
    return;
  }
  if (outcome === "unsuccessful") console.warn("ingestion.attempt_failed");
  message.ack();
}

export async function recover(queue: Queue<string>, engine: Engine, secret: string) {
  const res = await engine.fetch("https://engine/_internal/ingest/due", {
    headers: { Authorization: "Bearer " + secret },
  });
  if (!res.ok) throw Error("Ingestion recovery unavailable");
  const tokens = await res.json<string[]>();
  if (!tokens.every((id) => typeof id === "string" && ticket.test(id))) {
    throw Error("Invalid ingestion batch");
  }
  if (tokens.length) await queue.sendBatch(tokens.map((body) => ({ body })));
}
