import asyncio
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from backend import ops


def test_schema_hash_inventory():
    # A new digest column or foreign key requires a retention decision.
    schema = "\n".join(p.read_text().lower() for p in Path("migrations").glob("*.sql"))
    columns = set()
    for table, body in re.findall(r"create table if not exists (\w+)\s*\((.*?)\n\);", schema, re.S):
        for col in re.findall(r"^\s*(\w*sha256|digest)\s+text", body, re.M):
            columns.add(f"{table}.{col}")
    assert columns == {
        "documents.original_blob_sha256", "document_versions.blob_sha256",
        "blobs.sha256", "clause_anchors.text_sha256", "distribution_previews.digest",
        "upload_tickets.digest", "blob_leases.digest",
    }
    assert schema.count("references blobs") == 2


def test_retained_references():
    keys = [str(i) * 64 for i in range(6)]
    db = MagicMock()
    rows = AsyncMock()
    rows.fetchall.return_value = [{"digest": keys[0]}, {"digest": keys[1]}]
    db.execute = AsyncMock(return_value=rows)
    projection = dict(
        inventory=dict(artifacts=[keys[2]], pages=[dict(doclang_sha256=keys[3])]),
        spans=[dict(locator=dict(crop_blob_sha256=keys[4]), quote=keys[5])],
    )
    cur = db.cursor.return_value.__aenter__.return_value
    cur.execute = AsyncMock()
    cur.__aiter__.return_value = [{"projection": json.dumps(projection).encode()}]
    assert asyncio.run(ops.references(db)) == set(keys[:5])
    query = db.execute.call_args.args[0]
    for name in ("original_blob_sha256", "document_versions", "upload_tickets"):
        assert name in query


def test_key_isolation(tmp_path, monkeypatch):
    import pytest
    from backend import vault

    path = tmp_path / "secret"
    path.write_bytes(b"x" * 32)
    monkeypatch.setenv("LEDGER_BACKUP_KEY", str(path))
    monkeypatch.setenv("LEDGER_CONTROL_KEY", str(path))
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        vault.key("BACKUP")
    path.chmod(0o600)
    with pytest.raises(ValueError, match="independent"):
        vault.key("CONTROL")
