import { Container, getContainer } from "@cloudflare/containers";
import {
  DurableObject,
  WorkflowEntrypoint,
  type WorkflowEvent,
  type WorkflowStep,
} from "cloudflare:workers";
import { createRemoteJWKSet, jwtVerify } from "jose";
import { accessToken } from "./auth";
import { acceptedToken, deliver, recover } from "./ingestion";
import { classifyRoute, correlationId, defaultEmit, observeResponse, safeEmit, statusClass } from "./telemetry";

type Plan = { id: string; matter: string; generation: number };
interface Env {
  ENGINE_CONTAINER: DurableObjectNamespace<LedgerAIEngineContainer>;
  ONLYOFFICE_CONTAINER: DurableObjectNamespace<OnlyOfficeContainer>;
  PROCESSOR_CONTAINER?: DurableObjectNamespace<LedgerProcessorContainer>;
  MATTER_COORDINATOR: DurableObjectNamespace<MatterCoordinatorDO>;
  DRAFTING_WORKFLOW: Workflow<Plan>;
  ASSETS: Fetcher;
  INGESTION_QUEUE?: Queue<string>;
  ENGINE_LOCATION_HINT?: "weur";
  ACCESS_ISSUER: string;
  ACCESS_AUD: string;
  PUBLIC_URL: string;
  DATABASE_URL: string;
  EXPECTED_PROJECT?: string;
  REHEARSE_DELIVERY?: string;
  PROCESSOR_HOST?: string;
  PROCESSOR_IDENTITY?: string;
  PROCESSOR_PEER_CA?: string;
  PROCESSOR_TOKEN?: string;
  STEP_TOKEN: string;
  WORKFLOW_TOKEN: string;
  OFFICE_FETCH_TOKEN: string;
  ONLYOFFICE_JWT_SECRET: string;
  ONLYOFFICE_PUBLIC_URL: string;
  ALLOW_REMOTE_POLICY?: string;
  ADVISORY_REMOTE_KEY?: string;
  ADVISORY_REMOTE_MICROS_PER_TOKEN?: string;
  DURABLE_OCR_REMOTE_KEY?: string;
  DURABLE_OCR_REMOTE_HOST?: string;
  DURABLE_OCR_REMOTE_PATH?: string;
  DURABLE_OCR_REMOTE_REVISION?: string;
  DURABLE_OCR_REMOTE_MICROS_PER_TOKEN?: string;
  DURABLE_OCR_HTTP_TIMEOUT?: string;
  DURABLE_OCR_CALL_TIMEOUT?: string;
  DURABLE_OCR_CROSSCHECK_KEY?: string;
  DURABLE_OCR_CROSSCHECK_HOST?: string;
  DURABLE_OCR_CROSSCHECK_PATH?: string;
  DURABLE_OCR_CROSSCHECK_MODEL?: string;
  DURABLE_OCR_CROSSCHECK_REVISION?: string;
  R2_ENDPOINT: string;
  R2_BUCKET: string;
  R2_ACCESS_KEY_ID: string;
  R2_SECRET_ACCESS_KEY: string;
}

export class LedgerAIEngineContainer extends Container<Env> {
  defaultPort = 8000;
  sleepAfter = "5m";
  envVars = {
    LEDGER_ENV: "staging",
    USE_DURABLE_WORKFLOWS: "1",
    ASYNC_INGESTION: this.env.INGESTION_QUEUE ? "1" : "0",
    PROCESS_LIMIT: "4",
    OCR_CONCURRENCY: "6",
    API_APP: "backend.app:app",
    EVAL_MODE: "offline",
    STORAGE_MODE: "r2",
    PUBLIC_URL: this.env.PUBLIC_URL,
    WORKFLOW_GATEWAY: this.env.PUBLIC_URL,
    EDITOR_API_URL: this.env.PUBLIC_URL,
    ONLYOFFICE_INTERNAL_URL: this.env.ONLYOFFICE_PUBLIC_URL || "",
    DATABASE_URL: this.env.DATABASE_URL,
    EXPECTED_PROJECT: this.env.EXPECTED_PROJECT || "",
    PROCESSOR_HOST: this.env.PROCESSOR_HOST || "",
    PROCESSOR_IDENTITY: this.env.PROCESSOR_IDENTITY || "",
    PROCESSOR_PEER_CA: this.env.PROCESSOR_PEER_CA || "",
    PROCESSOR_URL: this.env.PROCESSOR_TOKEN ? this.env.PUBLIC_URL : "",
    PROCESSOR_TOKEN: this.env.PROCESSOR_TOKEN || "",
    PROCESSOR_CANARY: "synthetic",
    STEP_TOKEN: this.env.STEP_TOKEN,
    WORKFLOW_TOKEN: this.env.WORKFLOW_TOKEN,
    ACCESS_ISSUER: this.env.ACCESS_ISSUER,
    ACCESS_AUD: this.env.ACCESS_AUD,
    R2_BUCKET: this.env.R2_BUCKET,
    R2_ENDPOINT: this.env.R2_ENDPOINT,
    R2_ACCESS_KEY_ID: this.env.R2_ACCESS_KEY_ID,
    R2_SECRET_ACCESS_KEY: this.env.R2_SECRET_ACCESS_KEY,
    ONLYOFFICE_PUBLIC_URL: this.env.ONLYOFFICE_PUBLIC_URL || "",
    ONLYOFFICE_JWT_SECRET: this.env.ONLYOFFICE_JWT_SECRET || "",
    OFFICE_FETCH_TOKEN: this.env.OFFICE_FETCH_TOKEN || "",
    ALLOW_REMOTE_POLICY: this.env.ALLOW_REMOTE_POLICY || "",
    ADVISORY_REMOTE_KEY: this.env.ADVISORY_REMOTE_KEY || "",
    ADVISORY_REMOTE_MICROS_PER_TOKEN: this.env.ADVISORY_REMOTE_MICROS_PER_TOKEN || "",
    DURABLE_OCR_REMOTE_KEY: this.env.DURABLE_OCR_REMOTE_KEY || "",
    DURABLE_OCR_REMOTE_HOST: this.env.DURABLE_OCR_REMOTE_HOST || "",
    DURABLE_OCR_REMOTE_PATH: this.env.DURABLE_OCR_REMOTE_PATH || "",
    DURABLE_OCR_REMOTE_REVISION: this.env.DURABLE_OCR_REMOTE_REVISION || "",
    DURABLE_OCR_REMOTE_MICROS_PER_TOKEN: this.env.DURABLE_OCR_REMOTE_MICROS_PER_TOKEN || "",
    DURABLE_OCR_HTTP_TIMEOUT: this.env.DURABLE_OCR_HTTP_TIMEOUT || "",
    DURABLE_OCR_CALL_TIMEOUT: this.env.DURABLE_OCR_CALL_TIMEOUT || "",
    DURABLE_OCR_CROSSCHECK_KEY: this.env.DURABLE_OCR_CROSSCHECK_KEY || "",
    DURABLE_OCR_CROSSCHECK_HOST: this.env.DURABLE_OCR_CROSSCHECK_HOST || "",
    DURABLE_OCR_CROSSCHECK_PATH: this.env.DURABLE_OCR_CROSSCHECK_PATH || "",
    DURABLE_OCR_CROSSCHECK_MODEL: this.env.DURABLE_OCR_CROSSCHECK_MODEL || "",
    DURABLE_OCR_CROSSCHECK_REVISION: this.env.DURABLE_OCR_CROSSCHECK_REVISION || "",
  };
}

export class OnlyOfficeContainer extends Container<Env> {
  defaultPort = 80;
  sleepAfter = "30m";
  envVars = {
    JWT_ENABLED: "true",
    JWT_SECRET: this.env.ONLYOFFICE_JWT_SECRET,
    JWT_HEADER: "Authorization",
    ALLOW_PRIVATE_IP_ADDRESS: "true",
    PLUGINS_ENABLED: "false",
  };
}

export class LedgerProcessorContainer extends Container<Env> {
  defaultPort = 8001;
  sleepAfter = "5m";
  enableInternet = false;
  entrypoint = ["python", "-m", "backend.processor_http"];
  envVars = {
    LEDGER_ENV: "processor",
    PROCESSOR_RUNTIME: "cloudflare",
    HOME: "/tmp",
    TMPDIR: "/tmp",
    PYTHONPATH: "/app",
    LANG: "C.UTF-8",
    OPENBLAS_NUM_THREADS: "1",
    PYTHONDONTWRITEBYTECODE: "1",
  };
}

// All projections, including SSE, go through the same authenticated ASGI app.
// PostgreSQL grant locks and revision/checkpoint CAS, not DO arrival order, decide commits.
export class MatterCoordinatorDO extends DurableObject<Env> {
  fetch(request: Request) {
    const engine = this.env.ENGINE_CONTAINER;
    const locationHint = this.env.ENGINE_LOCATION_HINT;
    if (locationHint) {
      return engine.getByName("engine-" + locationHint, { locationHint }).fetch(request);
    }
    return getContainer(engine, "staging").fetch(request);
  }
}
function gateway(env: Env) {
  const locationHint = env.ENGINE_LOCATION_HINT;
  return locationHint
    ? env.MATTER_COORDINATOR.getByName("coordinator-" + locationHint, { locationHint })
    : env.MATTER_COORDINATOR.getByName("staging");
}

export class DraftingWorkflow extends WorkflowEntrypoint<Env, Plan> {
  async run(event: WorkflowEvent<Plan>, step: WorkflowStep) {
    const { id, matter, generation } = event.payload;
    const perform = async (index: number) => {
      const cid = crypto.randomUUID();
      const start = Date.now();
      const response = await gateway(this.env).fetch(
        `https://engine/_internal/step/${id}/${index}`,
        {
          method: "POST",
          headers: {
            Authorization: "Bearer " + this.env.STEP_TOKEN,
            "X-Matter": matter,
            "X-Generation": String(generation),
            "X-Request-ID": cid,
          },
        },
      );
      safeEmit(defaultEmit, {
        op: "dispatch.deliver",
        route: "internal_step",
        outcome: response.ok ? "ok" : "dependency_error",
        status_class: statusClass(response.status),
        correlation: cid,
        edge_ms: Date.now() - start,
        upstream_ms: Date.now() - start,
        bytes: 0,
      });
      if (!response.ok) throw new Error("Checkpoint status " + response.status);
      return (await response.json<{ done: boolean }>()).done;
    };
    try {
      for (const index of [0, 1]) {
        if (
          await step.do(
            "checkpoint-" + index,
            {
              retries: { limit: 4, delay: "5 seconds", backoff: "exponential" },
              timeout: "10 minutes",
            },
            async () => {
              if (this.env.REHEARSE_DELIVERY === "synthetic") {
                // Discard the first acknowledgement, then redeliver the same checkpoint.
                await perform(index);
              }
              return perform(index);
            },
          )
        )
          return;
        if (index === 0 && this.env.REHEARSE_DELIVERY === "synthetic")
          await step.sleep("revocation-window", "30 seconds");
      }
      throw new Error("Incomplete publication");
    } catch (error) {
      await step.do("terminal", () => perform(-1));
      throw error;
    }
  }
}

const denied = () => new Response(null, { status: 403 });
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
function service(request: Request, secret: string) {
  if (!secret || secret.length < 32) return false;
  const enc = new TextEncoder();
  const a = enc.encode(request.headers.get("Authorization") || "");
  const b = enc.encode("Bearer " + secret);
  return a.length === b.length && crypto.subtle.timingSafeEqual(a, b);
}

async function start(request: Request, env: Env) {
  if (request.method !== "POST" || !service(request, env.WORKFLOW_TOKEN))
    return denied();
  const params = await request.json<Plan>();
  if (
    !uuid.test(params.id) ||
    !uuid.test(params.matter) ||
    !Number.isSafeInteger(params.generation) ||
    params.generation < 0
  )
    return denied();
  const id = `${params.id}-${params.generation}`;
  // Batch creation skips existing IDs, including a lost acknowledgement.
  await env.DRAFTING_WORKFLOW.createBatch([{ id, params }]);
  return new Response(null, { status: 202 });
}

let jwks: ReturnType<typeof createRemoteJWKSet> | undefined;
async function authorized(request: Request, env: Env) {
  const assertion = accessToken(request);
  if (!assertion || !env.ACCESS_AUD || !env.ACCESS_ISSUER) return false;
  jwks ??= createRemoteJWKSet(
    new URL("/cdn-cgi/access/certs", env.ACCESS_ISSUER),
  );
  try {
    await jwtVerify(assertion, jwks, {
      issuer: env.ACCESS_ISSUER,
      audience: env.ACCESS_AUD,
      algorithms: ["RS256"],
      requiredClaims: ["exp", "sub", "iat"],
    });
    return true;
  } catch {
    return false;
  }
}

async function processJob(
  request: Request,
  env: Env,
  ctx: ExecutionContext,
  jobId: string,
) {
  if (
    request.method !== "POST" ||
    !service(request, env.PROCESSOR_TOKEN || "") ||
    !uuid.test(jobId)
  )
    return denied();
  if (!env.PROCESSOR_CONTAINER) return new Response(null, { status: 503 });
  const edgeStart = Date.now();
  const cid = correlationId(request);
  const disposable = request.headers.get("X-Isolation-Disposable") === "1";
  const slot = disposable ? jobId : `proc-slot-${parseInt(jobId[0], 16) & 3}`;
  const locationHint = env.ENGINE_LOCATION_HINT;
  const proc = locationHint
    ? env.PROCESSOR_CONTAINER.getByName(locationHint + "-" + slot, { locationHint })
    : getContainer(env.PROCESSOR_CONTAINER, slot);
  const destroy = disposable ? () => ctx.waitUntil(proc.destroy().catch(() => {})) : () => {};
  const upstreamStart = Date.now();
  try {
    const res = await proc.fetch("http://processor/process", {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream", "X-Request-ID": cid },
      body: request.body,
    });
    return observeResponse(
      res,
      { cid, route: "internal_process", edgeStart, upstreamMs: Math.max(0, Date.now() - upstreamStart) },
      defaultEmit,
      destroy,
    );
  } catch {
    destroy();
    return new Response(null, { status: 503 });
  }
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext) {
    const { pathname, origin } = new URL(request.url);
    const office = origin === env.ONLYOFFICE_PUBLIC_URL;
    if (!office && origin !== env.PUBLIC_URL) return denied();
    if (office) {
      const cache =
        request.method === "GET" &&
        pathname.startsWith("/cache/") &&
        service(request, env.OFFICE_FETCH_TOKEN);
      if (!cache && !(await authorized(request, env))) return denied();
      const clean = new Request(request);
      for (const name of ["Cookie", "Cf-Access-Jwt-Assertion", "Authorization"])
        clean.headers.delete(name);
      clean.headers.set("X-Forwarded-Proto", "https");
      clean.headers.set("X-Forwarded-Host", new URL(request.url).host);
      const officeSlot = "office-" + (env.ONLYOFFICE_JWT_SECRET || "none").slice(0, 8);
      return getContainer(env.ONLYOFFICE_CONTAINER, officeSlot).fetch(clean);
    }
    if (pathname === "/_internal/start") return start(request, env);
    if (pathname === "/_internal/metrics") {
      if (request.method !== "GET" || !service(request, env.STEP_TOKEN))
        return denied();
      return gateway(env).fetch(new Request(request));
    }
    if (pathname.startsWith("/_internal/matters/")) {
      if (request.method !== "POST" || !service(request, env.STEP_TOKEN))
        return denied();
      return gateway(env).fetch(new Request(request));
    }
    if (pathname.startsWith("/_internal/process/"))
      return processJob(request, env, ctx, pathname.slice("/_internal/process/".length));
    if (pathname.startsWith("/_internal") || pathname.startsWith("/_blobs"))
      return denied();
    const editor =
      (pathname === "/api/editor/source" && request.method === "GET") ||
      (pathname === "/api/editor/callback" && request.method === "POST");
    if (!editor && !(await authorized(request, env))) return denied();
    if (
      pathname.startsWith("/api/") ||
      pathname === "/_health" ||
      pathname === "/_live"
    ) {
      const edgeStart = Date.now();
      const cid = correlationId(request);
      const route = classifyRoute(pathname);
      const forwarded = new Request(request);
      forwarded.headers.delete("x-local-user");
      forwarded.headers.set("X-Request-ID", cid);
      const upstreamStart = Date.now();
      const res = await gateway(env).fetch(forwarded);
      const token = acceptedToken(request.method, pathname, res.status);
      if (token && env.INGESTION_QUEUE) {
        ctx.waitUntil(env.INGESTION_QUEUE.send(token).catch(() => {
          console.warn("ingestion.notification_deferred");
        }));
      }
      return observeResponse(res, {
        cid,
        route,
        edgeStart,
        upstreamMs: Math.max(0, Date.now() - upstreamStart),
      });
    }
    return env.ASSETS.fetch(request);
  },
  async queue(batch: MessageBatch<unknown>, env: Env) {
    if (!env.INGESTION_QUEUE) throw Error("Queue disabled");
    for (const message of batch.messages) {
      await deliver(message, gateway(env), env.STEP_TOKEN);
    }
  },
  async scheduled(_controller: ScheduledController, env: Env) {
    if (env.INGESTION_QUEUE) {
      await recover(env.INGESTION_QUEUE, gateway(env), env.STEP_TOKEN);
    }
    // Wake the durable dispatch loop even if the last request died before delivery.
    const res = await gateway(env).fetch("https://engine/_health");
    if (!res.ok) throw new Error("Dispatch wake failed");
  },
} satisfies ExportedHandler<Env>;
