import os, json, uuid, asyncio, hashlib, base64, secrets, urllib.parse, urllib.request, time, hmac, re
from datetime import datetime, timezone, timedelta
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect, Cookie, Request
from fastapi.responses import FileResponse, RedirectResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from app.core.auth.passwords import hash_password, verify_password
from app.core.auth.workers import build_worker_auth_service
from app.core.access.policies import build_access_policy_services, task_project
from app.core.audit.events import build_event_service

from app.core.quality.artifacts import assess_artifact_quality, DEFAULT_ARTIFACT_QUALITY_POLICY, QUALITY_POLICY_FIELDS
from app.core.quality.policy import (
    validate_artifact_quality_policy, project_artifact_quality_policy,
    effective_artifact_quality_policy, artifact_quality_policy_snapshot,
)
from app.workflow.engine.transitions import (
    record_task_review_stage, record_task_review_rejection_stage,
    record_human_task_completion,
)
from app.workflow.engine.work_packages import build_work_package_services

from app.workflow.engine.governance import (
    DEFAULT_PROJECT_WORKFLOW, SYSTEM_GOVERNANCE_GATES, validate_workflow_node_config, project_role,
    project_workflow_config, active_workflow_run_stages,
    enforce_workflow_transition, project_gate_config, enforce_project_gate,
    enforce_workflow_exit, enforce_workflow_stage,
)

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

from app.core.schemas import (
    ProjectIn, ProjectMemberFunctionIn, RequirementIn, TaskIn, TaskDependenciesIn,
    ProgressIn, MessageIn, AckIn, AgentPresenceIn, DelegationIn, WorkPackageIn, ArtifactIn,
    WorkResultIn, WorkPackageScanIn, WorkPackageReassignIn, ProjectDecisionIn, WorkflowStageIn,
    WorkflowConfigIn, WorkflowTemplateCreateIn, WorkflowTemplateUpdateIn, GateConfigIn, RequirementAcceptanceIn,
)

def now(): return datetime.now(timezone.utc).isoformat()

# First-class user-owned Agent identity / MCP token lifecycle.
from app.api.agents.identity import register_agent_routes
from app.api.auth.oidc import register_oidc_routes
from app.api.auth.profile import register_profile_routes
from app.api.auth.password import register_password_routes
from app.core.database.context import (
    _tenant_ctx, _admin_ctx, _auth_lookup_ctx, _service_ctx,
    _member_ctx, _lifecycle_action_ctx, _agent_ctx,
)
from app.core.database.connection import (
    DATABASE_URL, PRIVILEGED_DATABASE_URL,
    _PGRow, _PGNoopCursor, _PGCursor, _PGConn,
    conn, begin_serialized_write,
)

from app.core.database.initialization import build_database_initializer
init, bootstrap = build_database_initializer(
    conn=conn, now=now, hash_password=hash_password,
    admin_token=ADMIN_TOKEN, service_ctx=_service_ctx,
)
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
            from app.api.agents.identity import authenticate_agent_token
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

@app.post('/api/v1/auth/logout')
def logout(authorization:str=Header(None)):
    a=actor(authorization)
    require_member_actor(a)
    with conn() as c:
        stamp=now()
        c.execute("UPDATE members SET token_status='REVOKED',token_revoked_at=? WHERE id=?",(stamp,a['id']))
        event(c,'member.logout',a['id'],None,{'member_id':a['id']},tenant_override=a.get('tenant_id','tenant-default'))
    return {'logged_out':True}

# Platform tenant/member administration routes are registered below.

































require_worker = build_worker_auth_service(
    conn=conn,
    service_ctx=_service_ctx,
    admin_token=ADMIN_TOKEN,
)


_event_service = build_event_service(now=now, agent_ctx=_agent_ctx)

def event(c,typ,member,task,payload,key=None,tenant_override=None):
    return _event_service(c,typ,member,task,payload,key=key,tenant_override=tenant_override)

from app.core.quality.services import build_task_quality_services
_task_quality_services = build_task_quality_services(
    task_project=task_project,
    project_artifact_quality_policy=project_artifact_quality_policy,
    DEFAULT_ARTIFACT_QUALITY_POLICY=DEFAULT_ARTIFACT_QUALITY_POLICY,
    assess_artifact_quality=assess_artifact_quality,
    effective_artifact_quality_policy=effective_artifact_quality_policy,
    now=now,
    event=event,
)
enforce_required_artifact_types = _task_quality_services["enforce_required_artifact_types"]
evaluate_task_quality_for_stage = _task_quality_services["evaluate_task_quality_for_stage"]
regression_quality_gate = _task_quality_services["regression_quality_gate"]
ensure_task_regressions = _task_quality_services["ensure_task_regressions"]
evaluate_task_regression_gate = _task_quality_services["evaluate_task_regression_gate"]
enforce_task_risk_resolution = _task_quality_services["enforce_task_risk_resolution"]
enforce_task_quality_stage = _task_quality_services["enforce_task_quality_stage"]
artifact_version_quality = _task_quality_services["artifact_version_quality"]
record_project_quality_risks = _task_quality_services["record_project_quality_risks"]
_work_package_services = build_work_package_services(now=now, event=event)
sync_work_package_parent = _work_package_services["sync_work_package_parent"]

from app.agents.services.task_grants import build_task_grant_services

_task_grant_services = build_task_grant_services(now=now, event=event, DATABASE_URL=DATABASE_URL)
AGENT_TASK_GRANT_SCOPES = _task_grant_services["AGENT_TASK_GRANT_SCOPES"]
require_agent_task_grant = _task_grant_services["require_agent_task_grant"]
_access_policy_services = build_access_policy_services(
    require_agent_task_grant=require_agent_task_grant,
)
is_admin = _access_policy_services["is_admin"]
require_member_actor = _access_policy_services["require_member_actor"]
require_project_planning_access = _access_policy_services["require_project_planning_access"]
require_project_access = _access_policy_services["require_project_access"]
require_task_access = _access_policy_services["require_task_access"]
_grant_effective_status = _task_grant_services["_grant_effective_status"]
_grant_task_context = _task_grant_services["_grant_task_context"]
_lock_agent_policy_task = _task_grant_services["_lock_agent_policy_task"]
_lock_member_agent_grants = _task_grant_services["_lock_member_agent_grants"]
_ensure_agent_task_policy = _task_grant_services["_ensure_agent_task_policy"]
_active_agent_grants = _task_grant_services["_active_agent_grants"]
_close_task_agent_grants = _task_grant_services["_close_task_agent_grants"]
_revoke_task_agent_grants_for_assignee_change = _task_grant_services["_revoke_task_agent_grants_for_assignee_change"]
_agent_policy_payload = _task_grant_services["_agent_policy_payload"]
from app.workflow.engine.transitions import build_workflow_transition_services
_workflow_transition_services = build_workflow_transition_services(
    begin_serialized_write=begin_serialized_write,
    _lock_agent_policy_task=_lock_agent_policy_task,
    task_project=task_project,
    active_workflow_run_stages=active_workflow_run_stages,
    project_workflow_config=project_workflow_config,
    enforce_workflow_exit=enforce_workflow_exit,
    enforce_workflow_transition=enforce_workflow_transition,
    enforce_workflow_stage=enforce_workflow_stage,
    enforce_project_gate=enforce_project_gate,
    project_gate_config=project_gate_config,
    _close_task_agent_grants=_close_task_agent_grants,
    event=event,
    now=now,
    _agent_ctx=_agent_ctx,
)
enforce_task_review_request = _workflow_transition_services["enforce_task_review_request"]
enforce_agent_execution_acceptance = _workflow_transition_services["enforce_agent_execution_acceptance"]
enforce_orchestrated_stage_exit = _workflow_transition_services["enforce_orchestrated_stage_exit"]
transition_task_workflow = _workflow_transition_services["transition_task_workflow"]

from app.api.projects.governance import register_project_governance_routes
register_project_governance_routes(
    app, conn, actor, require_project_access, require_member_actor,
    begin_serialized_write, is_admin, event, now, DATABASE_URL,
    ProjectDecisionIn, task_project,
)

from app.api.projects.quality_risks import register_project_quality_risk_routes
register_project_quality_risk_routes(
    app, conn, actor, require_project_access, begin_serialized_write,
    project_role, is_admin, event, now, DATABASE_URL,
)

from app.api.artifacts.review import register_artifact_review_routes
register_artifact_review_routes(
    app, conn, actor, begin_serialized_write, require_task_access,
    require_agent_task_grant, task_project, is_admin, artifact_quality_policy_snapshot,
    artifact_version_quality, record_project_quality_risks, ensure_task_regressions,
    event, enforce_required_artifact_types, enforce_task_quality_stage,
    enforce_task_risk_resolution, enforce_agent_execution_acceptance,
    active_workflow_run_stages, project_workflow_config, enforce_workflow_transition,
    enforce_workflow_exit, enforce_workflow_stage, _close_task_agent_grants,
    record_human_task_completion, record_task_review_rejection_stage,
    sync_work_package_parent, DATABASE_URL, now,
)

from app.api.tasks.work_packages import register_work_package_routes
register_work_package_routes(
    app, conn, actor, begin_serialized_write, require_task_access, require_project_access,
    task_project, event, now, DATABASE_URL, _lock_agent_policy_task,
    _revoke_task_agent_grants_for_assignee_change,
)

from app.api.projects.lifecycle import register_project_lifecycle_routes
register_project_lifecycle_routes(
    app, conn, actor, require_member_actor, require_project_access,
    require_project_planning_access, is_admin, begin_serialized_write, event, now,
    ProjectIn, _lifecycle_action_ctx,
)

from app.api.projects.members import register_project_member_routes
register_project_member_routes(
    app, conn, actor, require_project_access, is_admin, event, now,
    ProjectMemberFunctionIn, begin_serialized_write, _lock_member_agent_grants,
    _lock_agent_policy_task, _revoke_task_agent_grants_for_assignee_change,
    enqueue_member_notification,
)

from app.api.agents.assignment import register_agent_assignment_routes, register_delegation_routes
register_agent_assignment_routes(
    app, conn, actor, begin_serialized_write, task_project,
    require_project_access, is_admin, event, now, DATABASE_URL,
)
register_delegation_routes(
    app, conn, actor, require_member_actor, require_task_access,
    require_project_access, task_project, begin_serialized_write, event, now, DATABASE_URL,
)

register_agent_routes(app, conn, actor, is_admin, require_project_access, event, now,
                      begin_serialized_write, _lock_member_agent_grants)

from app.api.agents.presence import register_project_agent_presence_routes
register_project_agent_presence_routes(app, conn, actor, require_project_access, event, now, AgentPresenceIn)

from app.api.agents.grants import register_agent_grant_routes
register_agent_grant_routes(
    app, conn, actor, event, begin_serialized_write, require_project_access,
    DATABASE_URL, now, _task_grant_services,
)

from app.api.agents.collaboration import register_agent_collaboration_routes
register_agent_collaboration_routes(
    app, conn, actor, event, now, begin_serialized_write,
    _lock_agent_policy_task, _grant_task_context, _ensure_agent_task_policy, DATABASE_URL,
    enqueue_member_notification, _lock_member_agent_grants,
)

from app.api.notifications.governance import register_notification_governance_routes
register_notification_governance_routes(app, conn, actor, now)
from app.api.notifications.delivery import register_notification_delivery_routes
notification_delivery_helpers = register_notification_delivery_routes(
    app, conn, actor, now, AckIn, require_task_access, require_worker,
    DATABASE_URL, is_admin, begin_serialized_write, require_project_access, event,
)
project_message_delivery_health = notification_delivery_helpers["project_message_delivery_health"]

from app.api.projects.governance_snapshot import register_project_governance_snapshot_routes
register_project_governance_snapshot_routes(
    app, conn, actor, require_project_access, project_message_delivery_health,
)
from app.api.projects.audit import register_project_audit_routes
register_project_audit_routes(app, conn, actor, require_project_access)
from app.api.tasks.mine import register_my_task_routes
register_my_task_routes(app, conn, actor)
from app.workflow.api.agent_execution import register_workflow_agent_execution_routes
register_workflow_agent_execution_routes(
    app, conn, actor, require_project_access, require_task_access, require_worker, now,
    enqueue_notification=enqueue_member_notification,
)
from app.workflow.api.runs import register_workflow_run_routes
register_workflow_run_routes(
    app, conn, actor, require_project_access, now,
    advance_task=lambda c, tid, target, member_id, comment: transition_task_workflow(
        c, tid, target, member_id, comment),
    sync_work_package_parent=lambda c, tid, member_id, trigger: sync_work_package_parent(
        c, tid, member_id, trigger),
)
from app.api.requirements.analysis import register_requirement_analysis_routes
register_requirement_analysis_routes(app, conn, actor, require_project_access, event, now)
from app.api.integrations.gitlab_evidence import register_gitlab_evidence_routes
register_gitlab_evidence_routes(app, conn, actor, require_project_access, now, event, begin_serialized_write)

from app.api.requirements.crud import register_requirement_crud_routes
register_requirement_crud_routes(
    app, conn, actor, require_project_access, require_project_planning_access,
    is_admin, evaluate_task_quality_for_stage, enforce_task_risk_resolution, event, now,
)
from app.api.tasks.crud import register_task_crud_routes
register_task_crud_routes(
    app, conn, actor, require_agent_task_grant, require_task_access,
    require_project_planning_access, require_project_access, task_project,
    project_workflow_config, event, now,
)


from app.api.tasks.status import register_task_status_routes
register_task_status_routes(
    app, conn, actor, require_agent_task_grant, require_task_access, task_project,
    active_workflow_run_stages, project_workflow_config, enforce_workflow_transition,
    enforce_orchestrated_stage_exit, enforce_task_review_request, enforce_task_quality_stage,
    record_task_review_stage, sync_work_package_parent, event, now,
)
from app.api.tasks.workflow import register_task_workflow_transition_route
register_task_workflow_transition_route(
    app, conn, actor, require_member_actor, task_project, active_workflow_run_stages,
    project_workflow_config, is_admin, require_project_access, require_task_access,
    enforce_workflow_transition, enforce_workflow_stage, enforce_task_quality_stage,
    transition_task_workflow, event, sync_work_package_parent, enforce_orchestrated_stage_exit,
    enforce_task_review_request, record_task_review_stage,
)

from app.workflow.api.configuration import register_workflow_configuration_routes
register_workflow_configuration_routes(
    app, conn, actor, require_member_actor, require_project_access, now, is_admin, project_role,
    validate_workflow_node_config, DEFAULT_PROJECT_WORKFLOW, event,
)


from app.api.members import register_platform_member_admin_routes
register_platform_member_admin_routes(
    app, conn, actor, is_admin, now, event, begin_serialized_write,
    _lock_member_agent_grants, _lock_agent_policy_task, hash_password,
)


from app.api.projects.quality import register_project_quality_routes
register_project_quality_routes(
    app, conn, actor, require_project_access, project_artifact_quality_policy,
    artifact_version_quality, validate_artifact_quality_policy, begin_serialized_write,
    is_admin, project_role, now, event,
)

from app.api.tasks.regressions import register_task_regression_routes
register_task_regression_routes(
    app, conn, actor, require_agent_task_grant, require_task_access,
    begin_serialized_write, DATABASE_URL, now, assess_artifact_quality,
    artifact_quality_policy_snapshot, task_project, event,
)

from app.api.members_create import register_member_creation_route
register_member_creation_route(app, conn, actor, is_admin, now, hash_password)

from app.api.projects.operations import register_project_operations_routes
register_project_operations_routes(app, conn, actor, require_project_access)

register_profile_routes(app, conn, actor, require_member_actor, event)
register_password_routes(app, conn, actor, require_member_actor, verify_password, hash_password, issue_member_token)

_oidc_helpers = register_oidc_routes(app, conn=conn, now=now, service_ctx=_service_ctx)
_oidc_state_record = _oidc_helpers['_oidc_state_record']
_verify_oidc_browser_state = _oidc_helpers['_verify_oidc_browser_state']
_consume_oidc_state = _oidc_helpers['_consume_oidc_state']


from app.api.agents.identity_lookup import register_bound_agent_identity_route
register_bound_agent_identity_route(app, conn, actor, require_project_access)

from app.api.agents.my_tasks import register_agent_my_tasks_route
register_agent_my_tasks_route(app, conn, actor)

from app.api.integrations.git_webhook import register_git_webhook_route
register_git_webhook_route(app, conn, event, _service_ctx, _tenant_ctx, _admin_ctx)

from app.api.tasks.work_results import register_work_result_route
register_work_result_route(
    app, conn, actor, require_member_actor, begin_serialized_write, require_task_access,
    DATABASE_URL, task_project, active_workflow_run_stages, project_workflow_config,
    enforce_workflow_transition, enforce_orchestrated_stage_exit, now,
    record_task_review_stage, sync_work_package_parent, event,
)

from app.api.messages import register_message_route
register_message_route(
    app, conn, actor, require_member_actor, require_task_access, task_project,
    require_project_access, is_admin, now, event,
)

from app.api.agents.reminders import register_collaboration_reminder_route
register_collaboration_reminder_route(app, conn, require_worker, begin_serialized_write, event, enqueue_member_notification)

from app.api.realtime.websocket import register_notification_websocket_route
register_notification_websocket_route(app, conn, DATABASE_URL, now, _auth_lookup_ctx, _tenant_ctx, _admin_ctx)

from app.api.auth.login import register_password_login_route
register_password_login_route(app, conn, verify_password, issue_member_token)


from app.api.system.health import register_health_routes
register_health_routes(app, lambda: conn(), _service_ctx, DATABASE_URL)

@app.get('/{path:path}',include_in_schema=False)
def web_app_spa(path: str):
    # API namespaces must never fall through to the SPA document. Unknown API
    # versions/endpoints should remain genuine 404 responses, not HTML 200s.
    if (path == 'api' or path.startswith('api/')
            or path == 'v2' or path.startswith('v2/')
            or path == 'static' or path.startswith('static/')):
        raise HTTPException(404,'Not found')
    index=os.path.join(WEB2_DIST_DIR,'index.html')
    if not os.path.isfile(index):
        raise HTTPException(503,'Web application assets are not built')
    requested=os.path.abspath(os.path.join(WEB2_DIST_DIR,path))
    try:
        inside_dist=os.path.commonpath([requested,os.path.abspath(WEB2_DIST_DIR)])==os.path.abspath(WEB2_DIST_DIR)
    except ValueError:
        inside_dist=False
    if inside_dist and os.path.isfile(requested):
        return FileResponse(requested)
    return FileResponse(index)