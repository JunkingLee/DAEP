"""Persistence for tenant/project-scoped GitLab integration settings and immutable evidence snapshots."""
from __future__ import annotations


def ensure_gitlab_evidence_schema(conn_factory):
    with conn_factory() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS project_gitlab_integrations (
            project_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            base_url TEXT NOT NULL,
            gitlab_project_id TEXT NOT NULL,
            token_secret_ref TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_by_member_id TEXT,
            updated_by_member_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_project_gitlab_integrations_tenant
            ON project_gitlab_integrations(tenant_id,project_id)""")
        c.execute("""CREATE TABLE IF NOT EXISTS artifact_engineering_evidence_snapshots (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            artifact_id TEXT NOT NULL,
            provider TEXT NOT NULL,
            source_url TEXT,
            commit_sha TEXT,
            sync_status TEXT NOT NULL CHECK(sync_status IN ('SUCCEEDED','FAILED')),
            evidence_json TEXT NOT NULL DEFAULT '{}',
            error_code TEXT,
            fetched_at TEXT NOT NULL,
            created_by_member_id TEXT,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_artifact_engineering_evidence_history
            ON artifact_engineering_evidence_snapshots(tenant_id,project_id,artifact_id,fetched_at DESC,id)""")
