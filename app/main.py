import os, json, uuid, asyncio, hashlib, base64, secrets, urllib.parse, urllib.request, time, contextvars, hmac, re
from datetime import datetime, timezone, timedelta
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect, Cookie, Request
from fastapi.responses import FileResponse, RedirectResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.artifact_quality import assess_artifact_quality
from app.workflow_node_schema import validate_workflow_node_config

ADMIN_TOKEN=os.getenv('DAEP_ADMIN_TOKEN','change-me-before-use')
@asynccontextmanager
async def lifespan(app):
    bootstrap()
    yield

app=FastAPI(title='DAEP Enterprise Platform API',version='1.0.0-rc9',description='Task-centric distributed agent engineering platform',lifespan=lifespan)
ROOT_DIR=os.path.dirname(os.path.dirname(__file__))
WEB2_DIST_DIR=os.path.join(ROOT_DIR,'web2.0','dist')
if os.path.isdir(os.path.join(WEB2_DIST_DIR,'assets')):
    app.mount('/assets',StaticFiles(directory=os.path.join(WEB2_DIST_DIR,'assets')),name='web-assets')
app.add_middleware(CORSMiddleware,allow_origins=os.getenv('CORS_ORIGINS','http://localhost:3000').split(','),allow_credentials=False,allow_methods=['*'],allow_headers=['*'])
@app.middleware('http')
async def tenant_context(request, call_next):
    token=request.headers.get('authorization','')
    tok=token[7:] if token.startswith('Bearer ') else ''
    reset_tenant=_tenant_ctx.set('')
    reset_member=_member_ctx.set('')
    reset_agent=_agent_ctx.set('')
    reset_lifecycle=_lifecycle_action_ctx.set('')
    reset_admin=_admin_ctx.set(False)
    reset_service=_service_ctx.set(False)
    if tok:
        try:
            digest=hashlib.sha256(tok.encode()).hexdigest()
            lookup_reset=_auth_lookup_ctx.set(True)
            try:
                with conn() as c:
                    row=c.execute("SELECT tenant_id,role FROM daep_authenticate_member(?,?)",(digest,now())).fetchone()
            finally:
                _auth_lookup_ctx.reset(lookup_reset)
            if row:
                _tenant_ctx.set(row['tenant_id'])
                _admin_ctx.set(row['role']=='admin' and row['tenant_id']=='tenant-default')
        except Exception:
            pass
    try:
        return await call_next(request)
    finally:
        _tenant_ctx.reset(reset_tenant); _member_ctx.reset(reset_member); _agent_ctx.reset(reset_agent); _lifecycle_action_ctx.reset(reset_lifecycle); _admin_ctx.reset(reset_admin); _service_ctx.reset(reset_service)

@app.middleware('http')
async def security_headers(request, call_next):
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    return response

class ProjectIn(BaseModel): name:str=Field(min_length=1,max_length=160); description:str=Field(default='',max_length=5000); tenant_id:str=Field(default='tenant-default',min_length=1,max_length=120)
class ProjectMemberFunctionIn(BaseModel): work_function:str=Field(pattern='^(developer|tester|product|architect|other)$')
class RequirementIn(BaseModel): project_id:str; title:str=Field(min_length=1,max_length=200); description:str=Field(default='',max_length=10000); acceptance_criteria:list[str]=Field(default_factory=list)
class TaskIn(BaseModel): requirement_id:str; title:str=Field(min_length=1,max_length=200); description:str=Field(default='',max_length=10000); assignee_member_ids:list[str]=Field(default_factory=list); dependencies:list[str]=Field(default_factory=list)
class TaskDependenciesIn(BaseModel): dependencies:list[str]=Field(default_factory=list,max_length=100)
class ProgressIn(BaseModel): progress:int=Field(ge=0,le=100); note:str=Field(default='',max_length=2000)
class MessageIn(BaseModel): recipient_member_id:str; project_id:Optional[str]=None; task_id:Optional[str]=None; message_type:str='COLLABORATION'; title:str=Field(min_length=1,max_length=200); content:str=Field(min_length=1,max_length=20000); priority:str=Field(default='NORMAL',pattern='^(LOW|NORMAL|HIGH|URGENT)$')
class AckIn(BaseModel): status:str='ACKNOWLEDGED'
class AgentPresenceIn(BaseModel):
    agent_name:str=Field(min_length=1,max_length=120)
    capabilities:list[str]=Field(default_factory=list,max_length=50)
    protocols:list[str]=Field(default_factory=lambda:['mcp'],max_length=10)
    status:str=Field(default='AVAILABLE',pattern='^(AVAILABLE|BUSY|OFFLINE)$')
    metadata:dict=Field(default_factory=dict)
class DelegationIn(BaseModel):
    recipient_member_id:str=Field(min_length=1,max_length=120)
    agent_name:str=Field(min_length=1,max_length=120)
    reason:str=Field(default='',max_length=4000)
    expires_in_seconds:int=Field(default=86400,ge=60,le=604800)
class WorkPackageIn(BaseModel):
    title:str=Field(min_length=1,max_length=200)
    description:str=Field(default='',max_length=10000)
    assignee_member_id:str=Field(min_length=1,max_length=120)
    agent_name:str=Field(min_length=1,max_length=120)
    dependencies:list[str]=Field(default_factory=list)
    sla_seconds:Optional[int]=Field(default=None,ge=300,le=2592000)
class ArtifactIn(BaseModel): artifact_type:str=Field(min_length=1,max_length=80); uri:str=Field(min_length=1,max_length=2048); commit_sha:Optional[str]=None; metadata:dict=Field(default_factory=dict)
class WorkResultIn(BaseModel): outcome:str=Field(pattern='^(COMPLETE|FAILED)$'); summary:str=Field(min_length=1,max_length=5000); idempotency_key:str=Field(default='',max_length=200)
class WorkPackageScanIn(BaseModel): stale_after_seconds:int=Field(default=3600,ge=300,le=604800)
class WorkPackageReassignIn(BaseModel): assignee_member_id:str=Field(min_length=1,max_length=120); agent_name:str=Field(min_length=1,max_length=120); reason:str=Field(min_length=1,max_length=2000)
class ProjectDecisionIn(BaseModel):
    title:str=Field(min_length=1,max_length=200)
    decision:str=Field(min_length=1,max_length=4000)
    rationale:str=Field(default='',max_length=5000)
    accountable_member_id:str=Field(min_length=1,max_length=120)
    related_task_ids:list[str]=Field(default_factory=list,max_length=50)
    due_at:Optional[str]=Field(default=None,max_length=40)
class WorkflowStageIn(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    key:str=Field(min_length=1,max_length=80)
    order:int=Field(ge=1,le=100)
    approval_role:str=Field(default='none',pattern='^(none|owner|manager|reviewer)$')
    approval_member_id:Optional[str]=Field(default=None,min_length=1,max_length=120)
    sla_seconds:Optional[int]=Field(default=None,ge=300,le=2592000)
    next_keys:list[str]=Field(default_factory=list,max_length=30)
    node_config:dict=Field(default_factory=dict)
class WorkflowConfigIn(BaseModel):
    stages:list[WorkflowStageIn]=Field(min_length=1,max_length=30)
    enabled:bool=True
class WorkflowTemplateCreateIn(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    description:str=Field(default='',max_length=1000)
    category:str=Field(default='custom',min_length=1,max_length=40)
    visibility:str=Field(default='PRIVATE',max_length=16)
    stages:list[WorkflowStageIn]=Field(min_length=2,max_length=30)


class WorkflowTemplateUpdateIn(WorkflowTemplateCreateIn):
    expected_version:int=Field(ge=1)


class GateConfigIn(BaseModel):
    enabled:bool=True
    required_roles:list[str]=Field(default_factory=list,max_length=10)
    required_evidence:bool=False
    required_all_tasks_done:bool=False
    applies_to:str=Field(default='DONE',min_length=1,max_length=80)
class RequirementAcceptanceIn(BaseModel):
    decision:str=Field(pattern='^(APPROVE|REJECT)$')
    verified_criteria:list[int]=Field(default_factory=list,max_length=100)
    comment:str=Field(default='',max_length=4000)
def now(): return datetime.now(timezone.utc).isoformat()

# First-class user-owned Agent identity / MCP token lifecycle.
from app.agent_identity import register_agent_routes
DATABASE_URL=os.getenv('DATABASE_URL','')
PRIVILEGED_DATABASE_URL=os.getenv('DAEP_PRIVILEGED_DATABASE_URL','')
_tenant_ctx=contextvars.ContextVar('daep_tenant_id',default='')
_admin_ctx=contextvars.ContextVar('daep_platform_admin',default=False)
_auth_lookup_ctx=contextvars.ContextVar('daep_auth_lookup',default=False)
_service_ctx=contextvars.ContextVar('daep_internal_service',default=False)
_member_ctx=contextvars.ContextVar('daep_member_id',default='')
_lifecycle_action_ctx=contextvars.ContextVar('daep_lifecycle_action',default='')
_agent_ctx=contextvars.ContextVar('daep_agent_id',default='')

class _PGRow(dict):
    """Mapping row with legacy positional access for existing test assertions."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)
    def __eq__(self, other):
        if isinstance(other, tuple):
            return tuple(self.values()) == other
        return super().__eq__(other)
    def __iter__(self):
        return iter(self.values())

class _PGNoopCursor:
    rowcount = 0
    def fetchone(self): return None
    def fetchall(self): return []

class _PGCursor:
    def __init__(self, cur): self.cur=cur
    @property
    def rowcount(self): return self.cur.rowcount
    def fetchone(self):
        r=self.cur.fetchone()
        return None if r is None else _PGRow(r)
    def fetchall(self):
        return [_PGRow(r) for r in self.cur.fetchall()]
    def __iter__(self):
        return iter(self.fetchall())

class _PGConn:
    def __init__(self,url):
        import psycopg
        from psycopg.rows import dict_row
        self.c=psycopg.connect(url,row_factory=dict_row)
        self.c.execute("SELECT set_config('app.tenant_id', %s, false), set_config('app.member_id', %s, false), set_config('app.lifecycle_action', %s, false), set_config('app.platform_admin', %s, false), set_config('app.internal_service', %s, false), set_config('app.auth_lookup', %s, false)",(
            _tenant_ctx.get() or '', _member_ctx.get() or '', _lifecycle_action_ctx.get() or '',
            'true' if _admin_ctx.get() else 'false', 'true' if _service_ctx.get() else 'false',
            'true' if _auth_lookup_ctx.get() else 'false'))
    def __enter__(self): return self
    def __exit__(self,typ,val,tb):
        if typ: self.c.rollback()
        else: self.c.commit()
        self.c.close()
    def execute(self,sql,args=()):
        if sql.strip().upper() == 'PRAGMA FOREIGN_KEYS=ON':
            return _PGCursor(_PGNoopCursor())
        if stripped := sql.strip().upper():
            if stripped == "SELECT NAME FROM SQLITE_MASTER WHERE TYPE='TABLE'":
                sql="SELECT tablename AS name FROM pg_tables WHERE schemaname='public'"
                return _PGCursor(self.c.execute(sql))
        if sql.strip().upper() == 'BEGIN IMMEDIATE':
            sql='BEGIN'
        stripped=sql.strip()
        if stripped.upper().startswith('PRAGMA TABLE_INFO('):
            table=stripped[len('PRAGMA TABLE_INFO('):].split(')',1)[0].strip().strip("'\\\"")
            sql="SELECT ordinal_position - 1 AS cid, column_name AS name, data_type AS type, " \
                "CASE WHEN is_nullable='NO' THEN 1 ELSE 0 END AS notnull, column_default AS dflt_value, 0 AS pk " \
                "FROM information_schema.columns WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position"
            args=(table,)
        elif stripped.upper().startswith('PRAGMA INDEX_LIST('):
            table=stripped[len('PRAGMA INDEX_LIST('):].split(')',1)[0].strip().strip("'\\\"")
            sql="SELECT 0 AS seq, indexname AS name, CASE WHEN indisunique THEN 1 ELSE 0 END AS unique_flag, CASE WHEN indisunique THEN 1 ELSE 0 END AS unique, 'c' AS origin, 0 AS partial " \
                "FROM pg_indexes i JOIN pg_class c ON c.relname=i.indexname JOIN pg_index x ON x.indexrelid=c.oid " \
                "WHERE i.schemaname='public' AND i.tablename=%s ORDER BY i.indexname"
            args=(table,)
        elif stripped.upper().startswith('PRAGMA INDEX_INFO('):
            index=stripped[len('PRAGMA INDEX_INFO('):].split(')',1)[0].strip().strip("'\\\"")
            sql="SELECT 0 AS seqno, 0 AS cid, a.attname AS name FROM pg_index ix " \
                "JOIN pg_class c ON c.oid=ix.indexrelid JOIN pg_attribute a ON a.attrelid=ix.indrelid " \
                "AND a.attnum=ANY(ix.indkey) WHERE c.relname=%s ORDER BY a.attnum"
            args=(index,)
        else:
            insert_ignore = stripped.upper().startswith('INSERT OR IGNORE')
            sql=sql.replace('%','%%').replace('?','%s').replace('INSERT OR IGNORE','INSERT')
            if insert_ignore and 'ON CONFLICT' not in sql.upper():
                sql += ' ON CONFLICT DO NOTHING'
        return _PGCursor(self.c.execute(sql,args))
    def commit(self): self.c.commit()
    def rollback(self): self.c.rollback()
    def close(self): self.c.close()

def conn():
    if not DATABASE_URL.startswith(('postgresql://','postgres://')):
        raise RuntimeError('PostgreSQL is required: set DATABASE_URL to a PostgreSQL connection URL')
    privileged = _admin_ctx.get() or _service_ctx.get()
    if privileged:
        if not PRIVILEGED_DATABASE_URL:
            raise RuntimeError('DAEP_PRIVILEGED_DATABASE_URL is required for platform-admin and internal-service PostgreSQL operations')
        return _PGConn(PRIVILEGED_DATABASE_URL)
    return _PGConn(DATABASE_URL)

def begin_serialized_write(c):
    """PostgreSQL transaction semantics are required for serialized writes."""
    return None

def bootstrap():
    service_reset=_service_ctx.set(True)
    try:
        init()
    finally:
        _service_ctx.reset(service_reset)

def init():
    if not ADMIN_TOKEN or ADMIN_TOKEN == 'change-me-before-use' or len(ADMIN_TOKEN) < 32:
        raise RuntimeError('Set a unique DAEP_ADMIN_TOKEN of at least 32 characters before starting DAEP')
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
        admin_digest=hashlib.sha256(ADMIN_TOKEN.encode()).hexdigest()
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

def hash_password(password):
    salt=secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,310000)
    return 'pbkdf2_sha256$310000$'+base64.urlsafe_b64encode(salt).decode().rstrip('=')+'$'+base64.urlsafe_b64encode(digest).decode().rstrip('=')

def verify_password(password,encoded):
    try:
        scheme,iters,salt_b64,digest_b64=encoded.split('$',3)
        if scheme!='pbkdf2_sha256': return False
        salt=base64.urlsafe_b64decode(salt_b64+'===')
        expected=base64.urlsafe_b64decode(digest_b64+'===')
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,int(iters))
        return secrets.compare_digest(actual,expected)
    except Exception:
        return False

def issue_member_token(member_id):
    raw=secrets.token_urlsafe(48)
    digest=hashlib.sha256(raw.encode()).hexdigest()
    created=now()
    with conn() as c:
        c.execute("UPDATE members SET token=?,token_status='ACTIVE',token_created_at=?,token_revoked_at=NULL WHERE id=?",(digest,created,member_id))
    return raw

def actor(authorization):
    if not authorization or not authorization.startswith('Bearer '): raise HTTPException(401,'Bearer token required')
    token=hashlib.sha256(authorization[7:].encode()).hexdigest()
    lookup_reset=_auth_lookup_ctx.set(True)
    try:
        with conn() as c:
            r=c.execute("SELECT * FROM daep_authenticate_member(?,?)",(token,now())).fetchone()
    finally:
        _auth_lookup_ctx.reset(lookup_reset)
    if not r:
        try:
            from app.agent_identity import authenticate_agent_token
            ident=authenticate_agent_token(conn, authorization[7:])
            data={'id':ident['owner_member_id'],'tenant_id':ident['tenant_id'],'role':'developer','actor_type':'AGENT','agent_id':ident['agent_id'],'agent_status':ident['agent_status']}
            _tenant_ctx.set(data['tenant_id'])
            _member_ctx.set(data['id'])
            _admin_ctx.set(False)
            _agent_ctx.set(data['agent_id'])
            return data
        except HTTPException:
            raise HTTPException(401,'Invalid token')
    data=dict(r)
    data['actor_type']='MEMBER'
    _tenant_ctx.set(data.get('tenant_id',''))
    _member_ctx.set(data.get('id',''))
    _admin_ctx.set(is_admin(data))
    _agent_ctx.set('')
    return data

def is_admin(a): return a.get('role') == 'admin' and a.get('tenant_id') == 'tenant-default'

def require_member_actor(a):
    if a.get('actor_type') != 'MEMBER':
        raise HTTPException(403,'Human Member authentication required')

def require_project_planning_access(c, project_id, a):
    """Allow project product owners to create requirements and tasks, without granting governance rights."""
    require_project_access(c,project_id,a,write=False)
    project=c.execute('SELECT status FROM projects WHERE id=?',(project_id,)).fetchone()
    if project and project['status']=='CLOSED':
        raise HTTPException(409,'Project is closed')
    if is_admin(a): return
    if a.get('actor_type')=='AGENT':
        raise HTTPException(403,'Agent cannot create project requirements or tasks')
    row=c.execute('SELECT role,work_function FROM project_members WHERE project_id=? AND member_id=?',(project_id,a['id'])).fetchone()
    if not row or (row['role'] not in ('owner','manager') and row['work_function']!='product'):
        raise HTTPException(403,'Project manager or product work function required')
def require_agent_task_grant(c, a, task_id, action):
    """Authorize one narrowly scoped Agent action using its accepted owner-issued grant."""
    if a.get('actor_type') != 'AGENT' or not a.get('agent_id'):
        raise HTTPException(403,'Agent identity required')
    allowed_actions={'task.read','task.progress.report','task.blocked.report','task.artifact.submit'}
    if action not in allowed_actions:
        raise HTTPException(403,'Agent action is not delegable')
    # PostgreSQL lock order is intentionally task -> grant. Grant revocation
    # already locks the task before updating the grant; using the same order
    # prevents a revoke-vs-execution deadlock and closes the check/update gap.
    task_lock_sql="SELECT id FROM tasks WHERE id=?"
    if DATABASE_URL.startswith(('postgresql://','postgres://')):
        task_lock_sql += " FOR UPDATE"
    if not c.execute(task_lock_sql,(task_id,)).fetchone():
        raise HTTPException(403,'Task is not available')
    sql="""SELECT g.*,ag.status AS agent_status,ag.owner_member_id AS current_owner_member_id,
        ag.tenant_id AS agent_tenant_id,owner.password_status AS owner_status,
        owner.tenant_id AS owner_tenant_id,p.status AS project_status,
        p.tenant_id AS project_tenant_id,t.status AS task_status
        FROM agent_task_grants g
        JOIN agents ag ON ag.id=g.agent_id
        JOIN members owner ON owner.id=g.owner_member_id
        JOIN tasks t ON t.id=g.task_id
        JOIN requirements r ON r.id=t.requirement_id AND r.project_id=g.project_id
        JOIN projects p ON p.id=g.project_id
        WHERE g.task_id=? AND g.agent_id=? AND g.tenant_id=?"""
    if DATABASE_URL.startswith(('postgresql://','postgres://')):
        sql += " FOR UPDATE OF g"
    grant=c.execute(sql,(task_id,a['agent_id'],a.get('tenant_id','tenant-default'))).fetchone()
    if not grant:
        raise HTTPException(403,'No AgentTaskGrant authorizes this task')
    stamp=now()
    if grant['status']!='ACCEPTED' or grant['expires_at']<=stamp:
        raise HTTPException(403,'An active accepted AgentTaskGrant is required')
    if grant['agent_status']!='ACTIVE' or grant['current_owner_member_id']!=grant['owner_member_id']:
        raise HTTPException(403,'Agent identity or ownership is no longer valid')
    if grant['owner_status']!='ACTIVE' or grant['owner_tenant_id']!=grant['tenant_id']:
        raise HTTPException(403,'Agent owner account is not active')
    if grant['owner_member_id']!=a.get('id') or grant['agent_tenant_id']!=grant['tenant_id']:
        raise HTTPException(403,'Agent owner or tenant relationship mismatch')
    if grant['project_tenant_id']!=grant['tenant_id'] or grant['tenant_id']!=a.get('tenant_id'):
        raise HTTPException(403,'Agent task grant tenant mismatch')
    if grant['project_status']!='ACTIVE':
        raise HTTPException(409,'Project is not active')
    if grant['task_status'] in ('DONE','CANCELLED','CLOSED','ARCHIVED'):
        raise HTTPException(409,'Task is not available for Agent execution')
    assignees=c.execute("""SELECT a.member_id,m.tenant_id,m.password_status FROM assignments a
        JOIN members m ON m.id=a.member_id WHERE a.task_id=?""",(task_id,)).fetchall()
    if len(assignees)!=1 or assignees[0]['member_id']!=grant['human_assignee_member_id']:
        raise HTTPException(403,'Task human assignee changed or is ambiguous')
    if grant['authorized_by_member_id']!=grant['human_assignee_member_id']:
        raise HTTPException(403,'Task grant authorizer does not match the human assignee')
    if assignees[0]['tenant_id']!=grant['tenant_id'] or assignees[0]['password_status']!='ACTIVE':
        raise HTTPException(403,'Current human task assignee is not active in this tenant')
    try:
        scope=json.loads(grant['scope_json'] or '[]')
    except (TypeError,ValueError):
        raise HTTPException(403,'Agent grant scope is invalid')
    if not isinstance(scope,list) or action not in scope:
        raise HTTPException(403,'Agent grant does not include the requested action')
    return grant

def enqueue_member_notification(c, recipient_member_id, tenant_id, task_id, project_id,
                                message_type, title, content, priority='NORMAL', idempotency_key=None):
    """Persist a durable Member inbox item and its broker outbox envelope."""
    preference = c.execute(
        "SELECT collaboration_grant_events,collaboration_expiry_reminders "
        "FROM member_notification_preferences WHERE member_id=? AND tenant_id=?",
        (recipient_member_id, tenant_id),
    ).fetchone()
    if preference:
        if message_type == 'AGENT_COLLABORATION_GRANT' and not preference['collaboration_grant_events']:
            return None
        if message_type == 'AGENT_COLLABORATION_GRANT_REMINDER' and not preference['collaboration_expiry_reminders']:
            return None
    if idempotency_key and c.execute(
        'SELECT 1 FROM events WHERE idempotency_key=?', (idempotency_key,)
    ).fetchone():
        return None
    created=now()
    message_id='msg_'+uuid.uuid4().hex[:12]
    c.execute(
        'INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at,acked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
        (message_id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,'PENDING',created,None),
    )
    payload={'message_id':message_id,'recipient_member_id':recipient_member_id,
             'project_id':project_id,'task_id':task_id,'message_type':message_type,
             'title':title,'content':content,'priority':priority}
    c.execute(
        'INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',
        ('obx_'+uuid.uuid4().hex,'message.created',json.dumps(payload),'PENDING',0,created,created,tenant_id),
    )
    event(c,'notification.queued',recipient_member_id,task_id,
          {'message_id':message_id,'message_type':message_type,'idempotency_key':idempotency_key},
          key=idempotency_key,tenant_override=tenant_id)
    return message_id

@app.get('/',include_in_schema=False)
def web_app():
    index=os.path.join(WEB2_DIST_DIR,'index.html')
    if not os.path.isfile(index):
        raise HTTPException(503,'Web application assets are not built')
    return FileResponse(index)
