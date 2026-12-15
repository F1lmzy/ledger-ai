"""Opt-in release of the existing synthetic editor pilot. Never bootstrap or promote."""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from dotenv import dotenv_values

from backend.catalog import COLUMNS, capabilities
from evals.candidate import check_pool, configure, inventory, require
from evals.inventory import OFFICE, REQUIRED, record, serving
from evals.owner import credentials
from evals.pool import inspect
from evals.proof import control, release
from evals.release import pin, revision, wrangler

REMOTE = set("""ALLOW_REMOTE_POLICY ADVISORY_REMOTE_KEY ADVISORY_REMOTE_MICROS_PER_TOKEN
DURABLE_OCR_REMOTE_HOST DURABLE_OCR_REMOTE_PATH DURABLE_OCR_REMOTE_REVISION
DURABLE_OCR_REMOTE_KEY DURABLE_OCR_REMOTE_MICROS_PER_TOKEN DURABLE_OCR_HTTP_TIMEOUT
DURABLE_OCR_CALL_TIMEOUT DURABLE_OCR_CROSSCHECK_KEY DURABLE_OCR_CROSSCHECK_MODEL
DURABLE_OCR_CROSSCHECK_REVISION""".split())
CHECKS = ("synthetic_only", "access_source_socket_callback", "cache_revocation", "licensing",
          "provider_disclosure_and_cost", "secret_values", "region", "images", "rollback",
          "recovery_and_fence")
IMAGES = {"ENGINE_IMAGE": "ENGINE_CONTAINER", "PROCESSOR_IMAGE": "PROCESSOR_CONTAINER",
          "OFFICE_IMAGE": "ONLYOFFICE_CONTAINER"}
MIGRATION = Path("migrations/011_ingestion.sql")


def configure_editor(base, env, digest):
    require(env["WORKER"] == env["BUCKET"] == "ledger-ai-cand", "candidate only")
    require(env["PROCESSOR_MODE"] == "cloudflare", "Cloudflare processor")
    require(env["PUBLIC_URL"] == "https://ledger-cand.srirajkavin.com" and
            env["ONLYOFFICE_PUBLIC_URL"] == "https://office-cand.srirajkavin.com" and
            env["ONLYOFFICE_PUBLIC_URL"] != base["PUBLIC_URL"], "editor origins")
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "target digest")
    target = dict(env, INGESTION_QUEUE=env["WORKER"] + "-ingestion", ENGINE_LOCATION_HINT="weur")
    for key in ("ENGINE_IMAGE", "PROCESSOR_IMAGE"):
        repo, _ = env[key].split("@")
        require(repo.split("/")[-1].startswith(env["WORKER"] + "-"), "candidate repository")
        target[key] = repo + "@" + digest
    cfg = configure(base, target)
    office = urlsplit(env["ONLYOFFICE_PUBLIC_URL"]).hostname
    cfg["routes"].append(dict(pattern=office, custom_domain=True))
    cfg["keep_vars"] = True
    require(not cfg["workers_dev"] and not cfg["preview_urls"], "private routes")
    return pin(cfg, target), target


def check_bindings(report, live, cfg):
    require(report.get("editor") == "match", "complete editor bindings")
    require(all(v == "match" for v in report.values()), "release inventory")
    names = set(live["secret_names"])
    require(names == REQUIRED | OFFICE | REMOTE | {"PROCESSOR_TOKEN"}, "review secret inventory")
    require(not names.intersection(cfg["vars"]), "secret override")
    require(len(set(live["namespaces"].values())) == 4, "candidate namespaces")
    allowed = names | set(cfg["vars"]) | set(live["namespaces"])
    allowed.update(("DRAFTING_WORKFLOW", "ASSETS", "INGESTION_QUEUE"))
    require(set(live["binding_types"]) <= allowed, "unreviewed binding")


def check_resources(get, env, cfg, live):
    domains = sorted(d["hostname"] for d in get("/workers/domains")
                     if d["service"] == env["WORKER"] and d["enabled"])
    require(domains == sorted(d["pattern"] for d in cfg["routes"]), "editor domain inventory")
    subdomain = get("/workers/scripts/" + env["WORKER"] + "/subdomain")
    require(subdomain["enabled"] is False and subdomain["previews_enabled"] is False, "public preview")
    apps = get("/containers/applications")
    for key, binding in IMAGES.items():
        ns = live["namespaces"][binding]
        images = [a["configuration"]["image"] for a in apps
                  if (a.get("durable_objects") or {}).get("namespace_id") == ns]
        require(images == [env[key]], "live " + key)


def discover(base, env, cfg):
    report, live = inventory(base, env, cfg)
    check_bindings(report, live, cfg)
    with control(env) as api:
        def get(path):
            return api.get(path).raise_for_status().json()["result"]

        check_resources(get, env, cfg, live)
    check_pool(inspect(env["DATABASE_URL"]))
    return live


def scope(env, cfg, live, sha):
    root = Path("frontend/dist")
    require((root / "index.html").is_file(), "build frontend")
    assets = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in sorted(root.rglob("*")) if path.is_file()}
    return dict(profile="synthetic-editor-v1", revision=sha, baseline=release(env),
                rollback_images={k: env[k] for k in IMAGES}, configuration=cfg, assets=assets,
                migration=hashlib.sha256(MIGRATION.read_bytes()).hexdigest(),
                namespaces=live["namespaces"], bindings=live["binding_types"])


def approval(path, expected):
    path = Path(path).resolve()
    require(not path.is_relative_to(Path.cwd()) and path.is_file() and
            path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o077, "private review")
    review = json.loads(path.read_text())
    require(review["scope"] == expected, "release changed since review")
    reviewers = {review[k].strip().casefold() for k in ("operator", "security_reviewer")}
    require(len(reviewers) == 2 and all(reviewers), "operator and security review")
    require(all(review["checks"].get(k) is True for k in CHECKS), "incomplete review")
    now = time.time()
    require(now < review["expires_unix"] <= now + 86400, "approval window")


def check_queue(env, name, active=False):
    with control(env) as api:
        result = api.get("/queues", params={"name": name}).raise_for_status().json()["result"]
        queues = [q for q in result if q["queue_name"] == name]
        require(len(queues) == 1, "pre-provision isolated queue")
        queue = api.get("/queues/" + queues[0]["queue_id"]).raise_for_status().json()["result"]
    require(queue["queue_name"] == name, "queue identity")
    for key in ("producers", "consumers"):
        owners = [entry.get("script") or entry.get("service") for entry in queue[key]]
        require(queue[key + "_total_count"] == len(owners), "incomplete queue inventory")
        require(owners == ([env["WORKER"]] if active else []), "queue ownership")
    if active:
        settings = queue["consumers"][0]["settings"]
        require(settings["max_concurrency"] == 6 and settings["batch_size"] == 1, "consumer limits")


def database(env, migrate=False, preflight=False):
    require(env.get("DRAINED_PROJECT") == env.get("RESTORE_TESTED_PROJECT") == env["PROJECT"],
            "drain and tested restore")
    owner, role = credentials(env)
    with psycopg.connect(owner, connect_timeout=8) as db:
        db.read_only = not migrate
        require(db.info.server_version // 10000 == 17, "owner PG17")
        db.execute("SET LOCAL search_path = pg_catalog, public")
        db.execute("SET LOCAL lock_timeout='3s'")
        db.execute("SET LOCAL statement_timeout='30s'")
        if migrate:
            db.execute("LOCK TABLE public.upload_tickets IN ACCESS EXCLUSIVE MODE")
        before = migrate
        if preflight:
            before = not capabilities({name for name, in db.execute(COLUMNS)})["011"]
        verify_database(db, role, before)
        if migrate:
            db.execute(MIGRATION.read_text())
            verify_database(db, role, False)


def verify_database(db, role, before):
    columns = {name for name, in db.execute(COLUMNS)}
    caps = capabilities(columns)
    require([k for k, ok in caps.items() if not ok] == (["011"] if before else []), "schema baseline")
    indexes, = db.execute("""SELECT count(*) FROM pg_indexes WHERE schemaname='public'
        AND tablename='upload_tickets' AND indexname IN ('ingestion_due','ingestion_progress')""").fetchone()
    if before:
        require(not any(k.startswith("upload_tickets.ingest_") for k in columns), "partial migration")
    require(indexes == (0 if before else 2), "ingestion indexes")
    busy, allowed = db.execute("""SELECT
        EXISTS(SELECT FROM public.editor_sessions WHERE status<>2 AND expires>now()) OR
        EXISTS(SELECT FROM public.upload_tickets WHERE result IS NULL AND expires>now()) OR
        EXISTS(SELECT FROM public.workflow_runs WHERE status IN ('QUEUED','RUNNING','PAUSED')),
        has_table_privilege(%(r)s,'public.upload_tickets','SELECT') AND
        has_table_privilege(%(r)s,'public.upload_tickets','INSERT') AND
        has_table_privilege(%(r)s,'public.upload_tickets','UPDATE') AND
        NOT has_table_privilege(%(r)s,'public.upload_tickets','DELETE,TRUNCATE')""", {"r": role}).fetchone()
    require(not busy and allowed, "active work or unsafe grants")


def run(action, base, env, digest, path):
    require(action in ("review", "preflight", "migrate", "deploy"), "editor release action")
    sha = revision()
    cfg, target = configure_editor(base, env, digest)
    live = discover(base, env, cfg)
    plan = scope(env, cfg, live, sha)
    message = "candidate " + sha
    wrangler(cfg, target, message, dry=True)
    if action == "review":
        record(path, dict(scope=plan, operator="", security_reviewer="", expires_unix=0,
                          checks=dict.fromkeys(CHECKS, False)))
        print("Review draft only. No approval, migration or deployment.")
        return

    active_before = "INGESTION_QUEUE" in live["binding_types"]
    approval(path, plan)
    check_queue(env, target["INGESTION_QUEUE"], active=active_before)
    database(env, migrate=action == "migrate", preflight=action == "preflight")
    if action != "deploy":
        print("PASS: editor " + action + "; no Worker deployment")
        return

    require(scope(env, cfg, discover(base, env, cfg), revision()) == plan, "release drift")
    check_queue(env, target["INGESTION_QUEUE"], active=active_before)
    database(env)
    approval(path, plan)
    wrangler(cfg, target, message)
    verify_deployment(base, target, cfg, plan, message, digest)


def verify_deployment(base, target, cfg, plan, message, digest):
    from evals.inventory import cloud

    _, after = cloud(target, cfg)
    require(after.get("version") and after["version"] != target["VERSION"], "new version")
    updated = dict(target, VERSION=after["version"], DIGEST=digest, MESSAGE=message)
    live = discover(base, updated, cfg)
    require(live["namespaces"] == plan["namespaces"], "namespace drift")
    expected = {**plan["bindings"], "INGESTION_QUEUE": "queue", "ENGINE_LOCATION_HINT": "plain_text"}
    require(live["binding_types"] == expected, "binding drift")
    check_queue(updated, target["INGESTION_QUEUE"], active=True)
    print("PASS: release inventory. Keep fenced for hosted checks and pin refresh.")


if __name__ == "__main__":
    try:
        run(sys.argv[1], serving(os.environ["SERVING_ENV"]),
            dotenv_values(os.environ["CANDIDATE_ENV"], interpolate=False),
            os.environ["EDITOR_DIGEST"], os.environ["EDITOR_REVIEW"])
    except Exception as exc:
        error = str(exc) if str(exc).startswith("blocked: ") else "blocked: configuration or service"
        sys.exit(error + "; verify live state before retrying any write")
