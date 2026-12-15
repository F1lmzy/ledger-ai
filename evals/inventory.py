"""GET-only Cloudflare discovery. Never print provider payloads or identifiers."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values

CONFIG = Path("infra/cloudflare/wrangler.jsonc")
OFFICE = {"ONLYOFFICE_PUBLIC_URL", "ONLYOFFICE_JWT_SECRET", "OFFICE_FETCH_TOKEN"}
REQUIRED = set("DATABASE_URL R2_ENDPOINT R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY "
               "STEP_TOKEN WORKFLOW_TOKEN ACCESS_AUD ACCESS_ISSUER PUBLIC_URL".split())


def check(actual, expected):
    if actual is None or expected is None:
        return "unknown"
    return "match" if actual == expected else "mismatch"


def discover(get, cfg, env):
    name = cfg["name"]
    worker = "/workers/scripts/" + name
    bucket = cfg["vars"]["R2_BUCKET"]
    workflow = cfg["workflows"][0]["name"]
    host = urlsplit(env["PUBLIC_URL"]).hostname
    out = {}
    private = {}

    def observe(key, fetch, expected):
        try:
            private[key] = fetch()
        except (KeyError, TypeError, IndexError, ValueError, httpx.HTTPError):
            pass
        out[key] = check(private.get(key), expected)

    def active():
        latest = get(worker + "/deployments")["deployments"][0]
        version, = latest["versions"]
        if version["percentage"] != 100:
            raise ValueError
        return version["version_id"]

    observe("version", active, env.get("VERSION"))
    detail = {}
    if private.get("version"):
        detail = get(worker + "/versions/" + private["version"]) or {}
    observe("annotation", lambda: detail["annotations"]["workers/message"], env.get("MESSAGE"))
    bindings = {x["name"]: x for x in detail.get("resources", {}).get("bindings", [])}
    secrets = {k for k, x in bindings.items() if x["type"] == "secret_text"}
    if bindings:
        out["secrets"] = check(REQUIRED <= secrets, True)
        out["editor"] = "disabled" if not secrets & OFFICE else check(OFFICE <= secrets, True)
    else:
        out.update(secrets="unknown", editor="unknown")
    if cfg["vars"].get("EXPECTED_PROJECT"):
        cf_launcher = "PROCESSOR_CONTAINER" in bindings and "PROCESSOR_TOKEN" in secrets
        mtls_launcher = {"PROCESSOR_HOST", "PROCESSOR_IDENTITY", "PROCESSOR_PEER_CA"} <= secrets
        out["launcher"] = check(cf_launcher or mtls_launcher, True)
        observe("project", lambda: bindings["EXPECTED_PROJECT"]["text"], cfg["vars"]["EXPECTED_PROJECT"])
    if "REHEARSE_DELIVERY" in cfg["vars"]:
        observe("delivery", lambda: bindings["REHEARSE_DELIVERY"]["text"], "synthetic")
    observe("bucket", lambda: bindings["R2_BUCKET"]["text"], bucket)
    observe("assets", lambda: bindings["ASSETS"]["type"], "assets")
    observe("workflow_binding", lambda: bindings["DRAFTING_WORKFLOW"]["workflow_name"], workflow)
    for item in cfg["durable_objects"]["bindings"]:
        key = item["name"]
        observe(key, lambda: bindings[key]["class_name"], item["class_name"])
    private["namespaces"] = {
        k: x["namespace_id"] for k, x in bindings.items() if x.get("namespace_id")
    }

    def digest():
        ns = private["namespaces"]["ENGINE_CONTAINER"]
        app, = [x for x in get("/containers/applications")
                if (x.get("durable_objects") or {}).get("namespace_id") == ns]
        image = app["configuration"]["image"]
        return image.split("@")[1] if re.search("@sha256:[a-f0-9]{64}$", image) else None

    observe("digest", digest, env.get("DIGEST"))
    private["secret_names"] = sorted(secrets)
    private["binding_types"] = {k: x["type"] for k, x in bindings.items()}
    observe("host", lambda: [x["service"] for x in get("/workers/domains")
                             if x["hostname"] == host and x["enabled"]], [name])
    observe("audience", lambda: [x["aud"] for x in get("/access/apps")
                                 if x.get("domain") == host], [env["ACCESS_AUD"]])
    observe("cron", lambda: [x["cron"] for x in get(worker + "/schedules")["schedules"]],
            cfg["triggers"]["crons"])
    observe("workflow", lambda: get("/workflows/" + workflow)["script_name"], name)
    domains = "/r2/buckets/" + bucket + "/domains/"
    observe("managed", lambda: get(domains + "managed")["enabled"], False)
    observe("custom", lambda: get(domains + "custom")["domains"], [])
    return out, private


def cloud(env, cfg):
    account = env["CLOUDFLARE_ACCOUNT_ID"]
    with httpx.Client(base_url="https://api.cloudflare.com/client/v4/accounts/" + account,
                      headers={"Authorization": "Bearer " + env["CLOUDFLARE_API_TOKEN"]},
                      timeout=15, trust_env=False) as client:
        def get(path):
            try:
                return client.get(path).raise_for_status().json()["result"]
            except (httpx.HTTPError, ValueError, KeyError):
                return None

        return discover(get, cfg, env)


def serving(path):
    fields = {"PUBLIC_URL", "ACCESS_AUD", "ACCESS_ISSUER", "DATABASE_URL",
              "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"}
    data = dotenv_values(path, interpolate=False)
    return {k: data[k] for k in fields}


def record(path, payload):
    """Create once, outside the checkout. No raw API responses, DSNs, tokens or cookies."""
    target = Path(path).resolve()
    if target.is_relative_to(Path.cwd()):
        raise ValueError("private evidence must be external")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump(payload, out, sort_keys=True)


def redirect(env):
    try:
        res = httpx.get(env["PUBLIC_URL"], timeout=15, trust_env=False)
        issuer = urlsplit(env["ACCESS_ISSUER"])
        location = urlsplit(res.headers.get("location", ""))
        return check(res.is_redirect and location.scheme == "https"
                     and location.netloc == issuer.netloc, True)
    except (ValueError, httpx.HTTPError):
        return "unknown"


if __name__ == "__main__":
    import sys

    from evals.pool import inspect

    env = serving(sys.argv[1])
    try:
        database = inspect(env["DATABASE_URL"])
    except Exception:
        database = "unknown"
    print("database", database)
    report, evidence = cloud(env, json.loads(CONFIG.read_text()))
    report["redirect"] = redirect(env)
    if "annotation" in evidence:
        report["historical annotation"] = check("8d6c90a" in evidence["annotation"], True)
    if path := os.getenv("INVENTORY_RECORD"):
        record(path, dict(inventory=evidence, database=database, checks=report))
    print(report, "digest resolved:", bool(evidence.get("digest")))
