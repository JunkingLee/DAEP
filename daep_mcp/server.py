"""DAEP MCP stdio adapter. The member controls and launches this process locally. Prefer DAEP_AGENT_TOKEN for first-class Agent identity; DAEP_MEMBER_TOKEN remains a compatibility fallback."""
import json, os, urllib.request, urllib.error, urllib.parse
from mcp.server.fastmcp import FastMCP

API=os.getenv('DAEP_API_URL','http://127.0.0.1:8000').rstrip('/')
TOKEN=os.getenv('DAEP_AGENT_TOKEN','')
if not TOKEN: TOKEN=os.getenv('DAEP_MEMBER_TOKEN','')  # backwards-compatible fallback
mcp=FastMCP('DAEP Engineering Platform')

def _agent_path_allowed(method, path):
    # Agent credentials never inherit the owner's Member permissions.
    route=urllib.parse.urlsplit(path).path
    if method=='GET' and route in (
        '/api/v1/mcp/context',
        '/api/v1/agents/me/grants',
        '/api/v1/agents/me/collaboration-grants',
    ):
        return True
    parts=route.strip('/').split('/')
    # An Agent may submit analysis into its actively bound project; Human review remains separate.
    if method=='POST' and len(parts)==5 and parts[:3]==['api','v1','projects'] and parts[3] and parts[4]=='requirement-analyses':
        return True
    if parts[:3]==['api','v1','projects'] and len(parts)>=5 and parts[3] and parts[4]=='requirement-intakes':
        return ((method=='GET' and len(parts)==6 and parts[5]=='assigned') or
                (method=='POST' and len(parts)==7 and bool(parts[5]) and parts[6] in ('claim','release')))
    if method == 'GET' and parts[:3] == ['api', 'v1', 'projects'] and len(parts) in (6, 7):
        if parts[3] and parts[4:6] == ['requirement-analyses', 'mine']:
            return len(parts) == 6 or bool(parts[6])
    if method == 'POST' and len(parts) == 5 and parts[:3] == ['api', 'v1', 'collaboration-proposals']:
        return bool(parts[3]) and parts[4] == 'withdraw'
    # Preserve the pre-existing Agent Task Grant acceptance route.
    if method=='POST' and len(parts)==5 and parts[:3]==['api','v1','agent-grants'] and parts[4]=='accept' and parts[3]:
        return True
    if method=='POST' and len(parts)==5 and parts[:2]==['api','v1'] and parts[2]=='collaboration-grants' and parts[4]=='accept' and parts[3]:
        return True
    if len(parts)==4 and parts[:2]==['api','v1'] and parts[2]=='tasks' and parts[3]:
        return method=='GET'
    if len(parts)==5 and parts[:2]==['api','v1'] and parts[2]=='tasks' and parts[3]:
        if parts[4]=='collaboration-messages':
            return method in ('GET','POST')
        if parts[4]=='collaboration-proposals':
            return method in ('GET','POST')
        return (method=='POST' and parts[4] in ('progress','blocked','artifacts')) or (method=='GET' and parts[4] in ('artifacts','artifact-versions','artifact-quality'))
    return False


def call(method, path, payload=None):
    if not TOKEN:
        raise RuntimeError('Set DAEP_AGENT_TOKEN in the MCP process environment')
    if TOKEN.startswith('daep_at_') and not _agent_path_allowed(method, path):
        raise RuntimeError('Agent tokens may only use Grant-scoped task tools; owner Member permissions are not inherited')
    data=None if payload is None else json.dumps(payload).encode()
    req=urllib.request.Request(API+path,data=data,method=method,headers={
        'Authorization':'Bearer '+TOKEN,'Content-Type':'application/json','Accept':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=20) as r:
            raw=r.read()
            content_type=r.headers.get('Content-Type','')
            if 'json' in content_type:
                return json.loads(raw) if raw else {'ok':True}
            return {'content_type':content_type,'body':raw.decode('utf-8',errors='replace')}
    except urllib.error.HTTPError as e:
        detail=e.read().decode(errors='replace')
        raise RuntimeError(f'DAEP API {e.code}: {detail}') from e
    except urllib.error.URLError as e:
        raise RuntimeError(f'Cannot reach DAEP API at {API}: {e}') from e

@mcp.tool()
def get_agent_context() -> dict:
    """Identify the connected Agent, its owner and its explicitly bound projects."""
    return call('GET','/api/v1/mcp/context')

@mcp.tool()
def list_my_agent_tasks() -> dict:
    """List owner-authorized task grants addressed to this Agent identity."""
    return call('GET','/api/v1/agents/me/grants')

@mcp.tool()
def list_my_agent_grants() -> dict:
    """List active owner-authorized task grants for this Agent identity."""
    return call('GET','/api/v1/agents/me/grants')

@mcp.tool()
def accept_agent_task(grant_id: str) -> dict:
    """Accept an owner-authorized task grant addressed to this Agent identity."""
    return call('POST',f'/api/v1/agent-grants/{grant_id}/accept',{})

@mcp.tool()
def accept_agent_task_grant(grant_id: str) -> dict:
    """Accept an owner-authorized task grant addressed to this Agent identity."""
    return call('POST',f'/api/v1/agent-grants/{grant_id}/accept',{})

@mcp.tool()
def get_my_tasks() -> list:
    """List tasks assigned to the authenticated member. Agent tokens should call list_my_agent_tasks."""
    return call('GET','/api/v1/me/tasks')

@mcp.tool()
def accept_agent_task_assignment(assignment_id: str) -> dict:
    """Accept an assignment explicitly addressed to this Agent identity."""
    return call('POST',f'/api/v1/agent-assignments/{assignment_id}/accept',{})

@mcp.tool()
def list_agent_task_assignments(task_id: str) -> dict:
    """List Agent assignments for a task; requires project access."""
    return call('GET',f'/api/v1/tasks/{task_id}/agent-assignments')

@mcp.tool()
def assign_task_to_agent(task_id: str, agent_id: str) -> dict:
    """Assign a task to an active Agent bound to the same project; requires project manager authority."""
    return call('POST',f'/api/v1/tasks/{task_id}/agent-assignments',{'agent_id':agent_id})

@mcp.tool()
def revoke_agent_task_assignment(assignment_id: str, reason: str = '') -> dict:
    """Revoke an active Agent task assignment; requires project manager authority."""
    return call('POST',f'/api/v1/agent-assignments/{assignment_id}/revoke',{'reason':reason})

def _requirement_intake_path(project_id: str, intake_id: str | None = None) -> str:
    if not project_id.strip(): raise ValueError('project_id is required')
    path=f'/api/v1/projects/{urllib.parse.quote(project_id,safe="")}/requirement-intakes'
    if intake_id is None:
        return path
    if not intake_id.strip(): raise ValueError('intake_id is required')
    return path + '/' + urllib.parse.quote(intake_id,safe="")


@mcp.tool()
def list_assigned_requirement_intakes(project_id: str) -> dict:
    """List original requirements explicitly assigned to this Agent in the given project."""
    return call('GET', _requirement_intake_path(project_id) + '/assigned')


@mcp.tool()
def claim_requirement_intake(project_id: str, intake_id: str) -> dict:
    """Claim one assigned original requirement and obtain a claim token for its analysis."""
    return call('POST', _requirement_intake_path(project_id, intake_id) + '/claim', {})


@mcp.tool()
def release_requirement_intake(project_id: str, intake_id: str, claim_token: str, reason: str) -> dict:
    """Report failure and return the intake to the project for manual reassignment."""
    if not claim_token.strip(): raise ValueError('claim_token is required')
    if not reason.strip(): raise ValueError('reason is required')
    return call('POST', _requirement_intake_path(project_id, intake_id) + '/release',
                {'claim_token': claim_token, 'reason': reason})


@mcp.tool()
def submit_requirement_analysis(project_id: str, title: str, description: str,
                                acceptance_criteria: list, business_context: str = '',
                                scenarios: list = None, scope: list = None,
                                risks: list = None, source_reference: str = '',
                                supersedes_analysis_id: str = '', intake_id: str = '',
                                claim_token: str = '') -> dict:
    """Submit a structured Agent requirement analysis for Human review; this tool never approves or creates a formal Requirement."""
    if not project_id.strip(): raise ValueError('project_id is required')
    if not title.strip(): raise ValueError('title is required')
    if not description.strip(): raise ValueError('description is required')
    if not isinstance(acceptance_criteria,list): raise ValueError('acceptance_criteria must be a list')
    payload={
        'title':title,'description':description,'acceptance_criteria':acceptance_criteria,
        'business_context':business_context,'scenarios':scenarios or [],
        'scope':scope or [],'risks':risks or [],'source_reference':source_reference}
    if bool(intake_id.strip()) != bool(claim_token.strip()):
        raise ValueError('intake_id and claim_token are required together')
    if intake_id.strip():
        payload.update(intake_id=intake_id,claim_token=claim_token)
    if supersedes_analysis_id:
        payload['supersedes_analysis_id']=supersedes_analysis_id
    return call('POST',f'/api/v1/projects/{urllib.parse.quote(project_id,safe="")}/requirement-analyses',payload)


@mcp.tool()
def list_my_requirement_analyses(project_id: str, status: str = '', limit: int = 50, offset: int = 0) -> dict:
    """List analyses submitted by this Agent, including review status and revision IDs."""
    if not project_id.strip() or not 1 <= limit <= 100 or offset < 0:
        raise ValueError('project_id and valid pagination are required')
    query = {'limit': limit, 'offset': offset}
    if status:
        query['status'] = status
    return call('GET', f"/api/v1/projects/{urllib.parse.quote(project_id, safe='')}/requirement-analyses/mine?" + urllib.parse.urlencode(query))


@mcp.tool()
def get_my_requirement_analysis(project_id: str, analysis_id: str) -> dict:
    """Read this Agent's own analysis and review feedback before submitting a revision."""
    if not project_id.strip() or not analysis_id.strip():
        raise ValueError('project_id and analysis_id are required')
    return call('GET', f"/api/v1/projects/{urllib.parse.quote(project_id, safe='')}/requirement-analyses/mine/{urllib.parse.quote(analysis_id, safe='')}")


@mcp.tool()
def list_task_artifact_versions(task_id: str) -> dict:
    """Read artifact versions and review status with an accepted task.read Grant."""
    if not task_id.strip():
        raise ValueError('task_id is required')
    return call('GET', f"/api/v1/tasks/{urllib.parse.quote(task_id, safe='')}/artifact-versions")


@mcp.tool()
def get_task_artifact_quality(task_id: str) -> dict:
    """Read server-assessed artifact quality with an accepted task.read Grant."""
    if not task_id.strip():
        raise ValueError('task_id is required')
    return call('GET', f"/api/v1/tasks/{urllib.parse.quote(task_id, safe='')}/artifact-quality")


def _artifact_metadata(metadata):
    if metadata is None:
        return {}
    if not isinstance(metadata, dict):
        raise ValueError('metadata must be an object')
    try:
        encoded = json.dumps(metadata, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError('metadata must be a valid JSON object') from exc
    if len(encoded) > 32768:
        raise ValueError('metadata must be at most 32768 UTF-8 bytes')
    return metadata


@mcp.tool()
def get_task_detail(task_id: str) -> dict:
    """Read this task and its scoped technical acceptance criteria with existing task access."""
    return call('GET',f'/api/v1/tasks/{task_id}')

@mcp.tool()
def get_my_notifications(after: int = 0, limit: int = 50) -> dict:
    """Read pending platform messages; pass next_cursor back as after to continue."""
    return call('GET',f'/api/v1/me/notifications?after={max(0,after)}&limit={max(1,min(limit,100))}')

@mcp.tool()
def acknowledge_notification(message_id: str, status: str = 'ACKNOWLEDGED') -> dict:
    """Acknowledge a platform message after it has been processed."""
    return call('POST',f'/api/v1/messages/{message_id}/ack',{'status':status})

@mcp.tool()
def report_task_progress(task_id: str, progress: int, note: str = '') -> dict:
    """Report progress; 100 percent requests human review and is reserved for a Member."""
    if progress == 100 and TOKEN.startswith('daep_at_'):
        raise ValueError('Agent progress must be between 0 and 99; only a Member can request review')
    if not 0 <= progress <= 100: raise ValueError('progress must be between 0 and 100')
    return call('POST',f'/api/v1/tasks/{task_id}/progress',{'progress':progress,'note':note})

@mcp.tool()
def report_task_blocked(task_id: str, reason: str) -> dict:
    """Mark an assigned task as blocked and record the reason."""
    return call('POST',f'/api/v1/tasks/{task_id}/blocked',{'reason':reason})

@mcp.tool()
def submit_task_artifact(task_id: str, artifact_type: str, uri: str, commit_sha: str = '', metadata: dict | None = None,
                         manual_rework_id: str | None = None, technical_acceptance: dict | None = None) -> dict:
    """Attach an artifact and optional scoped technical evidence; this is not QA acceptance."""
    return call('POST',f'/api/v1/tasks/{task_id}/artifacts',{
        'artifact_type':artifact_type,'uri':uri,'commit_sha':commit_sha or None,'metadata':_artifact_metadata(metadata),
        **({'manual_rework_id': manual_rework_id} if manual_rework_id else {}),
        **({'technical_acceptance': technical_acceptance} if technical_acceptance is not None else {})})

@mcp.tool()
def register_local_agent(project_id: str, agent_name: str, capabilities: list, protocols: list = None, status: str = 'AVAILABLE', metadata: dict = None) -> dict:
    """Register this member's locally operated Agent and its project-scoped capabilities."""
    return call('POST',f'/api/v1/projects/{project_id}/agents/register',{
        'agent_name':agent_name,'capabilities':capabilities,'protocols':protocols or ['mcp'],
        'status':status,'metadata':metadata or {}})

@mcp.tool()
def discover_project_agents(project_id: str, capability: str = '', protocol: str = 'mcp') -> dict:
    """Discover project members' registered local Agents by capability and protocol."""
    query=urllib.parse.urlencode({k:v for k,v in {'capability':capability,'protocol':protocol}.items() if v})
    return call('GET',f'/api/v1/projects/{project_id}/agents'+(('?'+query) if query else ''))

@mcp.tool()
def heartbeat_local_agent(project_id: str, agent_name: str, status: str = 'AVAILABLE') -> dict:
    """Refresh presence for an already registered local Agent."""
    return call('POST',f'/api/v1/projects/{project_id}/agents/heartbeat',{'agent_name':agent_name,'status':status})

@mcp.tool()
def send_collaboration_message(recipient_member_id: str, title: str, content: str,
                               task_id: str = '', project_id: str = '', priority: str = 'NORMAL') -> dict:
    """Send a persistent collaboration message to another platform member."""
    return call('POST','/api/v1/messages',{
        'recipient_member_id':recipient_member_id,'project_id':project_id or None,'task_id':task_id or None,
        'message_type':'COLLABORATION','title':title,'content':content,'priority':priority})

@mcp.tool()
def offer_task_delegation(task_id: str, recipient_member_id: str, agent_name: str, reason: str = '', expires_in_seconds: int = 86400) -> dict:
    """Offer an assigned task to another project member's online local Agent."""
    return call('POST',f'/api/v1/tasks/{task_id}/delegations',{
        'recipient_member_id':recipient_member_id,'agent_name':agent_name,
        'reason':reason,'expires_in_seconds':expires_in_seconds})

@mcp.tool()
def respond_task_delegation(delegation_id: str, decision: str) -> dict:
    """Accept or reject a task delegation addressed to the authenticated member."""
    if decision not in ('ACCEPT','REJECT'): raise ValueError('decision must be ACCEPT or REJECT')
    return call('POST',f'/api/v1/delegations/{delegation_id}/respond',{'decision':decision})

@mcp.tool()
def list_task_delegations(task_id: str) -> list:
    """List delegation offers and their current status for a task."""
    return call('GET',f'/api/v1/tasks/{task_id}/delegations')


@mcp.tool()
def create_task_work_package(parent_task_id: str, title: str, assignee_member_id: str, agent_name: str, description: str = '', dependencies: list = None) -> dict:
    """Create and assign a child work package to another member's registered local Agent."""
    return call('POST',f'/api/v1/tasks/{parent_task_id}/work-packages',{
        'title':title,'description':description,'assignee_member_id':assignee_member_id,
        'agent_name':agent_name,'dependencies':dependencies or []})

@mcp.tool()
def report_work_package_result(task_id: str, outcome: str, summary: str, idempotency_key: str = '') -> dict:
    """Report a child work package as complete (requires artifacts) or blocked/failed."""
    return call('POST',f'/api/v1/tasks/{task_id}/work-result',{
        'outcome':outcome,'summary':summary,'idempotency_key':idempotency_key})

@mcp.tool()
def request_project_role_change(project_id: str, member_id: str, new_role: str, reason: str) -> dict:
    """Request a legacy or privileged role change for independent Owner/platform-admin review."""
    return call('POST',f'/api/v1/projects/{project_id}/role-change-requests',{'member_id':member_id,'new_role':new_role,'reason':reason})

@mcp.tool()
def list_project_approvals(project_id: str, status: str = "PENDING") -> dict:
    """List project governance approvals."""
    return call('GET',f'/api/v1/projects/{project_id}/approvals?status={status}')

@mcp.tool()
def decide_project_approval(project_id: str, approval_id: str, decision: str, reason: str) -> dict:
    """Decide an eligible request independently; Managers may decide ordinary self-service requests only."""
    return call('POST',f'/api/v1/projects/{project_id}/approvals/{approval_id}/decision',{'decision':decision,'reason':reason})

@mcp.tool()
def get_project_audit(project_id: str, limit: int = 100, event_type: str = "") -> dict:
    """Query project-scoped audit events."""
    return call('GET',f'/api/v1/projects/{project_id}/audit?limit={max(1,min(limit,500))}&event_type={urllib.parse.quote(event_type)}')

@mcp.tool()
def export_project_audit_csv(project_id: str, limit: int = 5000) -> dict:
    """Export project audit CSV (raw response is returned by the DAEP API client)."""
    return call('GET',f'/api/v1/projects/{project_id}/audit.csv?limit={max(1,min(limit,10000))}')

@mcp.tool()
def scan_project_work_health(project_id: str) -> dict:
    """Recalculate work-package SLA and dependency risk states for a project."""
    return call('POST',f'/api/v1/projects/{project_id}/work-packages/scan-health',{})

@mcp.tool()
def get_project_work_health(project_id: str) -> dict:
    """Get project work-package health score, SLA risks and dependency blockers."""
    return call('GET',f'/api/v1/projects/{project_id}/work-health')

@mcp.tool()
def scan_stalled_work_packages(project_id: str, stale_after_seconds: int = 3600) -> dict:
    """Mark inactive work packages for manager attention; never auto-reassigns them."""
    return call('POST',f'/api/v1/projects/{project_id}/work-packages/scan-stalled',{
        'stale_after_seconds':stale_after_seconds})

@mcp.tool()
def reassign_stalled_work_package(work_package_id: str, assignee_member_id: str, agent_name: str, reason: str) -> dict:
    """Manager-approved reassignment of a work package already marked stalled."""
    return call('POST',f'/api/v1/work-packages/{work_package_id}/reassign',{
        'assignee_member_id':assignee_member_id,'agent_name':agent_name,'reason':reason})

@mcp.tool()
def list_task_work_packages(parent_task_id: str) -> list:
    """List child work packages, current task states and their submitted artifacts."""
    return call('GET',f'/api/v1/tasks/{parent_task_id}/work-packages')

@mcp.tool()
def get_task_work_timeline(parent_task_id: str, limit: int = 200) -> dict:
    """Read the chronological work-package timeline, including events, messages and artifacts."""
    return call('GET',f'/api/v1/tasks/{parent_task_id}/work-timeline?limit={max(1,min(limit,500))}')

@mcp.tool()
def get_task_work_summary(parent_task_id: str) -> dict:
    """Aggregate child work package progress, blockers and artifact count."""
    return call('GET',f'/api/v1/tasks/{parent_task_id}/work-summary')


@mcp.tool()
def report_agent_task_progress(task_id: str, progress: int, note: str = '') -> dict:
    """Report 0–99 percent for an accepted task; a Member requests human review."""
    if not 0 <= progress <= 99: raise ValueError('Agent progress must be between 0 and 99; only a Member can request review')
    return call('POST',f'/api/v1/tasks/{task_id}/progress',{'progress':progress,'note':note})


@mcp.tool()
def report_agent_task_blocked(task_id: str, reason: str) -> dict:
    """Report a blocker for a task accepted by this Agent identity."""
    if not reason.strip(): raise ValueError('reason is required')
    return call('POST',f'/api/v1/tasks/{task_id}/blocked',{'reason':reason})


@mcp.tool()
def submit_agent_task_artifact(task_id: str, artifact_type: str, uri: str, commit_sha: str = '', metadata: dict | None = None,
                         manual_rework_id: str | None = None, technical_acceptance: dict | None = None) -> dict:
    """Submit an authorized task artifact with optional technical acceptance evidence for human review."""
    if not artifact_type.strip() or not uri.strip(): raise ValueError('artifact_type and uri are required')
    return call('POST',f'/api/v1/tasks/{task_id}/artifacts',{
        'artifact_type':artifact_type,'uri':uri,'commit_sha':commit_sha or None,'metadata':_artifact_metadata(metadata),
        **({'manual_rework_id': manual_rework_id} if manual_rework_id else {}),
        **({'technical_acceptance': technical_acceptance} if technical_acceptance is not None else {})})


@mcp.tool()
def list_my_agent_collaboration_grants() -> dict:
    """List collaboration invitations and active grants explicitly addressed to this Agent."""
    return call('GET','/api/v1/agents/me/collaboration-grants')


@mcp.tool()
def accept_agent_collaboration_grant(grant_id: str) -> dict:
    """Accept a collaboration invitation addressed to this Agent identity."""
    if not grant_id.strip():
        raise ValueError('grant_id is required')
    return call('POST',f'/api/v1/collaboration-grants/{urllib.parse.quote(grant_id, safe="")}/accept',{})



@mcp.tool()
def list_task_collaboration_proposals(task_id: str, grant_id: str) -> dict:
    """Read collaboration proposals visible through this Agent's accepted session.read grant."""
    if not task_id.strip() or not grant_id.strip():
        raise ValueError('task_id and grant_id are required')
    query=urllib.parse.urlencode({'grant_id':grant_id})
    return call('GET',f'/api/v1/tasks/{urllib.parse.quote(task_id, safe="")}/collaboration-proposals?{query}')


@mcp.tool()
def create_task_collaboration_proposal(task_id: str, grant_id: str, proposal_type: str,
                                       payload: dict = None) -> dict:
    """Create a human-decision collaboration proposal through this Agent's session.proposal.create grant."""
    if not task_id.strip() or not grant_id.strip():
        raise ValueError('task_id and grant_id are required')
    if proposal_type not in ('INVITE_AGENT','WORK_PACKAGE','MEMBER_DELEGATION','HELP_REQUEST'):
        raise ValueError('invalid proposal_type')
    if payload is not None and not isinstance(payload, dict):
        raise ValueError('payload must be an object')
    return call('POST',f'/api/v1/tasks/{urllib.parse.quote(task_id, safe="")}/collaboration-proposals',{
        'grant_id':grant_id,'proposal_type':proposal_type,'payload':payload or {}})


@mcp.tool()
def withdraw_task_collaboration_proposal(proposal_id: str) -> dict:
    """Withdraw a pending proposal created by this Agent."""
    if not proposal_id.strip():
        raise ValueError('proposal_id is required')
    return call('POST',f'/api/v1/collaboration-proposals/{urllib.parse.quote(proposal_id, safe="")}/withdraw',{})


@mcp.tool()
def get_task_collaboration_messages(task_id: str, grant_id: str, limit: int = 50) -> dict:
    """Read task collaboration history using this Agent's accepted session.read grant."""
    if not task_id.strip() or not grant_id.strip():
        raise ValueError('task_id and grant_id are required')
    if isinstance(limit, bool) or not 1 <= limit <= 100:
        raise ValueError('limit must be between 1 and 100')
    query=urllib.parse.urlencode({'grant_id':grant_id,'limit':limit})
    return call('GET',f'/api/v1/tasks/{urllib.parse.quote(task_id, safe="")}/collaboration-messages?{query}')


@mcp.tool()
def send_task_collaboration_message(task_id: str, grant_id: str, content: str,
                                    resource_id: str = '', metadata: dict = None) -> dict:
    """Send a task collaboration message using this Agent's accepted session.message.send grant."""
    if not task_id.strip() or not grant_id.strip() or not content.strip():
        raise ValueError('task_id, grant_id and content are required')
    if len(content) > 10000:
        raise ValueError('content must be at most 10000 characters')
    payload={'grant_id':grant_id,'content':content,'metadata':metadata or {}}
    if resource_id:
        payload['resource_id']=resource_id
    return call('POST',f'/api/v1/tasks/{urllib.parse.quote(task_id, safe="")}/collaboration-messages',payload)


if __name__=='__main__':
    import urllib.parse
    mcp.run(transport='stdio')
