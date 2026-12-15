"""Same-host simulation, real PostgreSQL clusters and separate local volumes."""
import asyncio
import hashlib
import os
import time
from pathlib import Path

import pytest

from backend import backup, restore, retention, vault
from evals.phase3 import command, main, op, ops, sql, upload


def approval(client):
    from evals.lifecycle import word

    response = client.post("/api/matters", json={"name": "Approved fixture"})
    mid = response.raise_for_status().json()["matter"]["id"]
    target = upload(client, mid, word("Notice is required."))
    doc = "/api/documents/" + target["id"]
    state = client.get(doc + "/readiness").raise_for_status().json()
    assert not state["blockers"], state["blockers"]
    request = dict(fingerprint=state["fingerprint"], disposition="accept_all_inline_revisions")
    preview = client.post(doc + "/distribution-preview", json=request).raise_for_status()
    key = preview.headers["X-Preview"]
    digest = hashlib.sha256(preview.content).hexdigest()
    client.post(doc + "/approve", json=dict(preview=key, digest=digest)).raise_for_status()
    return mid, doc, key, digest


class Drill:
    def capture(self, root, pg, partner, alder):
        from evals.lifecycle import word

        for domain in ("BACKUP", "CONTROL"):
            key = root / domain
            key.write_bytes(os.urandom(32))
            key.chmod(0o600)
            os.environ[f"LEDGER_{domain}_KEY"] = str(key)
        os.environ["LEDGER_WITNESS_DSN"] = os.environ["DATABASE_URL"]
        self.approved = approval(partner)
        self.changed = approval(partner)
        sql("UPDATE ownership SET held=false WHERE matter_id=%s", (alder,))
        self.images = [command("inspect", "-f", "{{.Image}}", pg).decode().strip()]
        self.before = sql("SELECT count(*) FROM document_versions")[0][0]
        self.stale = root / "old"
        op(vault.export, self.stale)

        def dump(snapshot):
            return command("exec", pg, "pg_dump", "-U", "ledger", "-Fc",
                           "--snapshot", snapshot, "ledger")

        sets = root / "sets"
        sets.mkdir()
        self.folder = op(backup.capture, ops.blob_store(), sets, self.images, 1, dump)
        assert backup.monitor(sets)["verified"] == 1
        sql("UPDATE ownership SET held=true WHERE matter_id=%s", (alder,))
        head = vault.latest()
        upload(partner, self.changed[0], word("Not in this snapshot."), "source_docx")
        assert head != vault.latest()

    def load(self, raw):
        command("exec", "-i", self.target, "pg_restore", "-U", "ledger", "-e",
                "--no-owner", "--no-acl", "-1", "-d", "ledger", data=raw)

    def restore(self, root, partner, alder):
        # Simulated cut: all source document and control writes have stopped.
        cut = time.time()
        control = root / "latest"
        op(vault.export, control)
        final = sql("SELECT count(*) FROM document_versions")[0][0]
        address = command("port", self.target, "5432/tcp")
        port = address.decode().strip().split(":")[-1]
        os.environ.update(DATABASE_URL=f"postgresql://ledger:ledger@127.0.0.1:{port}/ledger",
                          BLOB_ROOT=str(root / "replacement"))
        store = ops.blob_store()

        def attempt(path):
            return asyncio.run(restore.restore(self.folder, path, self.images, store, self.load))

        with pytest.raises(ValueError, match="stale"):
            attempt(self.stale)
        key = Path(os.environ["LEDGER_BACKUP_KEY"])
        key.rename(root / "offline")
        with pytest.raises(FileNotFoundError):
            attempt(control)
        (root / "offline").rename(key)
        start = time.monotonic()
        self.report = attempt(control)
        snapshot = backup.manifest(self.folder, vault.key("BACKUP"))["started"]
        self.report.update(
            snapshot_to_cut_s=round(cut - snapshot, 3),
            actions=["directory and hold review", "fresh service credentials",
                     "independent host and bucket drill", "operator cutover"],
        )
        self.report["simulation"] = "same host, separate PostgreSQL and local volume"
        restored = sql("SELECT count(*) FROM document_versions")[0][0]
        self.report.update(snapshot_versions=self.before, restored_versions=restored)
        assert restored == self.before and final - restored == 1
        self.report["lost_versions"] = final - restored
        assert self.report["reconciled"] == 2
        with pytest.raises(ValueError, match="fresh bucket"):
            attempt(control)
        return start, store

    def check(self, client, alder, done):
        assert sql("SELECT held FROM ownership WHERE matter_id=%s", (alder,)) == [(True,)]
        assert not sql("SELECT FROM editor_sessions")
        assert sql("SELECT count(*) FROM audit_log WHERE action='published' AND resource=%s",
                   (done,)) == [(1,)]
        _, old, stale, _ = self.changed
        assert client.get(old + "/readiness").json()["status"] == "superseded"
        assert client.get(old + "/approved/" + stale).status_code == 409
        _, doc, key, digest = self.approved
        assert client.get(doc + "/readiness").json()["status"] == "approved"
        pdf = client.get(doc + "/approved/" + key).raise_for_status()
        assert hashlib.sha256(pdf.content).hexdigest() == digest

    def finish(self):
        assert op(restore.clearance)["fresh"]
        self.report["checks"] = "fresh, denied, held, approved, superseded, published once"

    def erase(self, alder):
        sql("UPDATE organizations SET retention_days=0 WHERE org='Alder'")
        sql("UPDATE blob_leases SET expires=now()-interval '1 minute'")
        assert not op(retention.batch, "Alder", 0)["preview"]
        sql("DELETE FROM assignments WHERE matter_id=%s", (alder,))
        assert op(retention.batch, "Alder", 0, 1, True)["erased"] == 1


if __name__ == "__main__":
    drill = Drill()
    drill.target = command("run", "--rm", "-d", "-e", "POSTGRES_USER=ledger", "-e",
                           "POSTGRES_PASSWORD=ledger", "-p", "127.0.0.1::5432",
                           "pgvector/pgvector:pg16").decode().strip()
    try:
        main(drill)
    finally:
        command("stop", drill.target)
