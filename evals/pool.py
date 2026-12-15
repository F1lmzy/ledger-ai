"""Engine-side read-only positive and negative controls. DSN via stdin only."""
import json
import sys

import psycopg

from backend.catalog import COLUMNS, capabilities
from backend.pooler import project, secure


def inspect(dsn):
    url = secure(dsn, project(dsn))
    try:
        with psycopg.connect(url, sslrootcert="/nonexistent/test-ca", connect_timeout=8):
            raise RuntimeError("negative CA accepted")
    except psycopg.OperationalError as exc:
        if "test-ca" not in str(exc):
            raise

    with psycopg.connect(url, connect_timeout=8, prepare_threshold=None) as conn:
        for _ in range(8):
            with conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                if conn.execute("SELECT %s::int", (1,)).fetchone() != (1,):
                    raise RuntimeError("repeat failed")
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            schema = capabilities({x for x, in conn.execute(COLUMNS)})
            login, unsafe = conn.execute("""
                SELECT current_user, rolsuper OR rolbypassrls OR
                    pg_has_role(current_user, (SELECT relowner FROM pg_class
                        WHERE oid='public.assignments'::regclass), 'MEMBER')
                FROM pg_roles WHERE rolname=current_user
            """).fetchone()
            role = psycopg.conninfo.conninfo_to_dict(url)["user"].split(".")[0]
            restricted = login == role and not unsafe
        return dict(version=conn.info.server_version, transaction=conn.info.port == 6543,
                    repeated=8, negative_ca=True, restricted=restricted, schema=schema)


if __name__ == "__main__":
    try:
        print(json.dumps(inspect(sys.stdin.read().strip())))
    except Exception:
        sys.exit("pool probe unavailable")
