import { execFileSync } from "node:child_process";
const run = (...args) =>
  execFileSync("npx", ["--no-install", "wrangler", ...args], {
    encoding: "utf8",
  });
const secrets = JSON.parse(run("secret", "list", "--format", "json")).map(
  (x) => x.name,
);
const required = [
  "DATABASE_URL",
  "R2_ENDPOINT",
  "R2_ACCESS_KEY_ID",
  "R2_SECRET_ACCESS_KEY",
  "STEP_TOKEN",
  "WORKFLOW_TOKEN",
  "ACCESS_AUD",
  "ACCESS_ISSUER",
  "PUBLIC_URL",
];
if (secrets.includes("ONLYOFFICE_PUBLIC_URL"))
  required.push("ONLYOFFICE_JWT_SECRET", "OFFICE_FETCH_TOKEN");
const missing = required.filter((k) => !secrets.includes(k));
if (missing.length)
  throw new Error("Missing staging secrets: " + missing.join(", "));
run("r2", "bucket", "info", "ledger-ai-staging");
console.log(
  "Staging Worker secrets and bucket exist. Values and database connectivity require smoke tests.",
);
