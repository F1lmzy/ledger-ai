import { Container, getContainer } from "@cloudflare/containers";
import {
  DurableObject,
  WorkflowEntrypoint,
  type WorkflowEvent,
  type WorkflowStep,
} from "cloudflare:workers";
import { AwsClient } from "aws4fetch";
import postgres from "postgres";
import { EventFanout } from "./events";
import { createRemoteJWKSet, jwtVerify } from "jose";

type Plan = { id: string; matter: string };
interface Env {
  ENGINE_CONTAINER: DurableObjectNamespace<LedgerAIEngineContainer>;
  ONLYOFFICE_CONTAINER: DurableObjectNamespace<OnlyOfficeContainer>;
  MATTER_COORDINATOR: DurableObjectNamespace<MatterCoordinatorDO>;
  DRAFTING_WORKFLOW: Workflow<Plan>;
  HYPERDRIVE: Hyperdrive;
  ASSETS: Fetcher;
  R2_BUCKET: string;
  R2_ENDPOINT: string;
  R2_ACCESS_KEY_ID: string;
  R2_SECRET_ACCESS_KEY: string;
  DATABASE_URL: string;
  WORKFLOW_TOKEN: string;
  WORKFLOW_GATEWAY: string;
  OFFICE_HOST: string;
  ONLYOFFICE_JWT_SECRET: string;
  API_APP?: string;
  SECTION_HANDLER?: string;
  USE_DURABLE_WORKFLOWS?: string;
  OCR_VLLM_BASE_URL?: string;
  LLM_API_KEY?: string;
  ACCESS_ISSUER: string;
  ACCESS_AUD: string;
  STORAGE_MODE: string;
  OCR_BACKEND: string;
  OCR_MODEL_ID: string;
}

export class LedgerAIEngineContainer extends Container<Env> {
  defaultPort = 8000;
  sleepAfter = "15m";
  envVars = Object.fromEntries(
    (
      [
        "DATABASE_URL",
        "R2_BUCKET",
        "R2_ENDPOINT",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "STORAGE_MODE",
        "WORKFLOW_TOKEN",
        "WORKFLOW_GATEWAY",
        "API_APP",
        "SECTION_HANDLER",
        "USE_DURABLE_WORKFLOWS",
        "OCR_VLLM_BASE_URL",
        "OCR_BACKEND",
        "OCR_MODEL_ID",
        "LLM_API_KEY",
        "ONLYOFFICE_JWT_SECRET",
      ] as const
    )
      .map((key) => [key, this.env[key]] as const)
      .filter((entry): entry is readonly [string, string] => typeof entry[1] === "string" && entry[1].length > 0),
  );
}

export class OnlyOfficeContainer extends Container<Env> {
  defaultPort = 80;
  sleepAfter = "30m";
  envVars = { JWT_SECRET: this.env.ONLYOFFICE_JWT_SECRET };
}

function coordinator(env: Env, matter: string) {
  return env.MATTER_COORDINATOR.getByName(matter.toLowerCase());
}

export class MatterCoordinatorDO extends DurableObject<Env> {
  private events = new EventFanout(this.env.HYPERDRIVE);
  private tail = Promise.resolve();
  async fetch(request: Request) {
    const run = new URL(request.url).pathname.match(
      /^\/api\/runs\/([0-9a-f-]+)\/events$/i,
    );
    if (run && request.method === "GET")
      return this.events.subscribe(
        run[1],
        request.headers.get("Last-Event-ID") ?? "0",
      );
    const shard = parseInt(String(this.ctx.id).slice(0, 4), 16) % 9;
    const engine = getContainer(this.env.ENGINE_CONTAINER, "engine-" + shard);
    if (request.method === "GET") return engine.fetch(request);
    // DO handlers interleave at await points. Queue mutations through response headers.
    const pending = this.tail.then(() => engine.fetch(request));
    this.tail = pending.then(
      () => {},
      () => {},
    );
    return pending;
  }
}

export class DraftingWorkflow extends WorkflowEntrypoint<Env, Plan> {
  async run(event: WorkflowEvent<Plan>, step: WorkflowStep) {
    const { id, matter } = event.payload;
    const perform = async (index: number) => {
      const result = await coordinator(this.env, matter).fetch(
        "https://engine/_internal/step/" + id + "/" + index,
        {
          method: "POST",
          headers: { Authorization: "Bearer " + this.env.WORKFLOW_TOKEN },
        },
      );
      if (!result.ok) throw new Error("Section failed: " + result.status);
      return (await result.json<{ done: boolean }>()).done;
    };
    try {
      for (let i = 0; ; i++) {
        if (
          await step.do(
            "section-" + i,
            {
              retries: { limit: 4, delay: "5 seconds", backoff: "exponential" },
              timeout: "10 minutes",
            },
            () => perform(i),
          )
        )
          return;
      }
    } catch (error) {
      await step.do("record failure", () => perform(-1));
      throw error;
    }
  }
}

async function ledger(env: Env, id: string) {
  const sql = postgres(env.HYPERDRIVE.connectionString, {
    max: 1,
    prepare: false,
  });
  try {
    const [record] = await sql`
      SELECT id, COALESCE(metadata_json->'family_deltas', '[]'::jsonb) AS family_deltas
      FROM matters WHERE id=${id}
    `;
    if (!record) return new Response(null, { status: 404 });
    const facts = await sql`SELECT * FROM deal_facts WHERE matter_id=${id}`;
    const evidence_links =
      await sql`SELECT e.* FROM evidence_links e JOIN deal_facts f ON f.id=e.fact_id WHERE f.matter_id=${id}`;
    const issues = await sql`SELECT * FROM ledger_issues WHERE matter_id=${id}`;
    return Response.json({
      matter_id: id,
      facts,
      evidence_links,
      issues,
      family_deltas: Array.isArray(record.family_deltas) ? record.family_deltas : [],
    });
  } finally {
    await sql.end();
  }
}

async function upload(request: Request, env: Env, id: string) {
  const input = await request.json<{
    content_type?: string;
    filename: string;
    byte_size: number;
    role: string;
  }>();
  const mime = input.content_type ?? "application/octet-stream";
  if (
    !input.filename ||
    !input.role ||
    !Number.isSafeInteger(input.byte_size) ||
    input.byte_size < 1 ||
    typeof mime !== "string"
  )
    return new Response(null, { status: 422 });
  const key = "uploads/" + id + "/" + crypto.randomUUID();
  const aws = new AwsClient({
    service: "s3",
    region: "auto",
    accessKeyId: env.R2_ACCESS_KEY_ID,
    secretAccessKey: env.R2_SECRET_ACCESS_KEY,
  });
  const headers = { "Content-Type": mime };
  const signed = await aws.sign(
    env.R2_ENDPOINT + "/" + env.R2_BUCKET + "/" + key + "?X-Amz-Expires=900",
    { method: "PUT", headers, aws: { signQuery: true, allHeaders: true } },
  );
  return Response.json({
    upload_url: signed.url,
    object_key: key,
    storage_uri: "r2://" + env.R2_BUCKET + "/" + key,
    required_headers: headers,
    expires_at: new Date(Date.now() + 900000),
  });
}

async function authorized(request: Request, env: Env) {
  const token = request.headers.get("Cf-Access-Jwt-Assertion");
  if (!token || !env.ACCESS_AUD || !env.ACCESS_ISSUER) return false;
  const keys = createRemoteJWKSet(
    new URL("/cdn-cgi/access/certs", env.ACCESS_ISSUER),
  );
  return jwtVerify(token, keys, {
    issuer: env.ACCESS_ISSUER,
    audience: env.ACCESS_AUD,
  }).then(
    () => true,
    () => false,
  );
}

function constantTimeEqual(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const ab = enc.encode(a);
  const bb = enc.encode(b);
  if (ab.length !== bb.length) return false;
  let diff = 0;
  for (let i = 0; i < ab.length; i++) diff |= ab[i] ^ bb[i];
  return diff === 0;
}

export default {
  async fetch(request: Request, env: Env) {
    const { pathname, hostname } = new URL(request.url);
    if (pathname === "/_internal/start" && request.method === "POST") {
      if (
        !env.WORKFLOW_TOKEN ||
        !constantTimeEqual(
          request.headers.get("Authorization") ?? "",
          "Bearer " + env.WORKFLOW_TOKEN,
        )
      )
        return new Response(null, { status: 403 });
      const params = await request.json<Plan>();
      await env.DRAFTING_WORKFLOW.createBatch([{ id: params.id, params }]);
      return new Response(null, { status: 202 });
    }
    if (!(await authorized(request, env)))
      return new Response(null, { status: 403 });
    if (hostname === env.OFFICE_HOST)
      return getContainer(env.ONLYOFFICE_CONTAINER, "office").fetch(request);
    if (!pathname.startsWith("/api/")) return env.ASSETS.fetch(request);
    const events = pathname.match(
      /^\/api\/runs\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\/events$/i,
    );
    if (events && request.method === "GET") {
      const sql = postgres(env.HYPERDRIVE.connectionString, {
        max: 1,
        prepare: false,
      });
      try {
        const [run] =
          await sql`SELECT matter_id FROM workflow_runs WHERE id=${events[1]}`;
        if (!run) return new Response(null, { status: 404 });
        return coordinator(env, run.matter_id).fetch(request);
      } finally {
        await sql.end();
      }
    }
    const match = pathname.match(
      /^\/api\/matters\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(\/.*)?$/i,
    );
    if (!match) return getContainer(env.ENGINE_CONTAINER, "api").fetch(request);
    const [, id, route] = match;
    if (route === "/upload-url" && request.method === "POST")
      return upload(request, env, id);
    if (route === "/ledger" && request.method === "GET") return ledger(env, id);
    return coordinator(env, id).fetch(request);
  },
} satisfies ExportedHandler<Env>;
