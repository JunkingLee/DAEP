"""Opt-in, network-restricted self registration; never grants project or Agent authority."""
from contextlib import contextmanager
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import uuid

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.core.database.context import _admin_ctx, _service_ctx, _tenant_ctx

_PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,119}", re.ASCII)
_SOURCE_HEADER = "x-daep-client-ip"
_PER_SOURCE = 5
_GLOBAL = 30
_MAX_BODY = 4096


def registration_source(request):
    """Only the socket peer or one explicitly trusted, overwriting ingress is authoritative.

    Reject standard forwarding headers entirely on these two routes. Even if Uvicorn
    has interpreted X-Forwarded-For before our middleware, it cannot grant access.
    Other application routes retain their existing proxy behavior.
    """
    if os.getenv("DAEP_SELF_REGISTRATION_ENABLED", "").strip().lower() != "true":
        return None
    tenant = os.getenv("DAEP_SELF_REGISTRATION_TENANT", "").strip()
    mode = os.getenv("DAEP_SELF_REGISTRATION_MODE", "").strip()
    key = os.getenv("DAEP_ADMIN_TOKEN", "")
    if not tenant or not key or mode not in ("direct", "proxy") or not request.client:
        return None
    try:
        networks = [ipaddress.ip_network(s.strip(), strict=True) for s in
                    os.getenv("DAEP_SELF_REGISTRATION_CLIENT_CIDRS", "").split(",")]
        if not networks or any(not any(n.version == private.version and n.subnet_of(private)
                                       for private in _PRIVATE) for n in networks):
            return None
        if '%' in request.client.host:
            return None
        peer = ipaddress.ip_address(request.client.host)
        proxy_text = os.getenv("DAEP_SELF_REGISTRATION_TRUSTED_PROXIES", "").strip()
        proxies = {ipaddress.ip_address(s.strip()) for s in proxy_text.split(",")} if proxy_text else set()
        # Reject any ambiguous/standard forwarded-client transport and Authorization.
        if any(k == "forwarded" or k == "x-real-ip" or k.startswith("x-forwarded-")
               or k == "authorization" for k in request.headers.keys()):
            return None
        values = request.headers.getlist(_SOURCE_HEADER)
        if mode == "proxy":
            if not proxies or peer not in proxies or len(values) != 1:
                return None
            if '%' in values[0]:
                return None
            client = ipaddress.ip_address(values[0].strip())
            if client in proxies:
                return None
        else:
            if proxies or values:
                return None
            client = peer
        if not any(client.version == n.version and client in n for n in networks):
            return None
    except (ValueError, TypeError):
        return None
    # Short-lived rate limiting identifier, not stored in the account audit record.
    source_key = hmac.new(key.encode(), str(client).encode(), hashlib.sha256).hexdigest()
    return tenant, source_key


@contextmanager
def registration_db(conn):
    """Use the existing internal-service DB principal only for scoped, parameterized operations."""
    admin_reset = _admin_ctx.set(False)
    service_reset = _service_ctx.set(True)
    try:
        with conn() as c:
            yield c
    finally:
        _service_ctx.reset(service_reset)
        _admin_ctx.reset(admin_reset)


@contextmanager
def tenant_registration_db(conn, tenant):
    """Account and audit writes use ordinary tenant-scoped RLS, not global bypass."""
    admin_reset = _admin_ctx.set(False)
    service_reset = _service_ctx.set(False)
    tenant_reset = _tenant_ctx.set(tenant)
    try:
        with conn() as c:
            yield c
    finally:
        _tenant_ctx.reset(tenant_reset)
        _service_ctx.reset(service_reset)
        _admin_ctx.reset(admin_reset)


def _active_tenant(c, tenant, *, lock=False):
    sql = "SELECT 1 FROM tenants WHERE id=? AND status='ACTIVE'"
    return bool(c.execute(sql + (" FOR SHARE" if lock else ""), (tenant,)).fetchone())


def _consume_attempt(conn, tenant, source_key):
    with registration_db(conn) as c:
        if not _active_tenant(c, tenant):
            return "disabled"
        # One shared database clock and transaction lock across all API workers/replicas.
        c.execute("SELECT pg_advisory_xact_lock(hashtext('daep:self-registration:v1'))")
        bucket = c.execute("SELECT floor(extract(epoch FROM clock_timestamp()) / 60)::bigint AS bucket").fetchone()["bucket"]
        c.execute("DELETE FROM self_registration_limits WHERE window_start<?", (bucket,))
        keys = ("global", source_key)
        counts = {}
        for key in keys:
            row = c.execute("SELECT attempts FROM self_registration_limits WHERE window_start=? AND scope_key=?",
                            (bucket, key)).fetchone()
            counts[key] = row["attempts"] if row else 0
        if counts["global"] >= _GLOBAL or counts[source_key] >= _PER_SOURCE:
            return "limited"
        for key in keys:
            c.execute("""INSERT INTO self_registration_limits(window_start,scope_key,attempts) VALUES(?,?,1)
                       ON CONFLICT(window_start,scope_key) DO UPDATE SET attempts=self_registration_limits.attempts+1""",
                      (bucket, key))
        return "ok"


def _validated(data):
    if not isinstance(data, dict) or set(data) != {"name", "username", "password"}:
        return None
    name, username, password = (data[k] for k in ("name", "username", "password"))
    if not all(isinstance(x, str) for x in (name, username, password)):
        return None
    name, username = name.strip(), username.strip().lower()
    # Reject invalid Unicode, control bytes and NUL before DB/hash calls.
    try:
        for value in (name, username, password):
            value.encode("utf-8")
    except UnicodeEncodeError:
        return None
    if not (1 <= len(name) <= 120 and all(ord(c) >= 32 and ord(c) != 127 for c in name)
            and _USERNAME.fullmatch(username) and 12 <= len(password) <= 256 and "\x00" not in password):
        return None
    return name, username, password


def _new_member(conn, tenant, data, now, hash_password, event):
    name, username, password = data
    password_hash = hash_password(password)
    member_id = "mem_" + uuid.uuid4().hex[:12]
    stamp = now()
    # Satisfy the existing non-null/unique token column with an unusable random
    # digest. Do not retain or disclose a token; normal password login issues one.
    token_hash = hashlib.sha256(secrets.token_bytes(48)).hexdigest()
    # Hold the active-tenant row through the ordinary scoped write. The
    # cross-tenant lookup is a read only; the uniqueness index handles races.
    with registration_db(conn) as lookup:
        if not _active_tenant(lookup, tenant, lock=True):
            return "disabled"
        if lookup.execute("SELECT 1 FROM members WHERE lower(username)=?", (username,)).fetchone():
            return "duplicate"
        with tenant_registration_db(conn, tenant) as c:
            # The existing global unique username index is the concurrent arbiter.
            # All ordinary provisioning paths normalize usernames to lowercase.
            row = c.execute("""INSERT INTO members(id,name,username,role,token,created_at,tenant_id,
                token_status,token_created_at,token_revoked_at,password_hash,password_status)
                VALUES(?,?,?,'member',?,?,?,'REVOKED',?,?,?,'ACTIVE')
                ON CONFLICT DO NOTHING RETURNING id""",
                (member_id, name, username, token_hash, stamp, tenant, stamp, stamp, password_hash)).fetchone()
            if not row:
                return "duplicate"
            event(c, "member.account.self_registered", None, None, {"member_id": member_id, "role": "member",
                  "creation_mode": "INTRANET_SELF_SERVICE", "actor_type": "SYSTEM"}, tenant_override=tenant)
            return "ok"


def reply(status, payload, **headers):
    return JSONResponse(payload, status_code=status, headers={"Cache-Control": "private, no-store", **headers})


def register_self_registration_routes(app, conn, now, hash_password, event):
    @app.get("/api/v1/auth/registration-config")
    def registration_config(request: Request):
        scope = registration_source(request)
        enabled = False
        if scope:
            try:
                with registration_db(conn) as c:
                    enabled = _active_tenant(c, scope[0]) and bool(c.execute(
                        "SELECT to_regclass('public.self_registration_limits') AS name"
                    ).fetchone()["name"])
            except Exception:
                enabled = False
        return reply(200, {"enabled": enabled})

    @app.post("/api/v1/auth/register")
    async def register_member(request: Request):
        scope = registration_source(request)
        if not scope:
            return reply(403, {"detail": "Self registration is unavailable"})
        try:
            attempt = await run_in_threadpool(_consume_attempt, conn, *scope)
        except Exception:
            return reply(503, {"detail": "Registration is unavailable"})
        if attempt == "disabled":
            return reply(403, {"detail": "Self registration is unavailable"})
        if attempt == "limited":
            return reply(429, {"detail": "Too many registration attempts"}, **{"Retry-After": "60"})
        # Parse the bounded body ourselves; FastAPI's validation errors can include
        # raw input fields, which must never echo a password.
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return reply(422, {"detail": "Invalid registration fields"})
        try:
            body = bytearray()
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > _MAX_BODY:
                        return reply(422, {"detail": "Invalid registration fields"})
                    body.extend(chunk)
            def unique_fields(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("duplicate field")
                    result[key] = value
                return result
            data = _validated(json.loads(body.decode("utf-8"), object_pairs_hook=unique_fields))
        except (ValueError, TypeError, UnicodeError, RecursionError, TimeoutError):
            data = None
        if data is None:
            return reply(422, {"detail": "Invalid registration fields"})
        try:
            result = await run_in_threadpool(_new_member, conn, scope[0], data, now, hash_password, event)
        except Exception:
            return reply(503, {"detail": "Registration is unavailable"})
        if result == "disabled":
            return reply(403, {"detail": "Self registration is unavailable"})
        if result == "duplicate":
            return reply(409, {"detail": "Username already exists"})
        return reply(201, {"registered": True, "username": data[1]})
