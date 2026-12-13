from app.main import app
from app.core.database.connection import _PGConn, conn
from tests.api_support import ADMIN, client


def test_postgres_adapter_translates_sqlite_compatibility_statements():

    class FakeCursor:
        rowcount = 1
        def fetchone(self): return {'name': 'tenant_id'}
        def fetchall(self): return [{'name': 'tenant_id'}]

    class FakeConnection:
        def __init__(self): self.calls=[]
        def execute(self, sql, args=()):
            self.calls.append((sql,args))
            return FakeCursor()

    pg = _PGConn.__new__(_PGConn)
    pg.c = FakeConnection()
    noop = pg.execute('PRAGMA foreign_keys=ON')
    assert noop.rowcount == 0 and pg.c.calls == []
    pg.execute('PRAGMA table_info(members)')
    assert 'information_schema.columns' in pg.c.calls[-1][0]
    pg.execute("INSERT OR IGNORE INTO tenants(id,name,status) VALUES(?,?,?)", ('t1','Tenant','ACTIVE'))
    sql,args = pg.c.calls[-1]
    assert sql == 'INSERT INTO tenants(id,name,status) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING'
    assert args == ('t1','Tenant','ACTIVE')
    pg.execute('BEGIN IMMEDIATE')
    assert pg.c.calls[-1][0] == 'BEGIN'


def test_legacy_cross_tenant_links_are_not_exposed_by_reads():
    tenant_a=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Isolation A'}).json()['id']
    tenant_b=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Isolation B'}).json()['id']
    member_a=client.post('/api/v1/members',headers=ADMIN,json={'name':'A owner','tenant_id':tenant_a}).json()
    member_b=client.post('/api/v1/members',headers=ADMIN,json={'name':'B outsider','tenant_id':tenant_b}).json()
    ha={'Authorization':f"Bearer {member_a['token']}"}
    hb={'Authorization':f"Bearer {member_b['token']}"}
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'A project','tenant_id':tenant_a}).json()
    assert client.post(f"/api/v1/projects/{project['id']}/members",headers=ADMIN,json={'member_id':member_a['id'],'role':'owner'}).status_code==200
    req=client.post('/api/v1/requirements',headers=ha,json={'project_id':project['id'],'title':'A requirement'}).json()
    task=client.post('/api/v1/tasks',headers=ha,json={'requirement_id':req['id'],'title':'A task'}).json()
    # Simulate a bad legacy row written before strict tenant checks existed.
    db=conn()
    db.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task['id'],member_b['id']))
    db.execute('INSERT INTO project_members(project_id,member_id,role,joined_at) VALUES(?,?,?,?)',(project['id'],member_b['id'],'member','2026-01-01T00:00:00+00:00'))
    db.commit(); db.close()
    app.state.services.init()  # Startup migration must quarantine the invalid legacy grants.
    db=conn()
    assert db.execute('SELECT 1 FROM assignments WHERE task_id=? AND member_id=?',(task['id'],member_b['id'])).fetchone() is None
    assert db.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(project['id'],member_b['id'])).fetchone() is None
    db.close()
    assert project['id'] not in [x['id'] for x in client.get('/api/v1/projects',headers=hb).json()]
    assert client.get('/api/v1/me/tasks',headers=hb).json() == []
    detail=client.get(f"/api/v1/tasks/{task['id']}",headers=ha).json()
    assert all(x['id'] != member_b['id'] for x in detail['assignees'])


def test_schema_migration_ledger_is_idempotent():
    app.state.services.init()
    app.state.services.init()
    db=conn()
    versions={row[0] for row in db.execute('SELECT version FROM schema_migrations')}
    db.close()
    assert {'0005-rc5-baseline','0006-tenant-indexes-oidc-state','0007-platform-admin-boundary'} <= versions


def test_rc44_alembic_head_and_quality_risk_rls_migration_contract():
    from pathlib import Path
    import subprocess
    root=Path(__file__).resolve().parents[1]
    heads=subprocess.check_output(['alembic','heads'],cwd=root,text=True)
    history=subprocess.check_output(['alembic','history'],cwd=root,text=True)
    assert '0051_rc61_agent_identity_scope' in history
    assert '(head)' in heads
    version_migration=(root/'alembic/versions/0038_rc48_workflow_governance_rls.py').read_text()
    assert 'ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(64)' in version_migration
    assert '0038_rc48_workflow_governance_rls' in version_migration
    owner_migration=(root/'alembic/versions/0043_rc53_schema_owner.py').read_text()
    assert "DO " + chr(36) + "daep_owner_transfer" + chr(36) in owner_migration
    assert 'ALTER TABLE public.%I OWNER TO daep_schema_owner' in owner_migration
    assert 'ALTER SEQUENCE public.%I OWNER TO daep_schema_owner' in owner_migration
    assert 'exec_driver_sql' not in owner_migration
    oidc_migration=(root/'alembic/versions/0045_rc55_oidc_state_rls.py').read_text()
    assert 'ALTER TABLE oidc_states ENABLE ROW LEVEL SECURITY' in oidc_migration
    assert 'ALTER TABLE oidc_states FORCE ROW LEVEL SECURITY' in oidc_migration
    assert 'TO daep_runtime, daep_privileged_login' in oidc_migration
    metadata_migration=(root/'alembic/versions/0046_rc56_schema_meta_rls.py').read_text()
    assert '("schema_meta", "daep_schema_meta_privileged")' in metadata_migration
    assert '("schema_migrations", "daep_schema_migrations_privileged")' in metadata_migration
    assert 'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY' in metadata_migration
    assert 'ALTER TABLE {table} FORCE ROW LEVEL SECURITY' in metadata_migration
    assert 'TO daep_privileged_login' in metadata_migration
    assert 'CREATE POLICY daep_tenants_select ON tenants' in metadata_migration
    regression_scope_migration=(root/'alembic/versions/0048_rc58_task_regression_scope.py').read_text()
    assert 'CREATE TRIGGER daep_task_regression_scope_guard' in regression_scope_migration
    assert 'failed_artifact_version_id' in regression_scope_migration
    assert 'NEW.project_id' in regression_scope_migration
    assert "USING ERRCODE = '23514'" in regression_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_task_regression_scope() TO daep_runtime' in regression_scope_migration
    assert 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.task_regressions TO daep_runtime' in regression_scope_migration
    quality_scope_migration=(root/'alembic/versions/0049_rc59_quality_artifact_scope.py').read_text()
    assert '0049_rc59_quality_artifact_scope' in quality_scope_migration
    assert 'daep_artifact_version_scope_guard' in quality_scope_migration
    assert 'daep_project_risk_event_scope_guard' in quality_scope_migration
    assert 'daep_project_risk_occurrence_scope_guard' in quality_scope_migration
    assert 'NEW.artifact_id' in quality_scope_migration
    assert 'NEW.risk_id' in quality_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.{function_name}() TO daep_runtime' in quality_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.{function_name}() TO daep_runtime' in quality_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.{function_name}() TO daep_runtime' in quality_scope_migration
    agent_scope_migration=(root/'alembic/versions/0050_rc60_agent_collaboration_scope.py').read_text()
    assert '0050_rc60_agent_collaboration_scope' in agent_scope_migration
    for trigger in (
        'daep_agent_task_grant_scope_guard',
        'daep_agent_task_policy_scope_guard',
        'daep_agent_task_contribution_scope_guard',
        'daep_agent_collaboration_session_scope_guard',
        'daep_agent_collaboration_grant_scope_guard',
        'daep_agent_collaboration_message_scope_guard',
        'daep_agent_collaboration_proposal_scope_guard',
    ):
        assert trigger in agent_scope_migration
    assert 'scope_agent_owner_id <> NEW.owner_member_id' in agent_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.{function_name}() TO daep_runtime' in agent_scope_migration
    assert 'SECURITY DEFINER' not in agent_scope_migration
    assert 'DO $$' in agent_scope_migration
    agent_identity_scope_migration=(root/'alembic/versions/0051_rc61_agent_identity_scope.py').read_text()
    assert '0051_rc61_agent_identity_scope' in agent_identity_scope_migration
    for trigger in (
        'daep_agent_identity_scope_guard',
        'daep_agent_token_scope_guard',
        'daep_agent_project_binding_scope_guard',
        'daep_agent_task_assignment_scope_guard',
    ):
        assert trigger in agent_identity_scope_migration
    assert "b.status = 'ACTIVE'" in agent_identity_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.{function_name}() TO daep_runtime' in agent_identity_scope_migration
    assert 'SECURITY DEFINER' not in agent_identity_scope_migration
    assert 'CREATE POLICY daep_tenants_insert ON tenants' in metadata_migration
    assert 'CREATE POLICY daep_tenants_update ON tenants' in metadata_migration
    assert 'CREATE POLICY daep_tenants_delete ON tenants' in metadata_migration
    agent_auth_migration=(root/'alembic/versions/0035_rc45_agent_auth_lookup.py').read_text()
    assert 'daep_authenticate_agent_token' in agent_auth_migration
    assert 'SECURITY DEFINER' in agent_auth_migration
    assert 'daep_authenticator' in agent_auth_migration
    migration=(root/'alembic/versions/0010_rc8_postgres_rls.py').read_text()
    assert 'FORCE ROW LEVEL SECURITY' in migration
    assert 'app.tenant_id' in migration
    assert 'WITH CHECK' in migration
    artifact_migration=(root/'alembic/versions/0032_rc42_artifact_versions.py').read_text()
    assert 'FORCE ROW LEVEL SECURITY' in artifact_migration
    assert 'UNIQUE(task_id, version_number)' in artifact_migration
    assert 'daep_artifact_versions_tenant' in artifact_migration
    risk_migration=(root/'alembic/versions/0034_rc44_quality_risk_events.py').read_text()
    assert 'project_risk_events' in risk_migration
    assert 'project_risk_occurrences' in risk_migration
    assert 'FORCE ROW LEVEL SECURITY' in risk_migration
    assert 'daep_{table}_tenant' in risk_migration
    assert 'project_risk_events' in risk_migration and 'project_risk_occurrences' in risk_migration
