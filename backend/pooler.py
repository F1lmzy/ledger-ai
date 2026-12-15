"""Supabase pooler configuration shared by the candidate and operator probes."""
import re
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict, make_conninfo

CA = Path(__file__).resolve().parent / "certs/supabase-ca.crt"


def project(dsn):
    db = conninfo_to_dict(dsn)
    allowed = {"user", "password", "dbname", "host", "port", "sslmode", "sslrootcert"}
    if set(db) - allowed or db["dbname"] != "postgres":
        raise ValueError("unexpected connection override")
    if not re.fullmatch(r"[a-z0-9-]+\.pooler\.supabase\.com", db["host"]):
        raise ValueError("expected single Supabase pooler")
    role, ref = db["user"].split(".")
    if not role or not re.fullmatch("[a-z0-9]{20}", ref):
        raise ValueError("invalid project reference")
    return ref


def secure(dsn, expected):
    if project(dsn) != expected:
        raise ValueError("wrong project")
    return make_conninfo(dsn, sslmode="verify-full", sslrootcert=str(CA))
