"""RC57: first-class task regression cases with tenant isolation."""

from alembic import op

revision = "0047_rc57_task_regressions"
down_revision = "0046_rc56_schema_meta_rls"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("""
        CREATE TABLE IF NOT EXISTS task_regressions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            failed_artifact_version_id TEXT NOT NULL REFERENCES artifact_versions(id),
            risk_id TEXT REFERENCES project_risk_events(id),
            quality_check_key TEXT NOT NULL,
            fix_commit_sha TEXT,
            status TEXT NOT NULL DEFAULT 'REQUIRED'
                CHECK (status IN ('REQUIRED','RUNNING','PASSED','FAILED','CANCELLED')),
            evidence_artifact_version_id TEXT REFERENCES artifact_versions(id),
            result_summary TEXT,
            requested_by_member_id TEXT REFERENCES members(id),
            executed_by_member_id TEXT REFERENCES members(id),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            UNIQUE (failed_artifact_version_id, quality_check_key)
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_task_regressions_task_status
        ON task_regressions(task_id, status, created_at DESC)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_task_regressions_failed_version
        ON task_regressions(failed_artifact_version_id, quality_check_key)
    """)
    op.execute("ALTER TABLE task_regressions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE task_regressions FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS daep_task_regressions_tenant ON task_regressions")
    op.execute("""
        CREATE POLICY daep_task_regressions_tenant ON task_regressions
        USING (daep_tenant_visible(tenant_id))
        WITH CHECK (daep_tenant_visible(tenant_id))
    """)


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP POLICY IF EXISTS daep_task_regressions_tenant ON task_regressions")
    op.execute("DROP TABLE IF EXISTS task_regressions")
