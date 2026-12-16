"""One grant per matter, pinned for the lifetime of a request, job or editor session."""

import asyncio
import logging
import os
import time
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import unquote
from uuid import UUID, uuid4

import jwt
from fastapi import HTTPException, Request
from psycopg.conninfo import conninfo_to_dict
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from backend import telemetry as tel
from backend.core.storage.ledger import one
from backend.workflows.runner import connect


@dataclass
class Actor:
    principal: UUID
    display_name: str
    org: str
    administrator: bool = False
    expires: float = float("inf")
    grant_id: UUID | None = None
    mid: UUID | None = None
    role: str = ""
    write: bool = False
    service: str = "api"


identity = ContextVar("identity", default=None)
correlation = ContextVar("correlation", default=None)


def actor() -> Actor:
    who = identity.get()
    if who is None:
        raise HTTPException(401)
    return who


def validate_environment():
    if os.getenv("LEDGER_ENV") == "local":
        return
    required = (
        "ACCESS_AUD",
        "DATABASE_URL",
        "R2_BUCKET",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
    )
    if not all(os.getenv(k) for k in required):
        raise RuntimeError("Missing deployment configuration")
    if expected := os.getenv("EXPECTED_PROJECT"):
        from backend.pooler import secure

        os.environ["DATABASE_URL"] = secure(os.environ["DATABASE_URL"], expected)
    db = conninfo_to_dict(os.environ["DATABASE_URL"])
    secrets = [os.getenv(k, "") for k in ("STEP_TOKEN", "WORKFLOW_TOKEN")]
    urls = ["PUBLIC_URL", "ACCESS_ISSUER", "R2_ENDPOINT", "WORKFLOW_GATEWAY"]
    if os.getenv("PROCESSOR_URL") or os.getenv("PROCESSOR_TOKEN"):
        secrets.append(os.getenv("PROCESSOR_TOKEN", ""))
        urls.append("PROCESSOR_URL")
    if os.getenv("ONLYOFFICE_PUBLIC_URL") or os.getenv("ONLYOFFICE_JWT_SECRET"):
        secrets += [os.getenv("ONLYOFFICE_JWT_SECRET", ""), os.getenv("OFFICE_FETCH_TOKEN", "")]
        urls += ["EDITOR_API_URL", "ONLYOFFICE_PUBLIC_URL", "ONLYOFFICE_INTERNAL_URL"]
    if (
        os.getenv("LEDGER_ENV") not in ("staging", "production")
        or os.getenv("USE_DURABLE_WORKFLOWS") != "1"
        or os.getenv("API_APP") != "backend.app:app"
        or os.getenv("STORAGE_MODE") != "r2"
        or db.get("sslmode") != "verify-full"
        or db.get("password") == "ledger"
        or os.getenv("ONLYOFFICE_JWT_SECRET", "").startswith("local-onlyoffice-secret")
        or os.getenv("RECOVERY_TEST") == "1"
        or os.getenv("BLOB_SIGNING_KEY") == "dev-local-only"
        or len(set(secrets)) != len(secrets)
        or any(len(k) < 32 for k in secrets)
        or not all(os.getenv(k, "").startswith("https://") for k in urls)
    ):
        raise RuntimeError("Unsafe deployment configuration")


@lru_cache(maxsize=2)
def keyset(issuer):
    return jwt.PyJWKClient(issuer.rstrip("/") + "/cdn-cgi/access/certs", timeout=5)


def verify(token):
    issuer = os.environ["ACCESS_ISSUER"]
    try:
        key = keyset(issuer).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=os.environ["ACCESS_AUD"],
            options={"require": ["sub", "exp", "iat"]},
        )
        return issuer, claims["sub"], float(claims["exp"])
    except (jwt.PyJWTError, TypeError, ValueError):
        raise HTTPException(401, "Invalid Access assertion") from None


async def sign_in(request, conn):
    if os.getenv("LEDGER_ENV") == "local":
        subject = request.headers.get(
            "x-local-user", request.cookies.get("local_user", "partner")
        )
        issuer, expiry = "local", float("inf")
    else:
        origin = request.headers.get("origin")
        if origin and origin != os.environ["PUBLIC_URL"]:
            raise HTTPException(403)
        token = request.headers.get("cf-access-jwt-assertion", "")
        issuer, subject, expiry = await asyncio.to_thread(verify, token)
    rows = await (
        await conn.execute(
            """SELECT principal,display_name,org,administrator
        FROM principals JOIN memberships USING(principal)
        WHERE issuer=%s AND subject=%s ORDER BY org""",
            (issuer, subject),
        )
    ).fetchall()
    if not rows:
        raise HTTPException(403)
    request.state.orgs = [row["org"] for row in rows]
    org = request.headers.get(
        "x-organization", unquote(request.cookies.get("organization", rows[0]["org"]))
    )
    for row in rows:
        if row["org"] == org:
            identity.set(Actor(**row, expires=expiry))
            return
    raise HTTPException(403)


async def audit(
    conn, action, resource=None, outcome="ok", *, mid=None, org=None, service=None
):
    who = identity.get()
    await conn.execute(
        """INSERT INTO audit_log(actor,service,org,matter_id,action,resource,outcome,correlation)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            who and who.principal,
            service or (who.service if who else "operator"),
            org or (who and who.org),
            mid or (who and who.mid),
            action,
            resource,
            outcome,
            correlation.get() or uuid4(),
        ),
    )


async def check(conn, mid, *, lock=False):
    who = actor()
    if who.expires <= time.time():
        raise HTTPException(401)
    if who.mid and who.mid != mid:
        raise HTTPException(404)
    query = """SELECT grant_id,role FROM assignments
        WHERE principal=%s AND org=%s AND matter_id=%s"""
    row = await one(
        conn, query + (" FOR SHARE" if lock else ""), who.principal, who.org, mid
    )
    if not row or (who.grant_id and who.grant_id != row["grant_id"]):
        raise HTTPException(404)
    who.mid, who.grant_id, who.role = mid, row["grant_id"], row["role"]
    if who.write and who.role == "viewer":
        raise HTTPException(403, "Read only")


async def delegated(conn, grant_id, mid, service, write=True, expires=None):
    row = await one(
        conn,
        """SELECT principal,display_name,org FROM assignments
        JOIN principals USING(principal) WHERE grant_id=%s AND matter_id=%s""",
        grant_id,
        mid,
    )
    if not row:
        raise HTTPException(404)
    who = Actor(**row, service=service, grant_id=grant_id, write=write)
    if expires:
        who.expires = expires.timestamp()
    identity.set(who)
    await check(conn, mid, lock=True)


LOOKUPS = {
    "did": "SELECT matter_id FROM documents WHERE id=%s",
    "vid": "SELECT matter_id FROM document_versions v JOIN documents d ON d.id=v.document_id WHERE v.id=%s",
    "iid": "SELECT matter_id FROM workspaces WHERE issue_ids @> ARRAY[%s]::uuid[]",
    "rid": "SELECT matter_id FROM workflow_runs WHERE id=%s",
    "pid": "SELECT matter_id FROM proposal_sets WHERE proposal_set_id=%s",
    "token": "SELECT matter_id FROM upload_tickets WHERE token=%s",
}


async def lookup(conn, kind, key):
    row = await one(conn, LOOKUPS[kind], key)
    if not row:
        raise HTTPException(404)
    return row["matter_id"]


async def authorize(request: Request):
    route = request.scope["route"]
    if not route.path.startswith("/api/") or route.name in (
        "callback",
        "editor_source",
    ):
        return
    async with connect() as conn:
        await sign_in(request, conn)
        who = actor()
        who.write = request.method != "GET"
        # Assignment checks admin authority; config resolves its body document in workspace.
        if route.name in (
            "matters",
            "me",
            "create",
            "config",
            "assignment",
            "llm_config_get",
            "llm_config_set",
            "llm_models",
        ):
            return
        params = request.path_params
        try:
            if "mid" in params:
                mid = UUID(params["mid"])
            else:
                key = next(k for k in LOOKUPS if k in params)
                mid = await lookup(conn, key, UUID(params[key]))
        except (ValueError, StopIteration):
            raise HTTPException(404) from None
        await check(conn, mid)
        if route.name == "decide" and who.role != "lead":
            raise HTTPException(403)


async def still_assigned():
    try:
        async with connect() as conn:
            await check(conn, actor().mid)
        return True
    except HTTPException:
        return False


async def audit_response(scope, action, status):
    if not scope["path"].startswith("/api/") or status >= 500:
        return
    params = scope.get("path_params", {})
    resource = next(
        (params[k] for k in ("vid", "rid", "did", "iid") if k in params), None
    )
    async with connect() as conn:
        await audit(conn, action, resource if status < 400 else None, str(status))


class Boundary:
    """Pure ASGI: keep request identity through streaming and never log a raw URL."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        hdrs = dict(scope.get("headers") or ())
        incoming = tel.valid_correlation(hdrs.get(b"x-request-id", b"").decode("latin1"))
        principal = identity.set(None)
        trace = correlation.set(UUID(incoming) if incoming else uuid4())
        started = False
        begin = time.monotonic()
        status_code, resp_bytes, action = 500, 0, "other"

        async def respond(message):
            nonlocal started, status_code, resp_bytes, action
            if message["type"] == "http.response.start":
                status_code = message["status"]
                action = getattr(scope.get("route"), "name", "other")
                await audit_response(scope, action, status_code)
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "private, no-store"
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Request-ID"] = str(correlation.get())
                logging.getLogger("uvicorn.error").info(
                    "request=%s action=%s status=%s ms=%d",
                    correlation.get(),
                    action,
                    status_code,
                    1000 * (time.monotonic() - begin),
                )
                started = True
            elif message["type"] == "http.response.body":
                resp_bytes += len(message.get("body", b""))
            await send(message)

        outcome = "ok"
        try:
            await self.app(scope, receive, respond)
            if status_code >= 500:
                outcome = "internal_error"
            elif status_code >= 400:
                outcome = "conflict" if status_code == 409 else "client_error"
        except asyncio.CancelledError:
            outcome = "client_error"
            raise
        except Exception as exc:  # noqa: BLE001 - suppress sensitive downstream exception details
            outcome = "internal_error"
            logging.getLogger("uvicorn.error").error(
                "request=%s failure=%s", correlation.get(), type(exc).__name__
            )
            if not started:
                await JSONResponse({"detail": "Service unavailable"}, 503)(
                    scope, receive, respond
                )
        finally:
            s_class = (
                "5xx" if status_code >= 500 else "4xx" if status_code >= 400
                else "3xx" if status_code >= 300 else "2xx"
            )
            tel.emit(
                "http.request", outcome, duration_ms=(time.monotonic() - begin) * 1000.0,
                correlation=correlation.get(), fields={"bytes": resp_bytes},
                route=action, status_class=s_class,
            )
            identity.reset(principal)
            correlation.reset(trace)
