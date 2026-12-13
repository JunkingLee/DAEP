"""Application database bootstrap and additive schema initialization."""
import hashlib
import json
import os
import uuid

def build_database_initializer(*, conn, now, hash_password, admin_token, service_ctx):
    """Build schema initialization functions with explicit application dependencies."""
    def bootstrap():
            service_reset=service_ctx.set(True)
            try:
                init()
            finally:
                service_ctx.reset(service_reset)

    def init():
            if not admin_token or admin_token == 'change-me-before-use' or len(admin_token) < 32:
                raise RuntimeError('Set a unique DAEP_admin_token of at least 32 characters before starting DAEP')
            with conn() as c:
                schema='''
                CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY,name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ACTIVE',created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS members(id TEXT PRIMARY KEY,name TEXT NOT NULL,username TEXT UNIQUE,role TEXT NOT NULL DEFAULT 'developer',token TEXT UNIQUE NOT NULL,created_at TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default',token_status TEXT NOT NULL DEFAULT 'ACTIVE',token_created_at TEXT,token_revoked_at TEXT,token_expires_at TEXT,oidc_subject TEXT,oidc_email TEXT,password_hash TEXT,password_status TEXT NOT NULL DEFAULT 'ACTIVE');
                CREATE TABLE IF NOT EXISTS schema_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS oidc_states(state_hash TEXT PRIMARY KEY,nonce TEXT NOT NULL,code_verifier TEXT NOT NULL,expires_at TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT,created_by TEXT,created_at TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default',status TEXT NOT NULL DEFAULT 'ACTIVE');
                CREATE TABLE IF NOT EXISTS project_members(project_id TEXT NOT NULL,member_id TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'member',work_function TEXT NOT NULL DEFAULT 'other',joined_at TEXT NOT NULL,PRIMARY KEY(project_id,member_id),FOREIGN KEY(project_id) REFERENCES projects(id),FOREIGN KEY(member_id) REFERENCES members(id));
                CREATE TABLE IF NOT EXISTS requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL,description TEXT,acceptance_criteria TEXT,status TEXT NOT NULL DEFAULT 'OPEN',created_at TEXT NOT NULL,FOREIGN KEY(project_id) REFERENCES projects(id));
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL,description TEXT,status TEXT NOT NULL DEFAULT 'READY',progress INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,FOREIGN KEY(requirement_id) REFERENCES requirements(id));
                CREATE TABLE IF NOT EXISTS assignments(task_id TEXT NOT NULL,member_id TEXT NOT NULL,PRIMARY KEY(task_id,member_id),FOREIGN KEY(task_id) REFERENCES tasks(id),FOREIGN KEY(member_id) REFERENCES members(id));
                CREATE TABLE IF NOT EXISTS dependencies(task_id TEXT NOT NULL,depends_on_task_id TEXT NOT NULL,PRIMARY KEY(task_id,depends_on_task_id),FOREIGN KEY(task_id) REFERENCES tasks(id),FOREIGN KEY(depends_on_task_id) REFERENCES tasks(id));
                CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,event_type TEXT NOT NULL,actor_member_id TEXT,task_id TEXT,payload TEXT NOT NULL,created_at TEXT NOT NULL,idempotency_key TEXT UNIQUE,tenant_id TEXT NOT NULL DEFAULT 'tenant-default');
                CREATE TABLE IF NOT EXISTS messages(seq BIGSERIAL PRIMARY KEY,id TEXT UNIQUE NOT NULL,recipient_member_id TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default',task_id TEXT,message_type TEXT,title TEXT,content TEXT,priority TEXT,status TEXT NOT NULL DEFAULT 'PENDING',created_at TEXT NOT NULL,acked_at TEXT,attempts INTEGER NOT NULL DEFAULT 0,last_attempt_at TEXT);
                CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,artifact_type TEXT,uri TEXT,commit_sha TEXT,metadata TEXT,created_at TEXT,tenant_id TEXT NOT NULL DEFAULT 'tenant-default',FOREIGN KEY(task_id) REFERENCES tasks(id));
                CREATE TABLE IF NOT EXISTS project_agents(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,member_id TEXT NOT NULL,tenant_id TEXT NOT NULL,agent_name TEXT NOT NULL,capabilities TEXT NOT NULL,protocols TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'AVAILABLE',metadata TEXT NOT NULL DEFAULT '{}',last_seen TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(project_id,member_id,agent_name),FOREIGN KEY(project_id) REFERENCES projects(id),FOREIGN KEY(member_id) REFERENCES members(id));
                CREATE INDEX IF NOT EXISTS idx_project_agents_discovery ON project_agents(project_id,status,last_seen);
                CREATE TABLE IF NOT EXISTS agent_task_grants(
                    id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,task_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,owner_member_id TEXT NOT NULL,human_assignee_member_id TEXT NOT NULL,
                    authorized_by_member_id TEXT NOT NULL,scope_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'AUTHORIZED' CHECK(status IN ('AUTHORIZED','ACCEPTED','REVOKED','COMPLETED','EXPIRED')),
                    created_at TEXT NOT NULL,updated_at TEXT NOT NULL,expires_at TEXT NOT NULL,
                    accepted_at TEXT,revoked_at TEXT,completed_at TEXT,revoked_by_member_id TEXT,
                    revoke_reason TEXT,last_activity_at TEXT,
                    UNIQUE(id,task_id,agent_id),
                    CHECK(expires_at>created_at),
                    CHECK((status<>'ACCEPTED' OR accepted_at IS NOT NULL)
                      AND (status<>'REVOKED' OR revoked_at IS NOT NULL)
                      AND (status<>'COMPLETED' OR completed_at IS NOT NULL)),
                    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
                    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
                    FOREIGN KEY(agent_id) REFERENCES agents(id) ON DELETE CASCADE,
                    FOREIGN KEY(owner_member_id) REFERENCES members(id),
                    FOREIGN KEY(human_assignee_member_id) REFERENCES members(id),
                    FOREIGN KEY(authorized_by_member_id) REFERENCES members(id),
                    FOREIGN KEY(revoked_by_member_id) REFERENCES members(id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_task_grants_active_task_agent
                    ON agent_task_grants(task_id,agent_id) WHERE status IN ('AUTHORIZED','ACCEPTED');
                CREATE INDEX IF NOT EXISTS idx_agent_task_grants_agent_status_expiry
                    ON agent_task_grants(tenant_id,agent_id,status,expires_at);
                CREATE INDEX IF NOT EXISTS idx_agent_task_grants_task_status
                    ON agent_task_grants(tenant_id,task_id,status);
                CREATE INDEX IF NOT EXISTS idx_agent_task_grants_owner_status_created
                    ON agent_task_grants(owner_member_id,status,created_at);
                CREATE TABLE IF NOT EXISTS task_delegations(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,project_id TEXT NOT NULL,tenant_id TEXT NOT NULL,requester_member_id TEXT NOT NULL,recipient_member_id TEXT NOT NULL,agent_name TEXT NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'PENDING',message_id TEXT,expires_at TEXT NOT NULL,responded_at TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,FOREIGN KEY(task_id) REFERENCES tasks(id),FOREIGN KEY(project_id) REFERENCES projects(id),FOREIGN KEY(requester_member_id) REFERENCES members(id),FOREIGN KEY(recipient_member_id) REFERENCES members(id));
                CREATE INDEX IF NOT EXISTS idx_task_delegations_recipient ON task_delegations(recipient_member_id,status,expires_at);
                CREATE TABLE IF NOT EXISTS task_work_packages(id TEXT PRIMARY KEY,parent_task_id TEXT NOT NULL,child_task_id TEXT NOT NULL UNIQUE,project_id TEXT NOT NULL,tenant_id TEXT NOT NULL,assignee_member_id TEXT NOT NULL,agent_name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ACTIVE',created_at TEXT NOT NULL,updated_at TEXT NOT NULL,correlation_id TEXT,sla_due_at TEXT,risk_state TEXT NOT NULL DEFAULT 'ON_TRACK',needs_attention INTEGER NOT NULL DEFAULT 0,stalled_at TEXT,stall_reason TEXT,FOREIGN KEY(parent_task_id) REFERENCES tasks(id),FOREIGN KEY(child_task_id) REFERENCES tasks(id),FOREIGN KEY(project_id) REFERENCES projects(id),FOREIGN KEY(assignee_member_id) REFERENCES members(id));
                CREATE TABLE IF NOT EXISTS artifact_versions(id TEXT PRIMARY KEY,artifact_id TEXT NOT NULL UNIQUE,task_id TEXT NOT NULL,work_package_id TEXT,version_number INTEGER NOT NULL CHECK(version_number>0),actor_type TEXT NOT NULL DEFAULT 'MEMBER' CHECK(actor_type IN ('MEMBER','AGENT')),actor_member_id TEXT,agent_id TEXT,tenant_id TEXT NOT NULL,review_status TEXT NOT NULL DEFAULT 'PENDING' CHECK(review_status IN ('PENDING','APPROVED','REJECTED')),review_comment TEXT,reviewed_by_member_id TEXT,reviewed_at TEXT,quality_policy_snapshot TEXT,created_at TEXT NOT NULL,UNIQUE(task_id,version_number),FOREIGN KEY(artifact_id) REFERENCES artifacts(id) ON DELETE CASCADE,FOREIGN KEY(task_id) REFERENCES tasks(id),FOREIGN KEY(work_package_id) REFERENCES task_work_packages(id),FOREIGN KEY(actor_member_id) REFERENCES members(id),FOREIGN KEY(reviewed_by_member_id) REFERENCES members(id));
                CREATE TABLE IF NOT EXISTS project_risk_events(
                    id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,task_id TEXT NOT NULL,
                    artifact_version_id TEXT NOT NULL,risk_key TEXT NOT NULL,artifact_type TEXT NOT NULL,
                    quality_check_key TEXT NOT NULL,title TEXT NOT NULL,description TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'LOW' CHECK(severity IN ('LOW','MEDIUM','HIGH','CRITICAL')),
                    status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','IN_PROGRESS','RESOLVED','DISMISSED')),
                    occurrence_count INTEGER NOT NULL DEFAULT 1 CHECK(occurrence_count>0),
                    first_seen_at TEXT NOT NULL,last_seen_at TEXT NOT NULL,source_actor_type TEXT,
                    source_member_id TEXT,source_agent_id TEXT,assignee_member_id TEXT,due_at TEXT,
                    resolved_at TEXT,resolution_note TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
                    UNIQUE(tenant_id,project_id,risk_key),
                    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
                    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
                    FOREIGN KEY(artifact_version_id) REFERENCES artifact_versions(id),
                    FOREIGN KEY(source_member_id) REFERENCES members(id),
                    FOREIGN KEY(assignee_member_id) REFERENCES members(id)
                );
                CREATE TABLE IF NOT EXISTS project_risk_occurrences(
                    id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,task_id TEXT NOT NULL,
                    risk_id TEXT NOT NULL,artifact_version_id TEXT NOT NULL,quality_check_key TEXT NOT NULL,
                    severity TEXT NOT NULL,message TEXT NOT NULL,actor_type TEXT,actor_member_id TEXT,agent_id TEXT,
                    occurred_at TEXT NOT NULL,
                    UNIQUE(risk_id,artifact_version_id,quality_check_key),
                    FOREIGN KEY(risk_id) REFERENCES project_risk_events(id) ON DELETE CASCADE,
                    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
                    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
                    FOREIGN KEY(artifact_version_id) REFERENCES artifact_versions(id),
                    FOREIGN KEY(actor_member_id) REFERENCES members(id)
                );
                CREATE INDEX IF NOT EXISTS idx_project_risk_events_project_status ON project_risk_events(project_id,status,severity,last_seen_at DESC);
                CREATE TABLE IF NOT EXISTS task_regressions(
                    id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,task_id TEXT NOT NULL,
                    failed_artifact_version_id TEXT NOT NULL,risk_id TEXT,quality_check_key TEXT NOT NULL,
                    fix_commit_sha TEXT,status TEXT NOT NULL DEFAULT 'REQUIRED'
                      CHECK(status IN ('REQUIRED','RUNNING','PASSED','FAILED','CANCELLED')),
                    evidence_artifact_version_id TEXT,result_summary TEXT,
                    requested_by_member_id TEXT,executed_by_member_id TEXT,
                    created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,
                    UNIQUE(failed_artifact_version_id,quality_check_key),
                    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
                    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
                    FOREIGN KEY(failed_artifact_version_id) REFERENCES artifact_versions(id),
                    FOREIGN KEY(risk_id) REFERENCES project_risk_events(id),
                    FOREIGN KEY(evidence_artifact_version_id) REFERENCES artifact_versions(id),
                    FOREIGN KEY(requested_by_member_id) REFERENCES members(id),
                    FOREIGN KEY(executed_by_member_id) REFERENCES members(id)
                );
                CREATE INDEX IF NOT EXISTS idx_task_regressions_task_status ON task_regressions(task_id,status,created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_task_regressions_failed_version ON task_regressions(failed_artifact_version_id,quality_check_key);
                CREATE INDEX IF NOT EXISTS idx_project_risk_occurrences_risk ON project_risk_occurrences(risk_id,occurred_at DESC);
                CREATE INDEX IF NOT EXISTS idx_task_work_packages_parent ON task_work_packages(parent_task_id,status);
                CREATE TABLE IF NOT EXISTS project_workflows(project_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,config TEXT NOT NULL,updated_by TEXT NOT NULL,updated_at TEXT NOT NULL,FOREIGN KEY(project_id) REFERENCES projects(id));
                CREATE TABLE IF NOT EXISTS project_gates(project_id TEXT NOT NULL,gate_key TEXT NOT NULL,tenant_id TEXT NOT NULL,config TEXT NOT NULL,updated_by TEXT NOT NULL,updated_at TEXT NOT NULL,PRIMARY KEY(project_id,gate_key),FOREIGN KEY(project_id) REFERENCES projects(id));
                CREATE TABLE IF NOT EXISTS workflow_templates(
                    id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,owner_member_id TEXT NOT NULL,
                    name TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',category TEXT NOT NULL DEFAULT 'custom',
                    visibility TEXT NOT NULL DEFAULT 'PRIVATE' CHECK(visibility IN ('PRIVATE','TENANT')),
                    schema_version INTEGER NOT NULL DEFAULT 1,template_version INTEGER NOT NULL DEFAULT 1,
                    payload TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,deleted_at TEXT,
                    FOREIGN KEY(owner_member_id) REFERENCES members(id)
                );
                CREATE INDEX IF NOT EXISTS idx_workflow_templates_tenant_visibility
                    ON workflow_templates(tenant_id,visibility,updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_workflow_templates_owner
                    ON workflow_templates(tenant_id,owner_member_id,updated_at DESC);
                CREATE TABLE IF NOT EXISTS project_approvals(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,tenant_id TEXT NOT NULL,requester_member_id TEXT NOT NULL,action TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'PENDING',decided_by TEXT,decision_reason TEXT,created_at TEXT NOT NULL,decided_at TEXT,FOREIGN KEY(project_id) REFERENCES projects(id),FOREIGN KEY(requester_member_id) REFERENCES members(id));
                CREATE INDEX IF NOT EXISTS idx_project_approvals_status ON project_approvals(project_id,status,created_at);
                CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,event_type TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'PENDING',attempts INTEGER NOT NULL DEFAULT 0,available_at TEXT NOT NULL,lease_until TEXT,lease_owner TEXT,lease_token TEXT,last_error TEXT,created_at TEXT NOT NULL,sent_at TEXT,tenant_id TEXT NOT NULL DEFAULT 'tenant-default');
                CREATE INDEX IF NOT EXISTS idx_outbox_ready ON outbox(status,available_at,lease_until);
                '''
                for stmt in [x.strip() for x in schema.split(';') if x.strip()]:
                    # Agent identity grant tables are managed by their PostgreSQL migration.
                    if stmt.startswith('CREATE TABLE IF NOT EXISTS agent_task_grants') or stmt.startswith('CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_task_grants_') or stmt.startswith('CREATE INDEX IF NOT EXISTS idx_agent_task_grants_'):
                        continue
                    c.execute(stmt)
                    c.execute("INSERT INTO tenants(id,name,status,created_at) VALUES('tenant-default','Default Tenant','ACTIVE',?) ON CONFLICT (id) DO NOTHING",(now(),))
                # Versioned, additive schema ledger. Existing RC databases are baselined without destructive changes.
                c.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
                c.execute("INSERT INTO schema_migrations(version,applied_at) VALUES('0005-rc5-baseline',?) ON CONFLICT (version) DO NOTHING",(now(),))
                c.execute("INSERT INTO schema_migrations(version,applied_at) VALUES('0006-tenant-indexes-oidc-state',?) ON CONFLICT (version) DO NOTHING",(now(),))
                # Additive tenant and credential lifecycle migrations.
                work_package_cols={r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='task_work_packages'").fetchall()}
                for col,ddl in [('needs_attention','INTEGER NOT NULL DEFAULT 0'),('stalled_at','TEXT'),('stall_reason','TEXT'),('correlation_id','TEXT'),('sla_due_at','TEXT'),('risk_state',"TEXT NOT NULL DEFAULT 'ON_TRACK'")]:
                    if col not in work_package_cols: c.execute(f'ALTER TABLE task_work_packages ADD COLUMN {col} {ddl}')
                project_cols={r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='projects'").fetchall()}
                if 'status' not in project_cols: c.execute("ALTER TABLE projects ADD COLUMN status TEXT NOT NULL DEFAULT 'ACTIVE'")
                project_member_cols={r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='project_members'").fetchall()}
                if 'work_function' not in project_member_cols: c.execute("ALTER TABLE project_members ADD COLUMN work_function TEXT NOT NULL DEFAULT 'other'")
                c.execute("UPDATE project_members SET work_function='other' WHERE work_function IS NULL OR work_function=''")
                table_cols = {
        'members': {r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='members'").fetchall()},
                    'projects': {r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='projects'").fetchall()},
                    'events': {r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='events'").fetchall()},
                    'artifacts': {r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='artifacts'").fetchall()},
                    'outbox': {r['name'] for r in c.execute("SELECT column_name AS name FROM information_schema.columns WHERE table_schema='public' AND table_name='outbox'").fetchall()},
                }
                for col, ddl in [('tenant_id', "TEXT NOT NULL DEFAULT 'tenant-default'"),('token_status',"TEXT NOT NULL DEFAULT 'ACTIVE'"),('token_created_at','TEXT'),('token_revoked_at','TEXT'),('token_expires_at','TEXT'),('oidc_subject','TEXT'),('oidc_email','TEXT'),('username','TEXT'),('password_hash','TEXT'),('password_status',"TEXT NOT NULL DEFAULT 'ACTIVE'")]:
                    if col not in table_cols['members']: c.execute(f'ALTER TABLE members ADD COLUMN {col} {ddl}')
                for table in ('projects','events','artifacts','outbox'):
                    if 'tenant_id' not in table_cols[table]: c.execute(f"ALTER TABLE {table} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'tenant-default'")
                if 'lease_token' not in table_cols['outbox']:
                    c.execute('ALTER TABLE outbox ADD COLUMN lease_token TEXT')
                c.execute("CREATE INDEX IF NOT EXISTS idx_members_tenant ON members(tenant_id)")
                c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_members_username ON members(username) WHERE username IS NOT NULL")
                c.execute("CREATE INDEX IF NOT EXISTS idx_projects_tenant ON projects(tenant_id)")
                c.execute("CREATE INDEX IF NOT EXISTS idx_events_tenant_created ON events(tenant_id,created_at)")
                c.execute("CREATE INDEX IF NOT EXISTS idx_artifacts_tenant ON artifacts(tenant_id,created_at)")
                c.execute("CREATE INDEX IF NOT EXISTS idx_outbox_tenant_status ON outbox(tenant_id,status,available_at)")
                c.execute("UPDATE members SET token_created_at=COALESCE(token_created_at,created_at), token_status=COALESCE(token_status,'ACTIVE'), tenant_id=COALESCE(tenant_id,'tenant-default')")
                c.execute("UPDATE projects SET tenant_id=(SELECT tenant_id FROM members m WHERE m.id=projects.created_by) WHERE tenant_id IS NULL OR tenant_id='tenant-default'")
                c.execute("UPDATE events SET tenant_id=(SELECT p.tenant_id FROM tasks t JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id WHERE t.id=events.task_id) WHERE events.task_id IS NOT NULL AND EXISTS (SELECT 1 FROM tasks t WHERE t.id=events.task_id)")
                c.execute("UPDATE events SET tenant_id=(SELECT tenant_id FROM members m WHERE m.id=events.actor_member_id) WHERE (tenant_id IS NULL OR tenant_id='tenant-default') AND actor_member_id IS NOT NULL")
                c.execute("UPDATE artifacts SET tenant_id=(SELECT p.tenant_id FROM tasks t JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id WHERE t.id=artifacts.task_id) WHERE tenant_id IS NULL OR tenant_id='tenant-default'")
                c.execute("CREATE INDEX IF NOT EXISTS idx_artifact_versions_task ON artifact_versions(task_id,version_number DESC)")
                c.execute("CREATE INDEX IF NOT EXISTS idx_artifact_versions_package ON artifact_versions(work_package_id,version_number DESC)")
                # Backfill legacy artifacts as immutable versions while preserving artifact IDs.
                missing_versions=c.execute("SELECT a.* FROM artifacts a LEFT JOIN artifact_versions v ON v.artifact_id=a.id WHERE v.id IS NULL ORDER BY a.task_id,a.created_at,a.id").fetchall()
                for artifact_row in missing_versions:
                    task_id=artifact_row['task_id']
                    current=c.execute("SELECT COALESCE(MAX(version_number),0) AS n FROM artifact_versions WHERE task_id=?",(task_id,)).fetchone()['n']
                    package=c.execute("SELECT id FROM task_work_packages WHERE child_task_id=?",(task_id,)).fetchone()
                    actor_type='MEMBER'; actor_member_id=None; agent_id=None
                    for audit in c.execute("SELECT actor_member_id,payload FROM events WHERE event_type='artifact.submitted' AND task_id=? ORDER BY created_at DESC",(task_id,)).fetchall():
                        try: payload=json.loads(audit['payload'] or '{}')
                        except Exception: payload={}
                        if payload.get('artifact_id')==artifact_row['id']:
                            actor_type=payload.get('actor_type') or 'MEMBER'
                            actor_member_id=audit['actor_member_id']
                            agent_id=payload.get('agent_id')
                            break
                    if actor_type=='AGENT':
                        actor_member_id=None
                        if not agent_id: actor_type='MEMBER'
                    else:
                        agent_id=None
                    c.execute("INSERT INTO artifact_versions(id,artifact_id,task_id,work_package_id,version_number,actor_type,actor_member_id,agent_id,tenant_id,review_status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        ('av_'+uuid.uuid4().hex,artifact_row['id'],task_id,package['id'] if package else None,int(current)+1,actor_type,actor_member_id,agent_id,artifact_row['tenant_id'] or 'tenant-default','PENDING',artifact_row['created_at'] or now()))
                c.execute("UPDATE outbox SET tenant_id='tenant-default' WHERE tenant_id IS NULL")
                # Correct ownership metadata on RC5 rows emitted by a platform administrator
                # for another tenant. Payloads are intentionally treated as data, not SQL.
                for row in c.execute('SELECT id,event_type,actor_member_id,task_id,payload FROM events').fetchall():
                    try: payload=json.loads(row['payload'] or '{}')
                    except Exception: payload={}
                    tenant_row=None
                    if row['task_id']:
                        tenant_row=c.execute('SELECT p.tenant_id FROM tasks t JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id WHERE t.id=?',(row['task_id'],)).fetchone()
                    if not tenant_row:
                        project_ref=payload.get('project_id')
                        member_ref=payload.get('member_id') or payload.get('recipient')
                        if project_ref: tenant_row=c.execute('SELECT tenant_id FROM projects WHERE id=?',(project_ref,)).fetchone()
                        if not tenant_row and member_ref: tenant_row=c.execute('SELECT tenant_id FROM members WHERE id=?',(member_ref,)).fetchone()
                        if not tenant_row and row['actor_member_id']: tenant_row=c.execute('SELECT tenant_id FROM members WHERE id=?',(row['actor_member_id'],)).fetchone()
                    if tenant_row: c.execute('UPDATE events SET tenant_id=? WHERE id=?',(tenant_row['tenant_id'],row['id']))
                for row in c.execute('SELECT id,payload FROM outbox').fetchall():
                    try: payload=json.loads(row['payload'] or '{}')
                    except Exception: payload={}
                    tenant_row=None
                    if payload.get('project_id'): tenant_row=c.execute('SELECT tenant_id FROM projects WHERE id=?',(payload['project_id'],)).fetchone()
                    if not tenant_row and payload.get('recipient_member_id'): tenant_row=c.execute('SELECT tenant_id FROM members WHERE id=?',(payload['recipient_member_id'],)).fetchone()
                    if tenant_row: c.execute('UPDATE outbox SET tenant_id=? WHERE id=?',(tenant_row['tenant_id'],row['id']))
                # Quarantine legacy cross-tenant links before rebuilding project membership grants.
                c.execute("DELETE FROM assignments WHERE EXISTS (SELECT 1 FROM tasks t JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id JOIN members m ON m.id=assignments.member_id WHERE t.id=assignments.task_id AND p.tenant_id<>m.tenant_id)")
                c.execute("DELETE FROM project_members WHERE EXISTS (SELECT 1 FROM projects p JOIN members m ON m.id=project_members.member_id WHERE p.id=project_members.project_id AND p.tenant_id<>m.tenant_id)")
                # API tokens are high-entropy credentials: store only SHA-256 digests at rest.
                hashed=c.execute("SELECT 1 FROM schema_meta WHERE key='member_token_sha256_v1'").fetchone()
                if not hashed:
                    for row in c.execute('SELECT id,token FROM members').fetchall():
                        c.execute('UPDATE members SET token=? WHERE id=?',(hashlib.sha256(row['token'].encode()).hexdigest(),row['id']))
                    c.execute("INSERT INTO schema_meta(key,value) VALUES('member_token_sha256_v1','1')")
                admin_row=c.execute("SELECT id FROM members WHERE id='member-admin'").fetchone()
                admin_digest=hashlib.sha256(admin_token.encode()).hexdigest()
                if admin_row:
                    c.execute("UPDATE members SET token=?,role='admin',name='DAEP Administrator',tenant_id='tenant-default',token_status='ACTIVE',token_created_at=COALESCE(token_created_at,created_at),token_revoked_at=NULL WHERE id='member-admin'",(admin_digest,))
                elif not c.execute('SELECT 1 FROM members WHERE token=?',(admin_digest,)).fetchone():
                    c.execute("INSERT INTO members(id,name,role,token,created_at,tenant_id,token_status,token_created_at) VALUES(?,?,?,?,?,?,?,?)",('member-admin','DAEP Administrator','admin',admin_digest,now(),'tenant-default','ACTIVE',now()))
                # RC5 allowed tenant member provisioning with role=admin. Only the bootstrap
                # identity is a platform super-administrator in RC6.
                c.execute("UPDATE members SET role='manager' WHERE role='admin' AND id<>'member-admin'")
                c.execute("UPDATE members SET username=CASE WHEN username IS NULL OR username='' THEN CASE WHEN id='member-admin' THEN 'admin' ELSE lower(replace(replace(name,' ','_'),'@','_')) END ELSE username END WHERE username IS NULL OR username=''")
                bootstrap_password=os.getenv('DAEP_BOOTSTRAP_ADMIN_PASSWORD','')
                if bootstrap_password and len(bootstrap_password)>=12:
                    c.execute("UPDATE members SET password_hash=?,password_status='ACTIVE' WHERE id='member-admin' AND (password_hash IS NULL OR password_hash='')",(hash_password(bootstrap_password),))
                c.execute("INSERT INTO schema_migrations(version,applied_at) VALUES('0007-platform-admin-boundary',?) ON CONFLICT (version) DO NOTHING",(now(),))
                c.execute('CREATE INDEX IF NOT EXISTS idx_messages_inbox ON messages(recipient_member_id,status,seq)')
                c.execute('CREATE INDEX IF NOT EXISTS idx_messages_tenant_seq ON messages(tenant_id,seq)')
                c.execute("INSERT INTO project_members(project_id,member_id,role,joined_at) SELECT id,created_by,'owner',created_at FROM projects WHERE created_by IS NOT NULL ON CONFLICT(project_id,member_id) DO NOTHING")
                c.execute("INSERT INTO project_members(project_id,member_id,role,joined_at) SELECT DISTINCT r.project_id,a.member_id,'member',t.created_at FROM assignments a JOIN tasks t ON t.id=a.task_id JOIN requirements r ON r.id=t.requirement_id ON CONFLICT(project_id,member_id) DO NOTHING")
            # Keep direct init() callers (including maintenance scripts and tests) schema-complete.

    return init, bootstrap

__all__ = ["build_database_initializer"]
