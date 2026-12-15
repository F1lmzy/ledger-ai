"""Resolve a pre-provisioned isolated target. No create-on-miss."""
import json
import os
import re
import sys
from urllib.parse import urlsplit

from dotenv import dotenv_values
from backend.pooler import project

from evals.inventory import CONFIG, cloud, serving


def require(ok, gate):
    if not ok:
        raise ValueError("blocked: " + gate)


def configure(base, env):
    cfg = json.loads(CONFIG.read_text())
    for key, old in (("WORKER", cfg["name"]), ("BUCKET", cfg["vars"]["R2_BUCKET"]),
                     ("WORKFLOW", cfg["workflows"][0]["name"])):
        require(re.fullmatch("[a-z][a-z0-9-]{2,62}", env[key]) and env[key] != old, key)
    host = urlsplit(env["PUBLIC_URL"]).hostname
    require(host and re.fullmatch("[a-z0-9.-]+[a-z]", host)
            and host != urlsplit(base["PUBLIC_URL"]).hostname
            and "https://" + host == env["PUBLIC_URL"] == env["CONFIRM_STAGING_URL"], "origin")
    require(env["ACCESS_AUD"] and env["ACCESS_AUD"] != base["ACCESS_AUD"], "Access app")
    ref = project(env["DATABASE_URL"])
    require(ref != project(base["DATABASE_URL"]) and ref == env["PROJECT"], "database")
    cfg["name"] = env["WORKER"]
    cfg["workflows"][0]["name"] = env["WORKFLOW"]
    cfg["vars"] = {"R2_BUCKET": env["BUCKET"], "EXPECTED_PROJECT": ref}
    if env.get("REHEARSE_DELIVERY") == "synthetic":
        cfg["vars"]["REHEARSE_DELIVERY"] = "synthetic"
    if env.get("PROCESSOR_MODE") == "cloudflare":
        cfg["containers"].append({
            "class_name": "LedgerProcessorContainer",
            "image": "../../backend/Dockerfile",
            "instance_type": "standard-2",
            "max_instances": 10,
            "image_build_context": "../..",
        })
        cfg["durable_objects"]["bindings"].append({
            "name": "PROCESSOR_CONTAINER",
            "class_name": "LedgerProcessorContainer",
        })
        cfg["migrations"].append({
            "tag": "v2",
            "new_sqlite_classes": ["LedgerProcessorContainer"],
        })
    if env.get("ENGINE_LOCATION_HINT"):
        require(env["ENGINE_LOCATION_HINT"] == "weur", "engine placement")
        cfg["vars"]["ENGINE_LOCATION_HINT"] = "weur"
    if env.get("INGESTION_QUEUE"):
        queue = env["INGESTION_QUEUE"]
        require(queue == env["WORKER"] + "-ingestion", "candidate queue name")
        require(env.get("PROCESSOR_MODE") == "cloudflare", "isolated processor")
        cfg["queues"] = {
            "producers": [{"binding": "INGESTION_QUEUE", "queue": queue}],
            "consumers": [{
                "queue": queue, "max_batch_size": 1, "max_batch_timeout": 1,
                "max_concurrency": 2, "max_retries": 3, "retry_delay": 30,
            }],
        }
    if env.get("OBSERVABILITY_ENABLED") == "1":
        cfg["observability"] = {"enabled": True}
    cfg["routes"] = [{"pattern": host, "custom_domain": True}]
    return cfg


def separate(old, new):
    left, right = (set(x["namespaces"].values()) for x in (old, new))
    require(len(left) >= 3 and len(right) >= 3 and left.isdisjoint(right), "DO namespaces")


def inventory(base, env, cfg):
    baseline, old = cloud(base, json.loads(CONFIG.read_text()))
    report, new = cloud(env, cfg)
    separate(old, new)
    require(all(baseline[k] == "match" for k in ("host", "bucket", "workflow", "audience")),
            "serving identity")
    return report, new


def verify(base, env):
    cfg = configure(base, env)
    report, _ = inventory(base, env, cfg)
    require(report.pop("editor") == "disabled", "editor")
    require(all(v == "match" for v in report.values()), "release inventory")
    from evals.pool import inspect

    check_pool(inspect(env["DATABASE_URL"]))
    return cfg


def check_pool(result):
    require(result["restricted"] and result["transaction"] and result["version"] // 10000 == 17,
            "expected non-owner PG17 transaction pooler")


def deploy(base, cfg, env):
    from evals.pool import inspect
    from evals.release import revision, wrangler

    sha = revision()
    require(env["REVISION"] == sha, "release revision")
    pool = inspect(env["DATABASE_URL"])
    require(pool["version"] // 10000 == 17 and all(pool["schema"].values()), "database")
    message = "candidate " + sha
    wrangler(cfg, env, message, dry=True)
    wrangler(cfg, env, message)
    _, observed = cloud(env, cfg)
    require(observed.get("version") and observed["version"] != env["VERSION"], "new version")
    verify(base, {**env, "VERSION": observed["version"], "MESSAGE": message,
                  "DIGEST": env["ENGINE_IMAGE"].split("@")[1]})
    print("PASS: changed version, release annotation and engine digest. Refresh private pins.")


def main(action):
    base = serving(os.environ["SERVING_ENV"])
    env = dotenv_values(os.environ["CANDIDATE_ENV"], interpolate=False)
    cfg = verify(base, env)
    require(__debug__, "assertions required")
    if action == "verify":
        require("REHEARSE_DELIVERY" in cfg["vars"], "delivery rehearsal must be enabled")
        from evals.proof import acceptance

        return acceptance(env)
    if action == "rollback":
        from evals.revert import revert

        return revert(base, cfg, env)
    if action == "migrate":
        from evals.owner import apply

        return apply(env)
    if action == "deploy":
        return deploy(base, cfg, env)
    require(action == "preflight", "action")
    print("PASS: distinct pre-provisioned resources and pinned release")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        message = str(exc)
        sys.exit(message if message.startswith("blocked: ") else "blocked: configuration or service")
