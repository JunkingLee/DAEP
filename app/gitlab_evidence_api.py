"""Project-managed GitLab connection and on-demand Artifact evidence synchronization."""
from __future__ import annotations

import json
import os
import re
import uuid
from urllib.parse import urlparse

from fastapi import Header, HTTPException
from pydantic import BaseModel, Field

from app.gitlab_evidence_client import GitLabApiError, GitLabClient, GitLabConfig


_SECRET_REF = re.compile(r"^[A-Z][A-Z0-9_]{2,100}$")


class GitLabIntegrationIn(BaseModel):
    base_url: str = Field(default="https://gitlab.com/api/v4", min_length=8, max_length=500)
    gitlab_project_id: str = Field(min_length=1, max_length=200)
    token_secret_ref: str = Field(min_length=3, max_length=101)
    enabled: bool = True


def register_gitlab_evidence_routes(app, conn, actor, require_project_access, now, event, begin_serialized_write):
    def project_context(c, project_id, authorization, *, write=False):
        current = actor(authorization)
        if current.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Member authentication required")
        require_project_access(c, project_id, current, write=write)
        project = c.execute("SELECT tenant_id FROM projects WHERE id=?", (project_id,)).fetchone()
        if not project or (project["tenant_id"] != current.get("tenant_id") and not
            (current.get("role") == "admin" and current.get("tenant_id") == "tenant-default")):
            raise HTTPException(404, "Project not found")
        return current, project["tenant_id"]

    def require_manager(c, project_id, current):
        if current.get("role") == "admin" and current.get("tenant_id") == "tenant-default":
            return
        row = c.execute(
            "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
            (project_id, current.get("id")),
        ).fetchone()
        if not row or row["role"] not in ("owner", "manager"):
            raise HTTPException(403, "Project manager role required")

    def validate_base_url(value):
        parsed = urlparse(value.strip())
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise HTTPException(422, "GitLab API URL must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise HTTPException(422, "GitLab API URL must not contain credentials, query, or fragment")
        allowed_hosts = {host.strip().lower() for host in os.getenv("DAEP_GITLAB_ALLOWED_HOSTS", "gitlab.com").split(",") if host.strip()}
        if parsed.hostname.lower() not in allowed_hosts:
            raise HTTPException(422, "GitLab host is not in DAEP_GITLAB_ALLOWED_HOSTS")
        try:
            port = parsed.port
        except ValueError as exc:
            raise HTTPException(422, "Invalid GitLab API port") from exc
        if parsed.scheme == "https" and port not in (None, 443):
            raise HTTPException(422, "Only the standard HTTPS port is allowed for GitLab")
        if parsed.scheme == "http" or (parsed.scheme != "https"):
            raise HTTPException(422, "HTTPS is required for GitLab API connections")
        if not parsed.path.rstrip("/").endswith("/api/v4"):
            raise HTTPException(422, "GitLab API URL must end with /api/v4")
        return value.strip().rstrip("/")

    @app.get("/api/v1/projects/{project_id}/gitlab-integration")
    def get_gitlab_integration(project_id: str, authorization: str = Header(None)):
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            row = c.execute("""SELECT base_url,gitlab_project_id,token_secret_ref,enabled,updated_at
                FROM project_gitlab_integrations WHERE tenant_id=? AND project_id=?""",
                (tenant_id, project_id)).fetchone()
            if not row:
                return {"configured": False, "enabled": False, "token_configured": False}
            return {
                "configured": True,
                "enabled": bool(row["enabled"]),
                "base_url": row["base_url"],
                "gitlab_project_id": row["gitlab_project_id"],
                "token_secret_ref": row["token_secret_ref"],
                "token_configured": bool(os.getenv(row["token_secret_ref"], "")),
                "updated_at": row["updated_at"],
            }

    @app.put("/api/v1/projects/{project_id}/gitlab-integration")
    def put_gitlab_integration(project_id: str, body: GitLabIntegrationIn, authorization: str = Header(None)):
        base_url = validate_base_url(body.base_url)
        if not _SECRET_REF.fullmatch(body.token_secret_ref):
            raise HTTPException(422, "token_secret_ref must be an environment variable name")
        with conn() as c:
            begin_serialized_write(c)
            current, tenant_id = project_context(c, project_id, authorization, write=True)
            require_manager(c, project_id, current)
            stamp = now()
            c.execute("""INSERT INTO project_gitlab_integrations
                (project_id,tenant_id,base_url,gitlab_project_id,token_secret_ref,enabled,
                 created_by_member_id,updated_by_member_id,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(project_id) DO UPDATE SET
                    base_url=excluded.base_url,gitlab_project_id=excluded.gitlab_project_id,
                    token_secret_ref=excluded.token_secret_ref,enabled=excluded.enabled,
                    updated_by_member_id=excluded.updated_by_member_id,updated_at=excluded.updated_at
                WHERE project_gitlab_integrations.tenant_id=excluded.tenant_id""",
                (project_id,tenant_id,base_url,body.gitlab_project_id.strip(),body.token_secret_ref,
                 1 if body.enabled else 0,current.get("id"),current.get("id"),stamp,stamp))
            event(c, "project.gitlab.integration.updated", current.get("id"), None,
                  {"project_id":project_id,"gitlab_project_id":body.gitlab_project_id.strip(),
                   "base_url":base_url,"token_secret_ref":body.token_secret_ref,
                   "enabled":body.enabled}, tenant_override=tenant_id)
            return {"project_id":project_id,"configured":True,"enabled":body.enabled,
                    "token_configured":bool(os.getenv(body.token_secret_ref,"")),
                    "updated_at":stamp}

    @app.post("/api/v1/projects/{project_id}/artifacts/{artifact_id}/engineering-evidence/sync")
    def sync_artifact_engineering_evidence(project_id: str, artifact_id: str, authorization: str = Header(None)):
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            artifact = c.execute("""SELECT a.id,a.commit_sha,a.metadata,a.task_id
                FROM artifacts a JOIN tasks t ON t.id=a.task_id
                JOIN requirements r ON r.id=t.requirement_id
                JOIN projects p ON p.id=r.project_id
                WHERE a.id=? AND a.tenant_id=? AND p.id=? AND p.tenant_id=?""",
                (artifact_id,tenant_id,project_id,tenant_id)).fetchone()
            if not artifact:
                raise HTTPException(404, "Artifact not found")
            integration = c.execute("""SELECT base_url,gitlab_project_id,token_secret_ref,enabled
                FROM project_gitlab_integrations WHERE tenant_id=? AND project_id=?""",
                (tenant_id,project_id)).fetchone()
            if not integration or not integration["enabled"]:
                raise HTTPException(409, "GitLab integration is not configured or is disabled")
            token = os.getenv(integration["token_secret_ref"], "")
            if not token:
                raise HTTPException(409, "GitLab access token secret is not available to the server")
            try:
                metadata = json.loads(artifact["metadata"] or "{}")
            except (TypeError, ValueError):
                metadata = {}
            if not isinstance(metadata, dict):
                metadata = {}
            commit_sha = str(artifact["commit_sha"] or metadata.get("commit_sha") or "").strip()
            if not commit_sha:
                raise HTTPException(422, "Artifact has no commit SHA to synchronize")
            config = GitLabConfig(integration["base_url"], integration["gitlab_project_id"], token)
        try:
            evidence = GitLabClient(config).fetch_commit_evidence(commit_sha)
            sync_status = "SUCCEEDED"
            error_code = None
        except GitLabApiError as exc:
            evidence = {}
            sync_status = "FAILED"
            error_code = "GITLAB_UPSTREAM_RETRYABLE" if exc.retryable else (
                "GITLAB_UPSTREAM_NOT_FOUND" if exc.status_code == 404 else "GITLAB_UPSTREAM_REJECTED"
            )
        stamp = now()
        snapshot_id = "ges_" + uuid.uuid4().hex[:20]
        with conn() as c:
            begin_serialized_write(c)
            current, tenant_id = project_context(c, project_id, authorization)
            still_exists = c.execute("""SELECT 1 FROM artifacts a JOIN tasks t ON t.id=a.task_id
                JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id
                WHERE a.id=? AND a.tenant_id=? AND p.id=? AND p.tenant_id=?""",
                (artifact_id,tenant_id,project_id,tenant_id)).fetchone()
            if not still_exists:
                raise HTTPException(404, "Artifact not found")
            source_url = (evidence.get("commit", {}).get("web_url") if evidence else None)
            c.execute("""INSERT INTO artifact_engineering_evidence_snapshots
                (id,tenant_id,project_id,artifact_id,provider,source_url,commit_sha,sync_status,
                 evidence_json,error_code,fetched_at,created_by_member_id,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (snapshot_id,tenant_id,project_id,artifact_id,"gitlab",source_url,commit_sha,
                 sync_status,json.dumps(evidence,ensure_ascii=False),error_code,stamp,current.get("id"),stamp))
            event(c, "artifact.engineering_evidence.synced", current.get("id"), artifact["task_id"],
                  {"artifact_id":artifact_id,"snapshot_id":snapshot_id,"provider":"gitlab",
                   "sync_status":sync_status,"error_code":error_code}, tenant_override=tenant_id)
        if sync_status != "SUCCEEDED":
            return {"snapshot_id":snapshot_id,"sync_status":sync_status,"error_code":error_code,
                    "fetched_at":stamp}
        return {"snapshot_id":snapshot_id,"sync_status":sync_status,"evidence":evidence,
                "fetched_at":stamp}

    @app.get("/api/v1/projects/{project_id}/artifacts/{artifact_id}/engineering-evidence")
    def get_artifact_engineering_evidence(project_id: str, artifact_id: str, limit: int = 10,
                                          authorization: str = Header(None)):
        if limit < 1 or limit > 50:
            raise HTTPException(422, "limit must be between 1 and 50")
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            exists = c.execute("""SELECT 1 FROM artifacts a JOIN tasks t ON t.id=a.task_id
                JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id
                WHERE a.id=? AND a.tenant_id=? AND p.id=? AND p.tenant_id=?""",
                (artifact_id,tenant_id,project_id,tenant_id)).fetchone()
            if not exists:
                raise HTTPException(404, "Artifact not found")
            rows = c.execute("""SELECT id,provider,source_url,commit_sha,sync_status,error_code,
                fetched_at,created_by_member_id,evidence_json FROM artifact_engineering_evidence_snapshots
                WHERE tenant_id=? AND project_id=? AND artifact_id=?
                ORDER BY fetched_at DESC,id DESC LIMIT ?""",
                (tenant_id,project_id,artifact_id,limit)).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                try:
                    item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
                except (TypeError, ValueError):
                    item["evidence"] = {}
                items.append(item)
            return {"artifact_id":artifact_id,"items":items,"latest":items[0] if items else None}
