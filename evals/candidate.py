"""Resolve a pre-provisioned isolated target. No create-on-miss."""
import json
import os
import re
import sys
from urllib.parse import urlsplit

from dotenv import dotenv_values
from psycopg.conninfo import conninfo_to_dict

from evals.inventory import CONFIG, cloud, serving


def require(ok, gate):
    if not ok:
        raise ValueError("blocked: " + gate)


def project(dsn):
    db = conninfo_to_dict(dsn)
    require(not set(db) - {"user", "password", "dbname", "host", "port", "sslmode", "sslrootcert"},
            "unexpected connection override")
    require(re.fullmatch(r"[a-z0-9-]+\.pooler\.supabase\.com", db["host"])
            and db["dbname"] == "postgres", "single Supabase pooler")
    role, ref = db["user"].split(".")
    require(role and re.fullmatch("[a-z0-9]{20}", ref), "project reference")
    return ref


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
    cfg["routes"] = [{"pattern": host, "custom_domain": True}]
    return cfg


def separate(old, new):
    left, right = (set(x["namespaces"].values()) for x in (old, new))
    require(len(left) == len(right) == 3 and left.isdisjoint(right), "DO namespaces")


def verify(base, env):
    cfg = configure(base, env)
    baseline, old = cloud(base, json.loads(CONFIG.read_text()))
    report, new = cloud(env, cfg)
    separate(old, new)
    require(all(baseline[k] == "match" for k in ("host", "bucket", "workflow", "audience")),
            "serving identity")
    require(report.pop("editor") == "disabled", "editor")
    require(all(v == "match" for v in report.values()), "release inventory")
    return cfg


def main(action):
    base = serving(os.environ["SERVING_ENV"])
    env = dotenv_values(os.environ["CANDIDATE_ENV"], interpolate=False)
    verify(base, env)
    require(action == "preflight", "action")
    print("PASS: distinct pre-provisioned resources and pinned release")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        message = str(exc)
        sys.exit(message if message.startswith("blocked: ") else "blocked: configuration or service")
