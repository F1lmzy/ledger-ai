const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type EdgeEvent = {
  op: "http.request" | "http.sse" | "dispatch.deliver";
  route: string;
  outcome: string;
  status_class: string;
  correlation: string;
  edge_ms: number;
  upstream_ms: number;
  bytes: number;
  sse_disconnect?: boolean;
};

export function correlationId(request: Request): string {
  const raw = request.headers.get("X-Request-ID")?.trim() || "";
  return UUID_RE.test(raw) ? raw.toLowerCase() : crypto.randomUUID();
}

export function classifyRoute(pathname: string): string {
  if (pathname === "/_health") return "health";
  if (pathname === "/_live") return "live";
  if (pathname === "/_internal/start") return "start";
  if (pathname.startsWith("/_internal/process/")) return "internal_process";
  if (pathname.startsWith("/_internal/step/")) return "internal_step";
  if (pathname.startsWith("/api/uploads/")) return "put_upload";
  if (pathname.startsWith("/api/download/")) return "download";
  if (pathname.endsWith("/upload-url")) return "upload_url";
  if (pathname.endsWith("/documents")) return "register";
  if (pathname.endsWith("/events")) return "events";
  if (pathname.startsWith("/api/runs/")) return "run_status";
  if (pathname.startsWith("/api/editor/")) return "editor";
  if (pathname.startsWith("/api/")) return "other";
  return "assets";
}

export function statusClass(status: number): string {
  if (status >= 500) return "5xx";
  if (status >= 400) return "4xx";
  if (status >= 300) return "3xx";
  return "2xx";
}

export function safeEmit(emit: (ev: EdgeEvent) => void, ev: EdgeEvent): void {
  try {
    emit(ev);
  } catch {
    // Collector failures must never interrupt request handling or publication.
  }
}

export function defaultEmit(ev: EdgeEvent): void {
  console.log(JSON.stringify(ev));
}

export function observeResponse(
  response: Response,
  meta: { cid: string; route: string; edgeStart: number; upstreamMs: number },
  emit: (ev: EdgeEvent) => void = defaultEmit,
  onDone?: () => void,
): Response {
  const headers = new Headers(response.headers);
  headers.set("X-Request-ID", meta.cid);
  const sClass = statusClass(response.status);
  const outcome = response.status >= 500 ? "dependency_error" : response.status >= 400 ? "client_error" : "ok";
  const isSse = (headers.get("content-type") || "").toLowerCase().includes("text/event-stream");
  const done = () => {
    try { onDone?.(); } catch {}
  };

  if (!response.body) {
    safeEmit(emit, {
      op: isSse ? "http.sse" : "http.request",
      route: meta.route,
      outcome,
      status_class: sClass,
      correlation: meta.cid,
      edge_ms: Math.max(0, Date.now() - meta.edgeStart),
      upstream_ms: meta.upstreamMs,
      bytes: Number(headers.get("content-length") || 0) || 0,
    });
    done();
    return new Response(null, { status: response.status, statusText: response.statusText, headers });
  }

  let bytes = 0;
  let emitted = false;
  const finish = (disconnected: boolean) => {
    if (emitted) return;
    emitted = true;
    safeEmit(emit, {
      op: isSse ? "http.sse" : "http.request",
      route: meta.route,
      outcome: disconnected ? "client_error" : outcome,
      status_class: disconnected ? "disconnect" : sClass,
      correlation: meta.cid,
      edge_ms: Math.max(0, Date.now() - meta.edgeStart),
      upstream_ms: meta.upstreamMs,
      bytes,
      ...(isSse ? { sse_disconnect: disconnected } : {}),
    });
    done();
  };

  const reader = response.body.getReader();
  const body = new ReadableStream<Uint8Array>({
    async pull(controller) {
      const { done, value } = await reader.read();
      if (done) {
        finish(false);
        controller.close();
        return;
      }
      bytes += value.byteLength;
      controller.enqueue(value);
    },
    async cancel(reason) {
      finish(true);
      await reader.cancel(reason).catch(() => {});
    },
  });
  return new Response(body, { status: response.status, statusText: response.statusText, headers });
}
