"""Operator-only commands. Use the owner DSN, never expose these through HTTP."""

import argparse
import asyncio
import json
import os
import re
from pathlib import Path
from uuid import UUID

from backend.access import audit
from backend.core.storage import LocalBlobStore, blob_store
from backend.core.storage.blobs import verify
from backend.core.storage.ledger import one
from backend.workflows.runner import connect

ELIGIBLE = """SELECT matter_id,org FROM ownership JOIN workspaces USING(matter_id)
JOIN organizations USING(org) WHERE NOT held AND retention_days IS NOT NULL
AND updated_at < now() - make_interval(days=>retention_days)
AND NOT EXISTS (SELECT 1 FROM workflow_runs r WHERE r.matter_id=ownership.matter_id
                AND status IN ('RUNNING','QUEUED','PAUSED'))
AND NOT EXISTS (SELECT 1 FROM upload_tickets t WHERE t.matter_id=ownership.matter_id
                AND expires>now() AND result IS NULL)"""


async def provision(db, org, subject, name, admin):
    issuer = os.environ["ACCESS_ISSUER"]
    await db.execute(
        "INSERT INTO organizations(org) VALUES (%s) ON CONFLICT DO NOTHING", (org,)
    )
    row = await one(
        db,
        """INSERT INTO principals(issuer,subject,display_name) VALUES (%s,%s,%s)
        ON CONFLICT(issuer,subject) DO UPDATE SET display_name=excluded.display_name RETURNING principal""",
        issuer,
        subject,
        name,
    )
    await db.execute(
        """INSERT INTO memberships(org,principal,administrator) VALUES (%s,%s,%s)
        ON CONFLICT(org,principal) DO UPDATE SET administrator=excluded.administrator""",
        (org, row["principal"], admin),
    )
    await audit(
        db,
        "membership.admin" if admin else "membership.member",
        row["principal"],
        org=org,
    )
    return row


async def adopt(db, org, mid, lead):
    if await one(
        db, "SELECT 1 FROM audit_log WHERE matter_id=%s AND action='erased'", mid
    ):
        raise ValueError("Cannot adopt a deleted matter")
    await db.execute("INSERT INTO ownership(matter_id,org) VALUES (%s,%s)", (mid, org))
    grant = await one(
        db,
        """INSERT INTO assignments(matter_id,org,principal,role)
        VALUES (%s,%s,%s,'lead') RETURNING grant_id""",
        mid,
        org,
        lead,
    )
    # Never invent a historical actor. Pending Phase 2 work needs explicit sponsorship.
    await db.execute(
        """UPDATE run_snapshots SET initiator=%s,grant_id=%s,dispatched_at=NULL,
        generation=generation+1 FROM workflow_runs WHERE id=run_id AND matter_id=%s
        AND status IN ('RUNNING','QUEUED') AND initiator IS NULL""",
        (lead, grant["grant_id"], mid),
    )
    await audit(db, "adopt.sponsor", lead, mid=mid, org=org)


async def purge(db, mid):
    # Lock workspace and policy together; blocked/changed matters must be previewed again.
    # Serialize with grant-locked writes before taking a fresh eligibility snapshot.
    await db.execute(
        "SELECT principal FROM assignments WHERE matter_id=%s FOR UPDATE", (mid,)
    )
    row = await one(db, ELIGIBLE + " AND ownership.matter_id=%s FOR UPDATE", mid)
    if not row:
        return False
    for sql in (
        "DELETE FROM upload_tickets WHERE matter_id=%s",
        "DELETE FROM run_events WHERE workflow_id IN (SELECT workflow_id FROM workflow_runs WHERE matter_id=%s)",
        "DELETE FROM run_snapshots WHERE run_id IN (SELECT id FROM workflow_runs WHERE matter_id=%s)",
        "DELETE FROM workflow_runs WHERE matter_id=%s",
        "DELETE FROM editor_sessions WHERE base IN (SELECT v.id FROM document_versions v JOIN documents d ON d.id=v.document_id WHERE matter_id=%s)",
        "DELETE FROM version_indexes WHERE version_id IN (SELECT v.id FROM document_versions v JOIN documents d ON d.id=v.document_id WHERE matter_id=%s)",
        "DELETE FROM edit_ledger WHERE document_id IN (SELECT id FROM documents WHERE matter_id=%s)",
        "DELETE FROM workspaces WHERE matter_id=%s",
        "DELETE FROM matters WHERE id=%s",
    ):
        await db.execute(sql, (mid,))
    await audit(db, "erased", mid, mid=mid, org=row["org"])
    return True


async def references(db):
    rows = await (
        await db.execute("""SELECT blob_sha256 AS digest FROM document_versions
        UNION SELECT original_blob_sha256 FROM documents
        UNION SELECT digest FROM upload_tickets WHERE digest IS NOT NULL AND expires>now()""")
    ).fetchall()
    live = {r["digest"] for r in rows}
    async with db.cursor(name="evidence") as cur:
        cur.itersize = 1
        await cur.execute("SELECT projection FROM version_indexes")
        async for row in cur:
            # Includes Phase 2 crop and raw DocLang references, not arbitrary quoted hashes.
            for digest in re.findall(
                rb'"(?:crop_blob_sha256|doclang_sha256)"\s*:\s*"([a-f0-9]{64})"',
                row["projection"],
            ):
                live.add(digest.decode())
            if b'"artifacts":' in row["projection"]:
                live.update(
                    json.loads(row["projection"])["inventory"].get("artifacts", [])
                )
    return live


def objects(store):
    if isinstance(store, LocalBlobStore):
        return {
            p.name for p in store.root.iterdir() if re.fullmatch("[a-f0-9]{64}", p.name)
        }
    pages = store.client.get_paginator("list_objects_v2").paginate(Bucket=store.bucket)
    return {
        o["Key"]
        for page in pages
        for o in page.get("Contents", [])
        if re.fullmatch("[a-f0-9]{64}", o["Key"])
    }


async def collect(db, store, apply=False):
    await db.execute("SELECT pg_advisory_xact_lock(38004)")
    live = await references(db)
    leases = await (
        await db.execute("SELECT digest FROM blob_leases WHERE expires>now()")
    ).fetchall()
    candidates = objects(store) - live - {r["digest"] for r in leases}
    if apply:
        await db.execute("DELETE FROM upload_tickets WHERE expires<=now()")
        await db.execute("DELETE FROM blob_leases WHERE expires<=now()")
        for key in sorted(candidates):
            await db.execute("DELETE FROM blobs WHERE sha256=%s", (key,))
            if isinstance(store, LocalBlobStore):
                (store.root / key).unlink(missing_ok=True)
            else:
                store.client.delete_object(Bucket=store.bucket, Key=key)
        await audit(db, "gc")
    return {"referenced": len(live), "eligible": len(candidates), "applied": apply}


async def status(db):
    rows = await (
        await db.execute("""SELECT run_id,correlation,status,checkpoint,generation,
        round(extract(epoch FROM now()-created_at)) AS age_s,
        round(extract(epoch FROM dispatched_at-created_at)) AS dispatch_s,
        now()-updated_at > interval '12 minutes' OR
        (dispatched_at IS NULL AND now()-created_at>interval '60 seconds') AS alert
        FROM run_snapshots JOIN workflow_runs ON id=run_id
        WHERE status IN ('QUEUED','RUNNING','FAILED') ORDER BY created_at DESC LIMIT 100""")
    ).fetchall()
    pulse = await one(
        db,
        "SELECT max(last_seen)>now()-interval '45 seconds' AS healthy FROM worker_pulse",
    )
    return {"temporal": pulse["healthy"], "jobs": rows}


async def reconcile(db):
    rows = await (
        await db.execute("""UPDATE run_snapshots s SET dispatched_at=NULL,generation=generation+1
        FROM workflow_runs r JOIN ownership o USING(matter_id) JOIN organizations USING(org)
        WHERE s.run_id=r.id AND status IN ('QUEUED','RUNNING') AND initiator IS NOT NULL
        AND provider='offline' RETURNING run_id""")
    ).fetchall()
    for row in rows:
        await audit(db, "redispatch", row["run_id"])
    return len(rows)


async def control(db):
    # Store separately from backup media. An older snapshot cannot prove a later revocation.
    await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    records = {"head": await one(db, "SELECT lineage,revision,stamp FROM recovery_head")}
    for key, query in {
        "grants": "SELECT grant_id,matter_id,org,principal,role FROM assignments",
        "members": """SELECT org,principal,issuer,subject FROM memberships
                      JOIN principals USING(principal)""",
        "owners": "SELECT matter_id,org FROM ownership",
        "approvals": """SELECT preview_id,revision FROM distribution_approvals
            JOIN distribution_previews p ON preview_id=p.id
            JOIN documents d ON d.id=p.document_id JOIN workspaces USING(matter_id)""",
        "admins": "SELECT org,principal FROM memberships WHERE administrator",
        "held": "SELECT matter_id FROM ownership WHERE held",
        "erased": "SELECT matter_id FROM audit_log WHERE action='erased'",
    }.items():
        records[key] = await (await db.execute(query)).fetchall()
    return records


async def guard(db, state):
    # Apply reductions only. Never mint a grant because it appears on a newer system.
    # A backup cannot prove post-snapshot revocation or external charges.
    # Force fresh authorization before any restored workspace can send again.
    await db.execute(
        """UPDATE organizations SET provider='disabled',ocr_provider='offline'
        WHERE provider IN ('private','remote') OR ocr_provider <> 'offline'"""
    )
    await db.execute(
        """DELETE FROM assignments g WHERE NOT EXISTS
        (SELECT FROM jsonb_to_recordset(%s::jsonb)
         AS a(grant_id uuid,matter_id uuid,org text,principal uuid,role text)
         WHERE (g.grant_id,g.matter_id,g.org,g.principal,g.role)
             = (a.grant_id,a.matter_id,a.org,a.principal,a.role))""",
        (json.dumps(state["grants"]),),
    )
    await db.execute(
        """DELETE FROM memberships m WHERE NOT EXISTS
        (SELECT FROM jsonb_to_recordset(%s::jsonb)
         AS a(org text,principal uuid,issuer text,subject text)
         JOIN principals USING(principal,issuer,subject)
         WHERE (m.org,m.principal)=(a.org,a.principal))""",
        (json.dumps(state["members"]),),
    )
    await db.execute(
        """DELETE FROM ownership o WHERE NOT EXISTS
        (SELECT FROM jsonb_to_recordset(%s::jsonb) AS a(matter_id uuid,org text)
         WHERE (o.matter_id,o.org)=(a.matter_id,a.org))""",
        (json.dumps(state["owners"]),),
    )
    await db.execute(
        """UPDATE memberships m SET administrator=false WHERE NOT EXISTS
        (SELECT FROM jsonb_to_recordset(%s::jsonb) AS a(org text,principal uuid)
        WHERE m.org=a.org AND m.principal=a.principal)""",
        (json.dumps(state["admins"]),),
    )
    for row in state["held"]:
        await db.execute(
            "UPDATE ownership SET held=true WHERE matter_id=%s",
            (UUID(row["matter_id"]),),
        )
    for row in state["erased"]:
        mid = UUID(row["matter_id"])
        await db.execute("DELETE FROM ownership WHERE matter_id=%s", (mid,))
        await audit(db, "erased", mid, mid=mid)
    # Preserve history but require a new preview and lead sign-off after lost review changes.
    await db.execute(
        """UPDATE workspaces w SET recovery_epoch=gen_random_uuid() WHERE EXISTS (
            SELECT FROM distribution_approvals a JOIN distribution_previews p ON a.preview_id=p.id
            JOIN documents d ON d.id=p.document_id WHERE d.matter_id=w.matter_id
            AND NOT EXISTS (SELECT FROM jsonb_to_recordset(%s::jsonb)
                AS current_state(preview_id uuid, revision bigint)
                WHERE current_state.preview_id=a.preview_id AND current_state.revision=w.revision))""",
        (json.dumps(state["approvals"]),),
    )
    await db.execute("DELETE FROM editor_sessions")
    await db.execute("DELETE FROM upload_tickets")
    await audit(db, "restore.quarantine")


async def archive(db, store, folder):
    # Run under the same write freeze as pg_dump. Do not treat a partial copy as a backup.
    await db.execute("SELECT pg_advisory_xact_lock_shared(38004)")
    folder.mkdir(mode=0o700)
    keys = await references(db)
    for key in sorted(keys):
        (folder / key).write_bytes(await store.get_bytes(key))
    (folder / "complete.json").write_text(json.dumps(sorted(keys)))
    return {"archived": len(keys)}


async def recover(db, store, folder):
    keys = await references(db)
    if not keys.issubset(json.loads((folder / "complete.json").read_text())):
        raise ValueError("Incomplete backup; do not open service")
    for key in sorted(keys):
        raw = verify((folder / key).read_bytes(), key)
        await store.put_bytes(raw)
        await store.get_bytes(key)
    return {"recovered": len(keys)}


async def run(args):
    async with connect() as db:
        match args.cmd:
            case "archive":
                return await archive(db, blob_store(), args.file)
            case "recover":
                return await recover(db, blob_store(), args.file)
            case "control":
                with args.file.open("x") as out:
                    json.dump(await control(db), out, default=str)
                return True
            case "guard":
                return await guard(db, json.loads(args.file.read_text()))
            case "member":
                return await provision(
                    db, args.org, args.subject, args.name, args.admin
                )
            case "adopt":
                return await adopt(db, args.org, args.mid, args.lead)
            case "retain":
                await db.execute(
                    "UPDATE organizations SET retention_days=%s WHERE org=%s",
                    (args.days, args.org),
                )
                return await audit(db, "retention." + str(args.days), org=args.org)
            case "hold":
                row = await one(
                    db,
                    "UPDATE ownership SET held=%s WHERE matter_id=%s RETURNING org",
                    args.state == "on",
                    args.mid,
                )
                return await audit(
                    db, "hold." + args.state, mid=args.mid, org=row["org"]
                )
            case "preview":
                return await (await db.execute(ELIGIBLE)).fetchall()
            case "erase":
                return await purge(db, args.mid)
            case "gc":
                return await collect(db, blob_store(), args.apply)
            case "verify":
                store = blob_store()
                keys = await references(db)
                for key in keys:
                    await store.get_bytes(key)
                return {"verified": len(keys)}
            case "reconcile":
                return await reconcile(db)
            case "status":
                return await status(db)


def cli():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("preview", "status", "verify", "reconcile"):
        sub.add_parser(cmd)
    for action in ("control", "guard", "archive", "recover"):
        sub.add_parser(action).add_argument("file", type=Path)
    sub.add_parser("gc").add_argument("--apply", action="store_true")
    sub.add_parser("erase").add_argument("mid", type=UUID)
    member = sub.add_parser("member")
    member.add_argument("org")
    member.add_argument("subject")
    member.add_argument("name")
    member.add_argument("--admin", action="store_true")
    adopt_parser = sub.add_parser("adopt")
    adopt_parser.add_argument("org")
    adopt_parser.add_argument("mid", type=UUID)
    adopt_parser.add_argument("lead", type=UUID)
    hold = sub.add_parser("hold")
    hold.add_argument("mid", type=UUID)
    hold.add_argument("state", choices=["on", "off"])
    retain = sub.add_parser("retain")
    retain.add_argument("org")
    retain.add_argument("days", type=int, nargs="?")
    print(json.dumps(asyncio.run(run(parser.parse_args())), default=str))


if __name__ == "__main__":
    cli()
