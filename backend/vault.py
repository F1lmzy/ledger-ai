"""Owner-only encrypted media. Keys and the live high-water mark are NOT backup inputs."""
import json
import os
import stat
from pathlib import Path

import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg.rows import dict_row

from backend import ops


def key(domain):
    path = Path(os.environ[f"LEDGER_{domain}_KEY"])
    mode = path.stat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o077:
        raise PermissionError("Private key file required")
    raw = path.read_bytes()
    if domain == "CONTROL" and "LEDGER_BACKUP_KEY" in os.environ:
        if raw == Path(os.environ["LEDGER_BACKUP_KEY"]).read_bytes():
            raise ValueError("Use independent keys")
    if len(raw) != 32:
        raise ValueError("Expected 32 random bytes")
    return AESGCM(raw)


def encode(value):
    return json.dumps(value, default=str, sort_keys=True).encode()


def seal(cipher, name, raw):
    nonce = os.urandom(12)
    return nonce + cipher.encrypt(nonce, raw, name.encode())


def decrypt(cipher, name, raw):
    return cipher.decrypt(raw[:12], raw[12:], name.encode())


async def export(db, path):
    state = await ops.control(db)
    raw = seal(key("CONTROL"), "controls-v1", encode(state))
    with path.open("xb") as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    return state["head"]


def latest():
    # Separate read-only connection to the fenced authoritative control primary.
    with psycopg.connect(os.environ["LEDGER_WITNESS_DSN"], connect_timeout=8,
                         row_factory=dict_row) as db:
        row = db.execute("SELECT lineage,revision,stamp FROM public.recovery_head").fetchone()
    if not row:
        raise ValueError("Unknown latest control revision")
    return json.loads(encode(row))


def current(path, backup_head):
    state = json.loads(decrypt(key("CONTROL"), "controls-v1", path.read_bytes()))
    head = state["head"]
    if not head or head != latest():
        raise ValueError("Unknown or stale controls")
    if head["lineage"] != backup_head["lineage"] or head["revision"] < backup_head["revision"]:
        raise ValueError("Control history mismatch")
    if head["revision"] == backup_head["revision"] and head != backup_head:
        raise ValueError("Divergent controls")
    return state
