import pytest
from evals.owner import credentials, client_environment


def test_owner_separation():
    ref = "a" * 20
    dsn = "postgresql://{}." + ref + ":a%40b@region.pooler.supabase.com:{}/postgres"
    env = dict(PROJECT=ref, OWNER_URL=dsn.format("owner", 5432),
               DATABASE_URL=dsn.format("runtime", 6543))
    owner, role = credentials(env)
    assert role == "runtime"
    assert client_environment(owner)["PGDATABASE"] == "postgres"
    assert client_environment(owner)["PGPASSWORD"] == "a@b"
    for bad in (dsn.format("runtime", 5432), dsn.format("owner", 6543),
                env["OWNER_URL"].replace(ref, "b" * 20)):
        with pytest.raises(ValueError):
            credentials({**env, "OWNER_URL": bad})
