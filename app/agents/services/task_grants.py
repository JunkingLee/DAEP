"""Agent task-grant authorization and lifecycle services."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException

from app.core.service_types import GrantServices

AGENT_TASK_GRANT_SCOPES = {
    'task.read',
    'task.progress.report',
    'task.blocked.report',
    'task.artifact.submit',
}

def build_task_grant_services(*, now, event, DATABASE_URL) -> GrantServices:
    """Build grant services with application dependencies injected."""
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
        # Match the partial unique index so historical grants cannot shadow the current one.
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
            WHERE g.task_id=? AND g.agent_id=? AND g.tenant_id=?
              AND g.status IN ('AUTHORIZED','ACCEPTED')"""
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
    def _grant_effective_status(row, stamp=None):
        stamp = stamp or now()
        if row['status'] in ('AUTHORIZED','ACCEPTED') and row['expires_at'] <= stamp:
            return 'EXPIRED'
        return row['status']

    def _grant_task_context(c, task_id, member):
        row=c.execute("""SELECT t.id task_id,t.status task_status,r.project_id,p.tenant_id project_tenant_id,
            p.status project_status
            FROM tasks t JOIN requirements r ON r.id=t.requirement_id
            JOIN projects p ON p.id=r.project_id WHERE t.id=?""",(task_id,)).fetchone()
        if not row:
            raise HTTPException(404,'Task not found')
        if row['project_tenant_id'] != member.get('tenant_id','tenant-default'):
            raise HTTPException(404,'Task not found')
        if row['project_status'] != 'ACTIVE':
            raise HTTPException(409,'Project is not active')
        if row['task_status'] in ('DONE','CANCELLED','CLOSED','ARCHIVED'):
            raise HTTPException(409,'Task is not eligible for Agent authorization')
        assignees=c.execute("""SELECT a.member_id,m.tenant_id,m.password_status
            FROM assignments a JOIN members m ON m.id=a.member_id WHERE a.task_id=?""",(task_id,)).fetchall()
        if len(assignees) != 1:
            raise HTTPException(409,'Agent authorization requires exactly one human task assignee')
        assignee=assignees[0]
        if assignee['tenant_id'] != row['project_tenant_id']:
            raise HTTPException(409,'Task assignee tenant relationship is invalid')
        if assignee['member_id'] != member['id']:
            raise HTTPException(403,'Only the current human task assignee can authorize an Agent')
        if assignee['password_status'] != 'ACTIVE':
            raise HTTPException(403,'Active Member account required')
        return row

    def _lock_agent_policy_task(c, task_id):
        sql="SELECT id FROM tasks WHERE id=?"
        if DATABASE_URL.startswith(('postgresql://','postgres://')):
            sql += " FOR UPDATE"
        if not c.execute(sql,(task_id,)).fetchone():
            raise HTTPException(404,'Task not found')

    def _lock_member_agent_grants(c, member_id):
        """Serialize Member disablement with Agent creation and grant authorization.

        Every path that can create an owned Agent or grant acquires this transaction
        advisory lock before taking any Task row lock. Member disablement follows the
        same order, then locks all affected Tasks in sorted order before revocation.
        PostgreSQL transaction semantics are enforced by row and advisory locks.
        """
        if DATABASE_URL.startswith(('postgresql://','postgres://')):
            c.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (member_id,))


    def _ensure_agent_task_policy(c, task, responsible_member_id, stamp=None, allow_takeover=False):
        stamp=stamp or now()
        c.execute("""INSERT INTO agent_task_execution_policies
            (id,tenant_id,project_id,task_id,responsible_member_id,allow_multiple_agents,
             max_agents,collaboration_mode,policy_version,created_at,updated_at)
            VALUES(?,?,?,?,?,?,NULL,'TEAM',1,?,?)
            ON CONFLICT(task_id) DO NOTHING""",
            ('atp_'+uuid.uuid4().hex[:20],task['project_tenant_id'],task['project_id'],
             task['task_id'],responsible_member_id,False,stamp,stamp))
        sql="""SELECT id,tenant_id,project_id,task_id,responsible_member_id,
            allow_multiple_agents,max_agents,collaboration_mode,policy_version,created_at,updated_at
            FROM agent_task_execution_policies WHERE task_id=? AND tenant_id=?"""
        if DATABASE_URL.startswith(('postgresql://','postgres://')):
            sql += " FOR UPDATE"
        policy=c.execute(sql,(task['task_id'],task['project_tenant_id'])).fetchone()
        if not policy:
            raise HTTPException(500,'Task execution policy could not be initialized')
        if policy['project_id']!=task['project_id']:
            raise HTTPException(409,'Task execution policy project relationship is invalid')
        if policy['responsible_member_id']!=responsible_member_id:
            if not allow_takeover:
                raise HTTPException(409,'Task assignee changed; the new assignee must take ownership of the Agent execution policy')
            c.execute("""UPDATE agent_task_execution_policies
                SET responsible_member_id=?,policy_version=policy_version+1,updated_at=?
                WHERE id=? AND responsible_member_id=?""",
                (responsible_member_id,stamp,policy['id'],policy['responsible_member_id']))
            policy=c.execute(sql,(task['task_id'],task['project_tenant_id'])).fetchone()
        return policy

    def _active_agent_grants(c, task_id, stamp):
        # Materialize expiry and its audit record atomically. The task-level lock
        # held by callers serializes this transition with grant creation/revocation.
        expired=c.execute("""SELECT id,agent_id,authorized_by_member_id,tenant_id FROM agent_task_grants
            WHERE task_id=? AND status IN ('AUTHORIZED','ACCEPTED') AND expires_at<=?""",
            (task_id,stamp)).fetchall()
        for grant in expired:
            changed=c.execute("""UPDATE agent_task_grants SET status='EXPIRED',updated_at=?
                WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED') AND expires_at<=?""",
                (stamp,grant['id'],stamp))
            if changed.rowcount:
                event(c,'agent.task_grant.expired',grant['authorized_by_member_id'],task_id,{
                    'grant_id':grant['id'],'agent_id':grant['agent_id'],'source':'active_grant_materialization'},
                    tenant_override=grant['tenant_id'])
        return c.execute("""SELECT id,agent_id,status,expires_at FROM agent_task_grants
            WHERE task_id=? AND status IN ('AUTHORIZED','ACCEPTED') AND expires_at>?""",
            (task_id,stamp)).fetchall()

    def _close_task_agent_grants(c, task_id, target_status, actor_member_id, stamp=None):
        if target_status not in ('DONE','CANCELLED','CLOSED','ARCHIVED'):
            return 0
        stamp=stamp or now()
        grant_status='COMPLETED' if target_status=='DONE' else 'REVOKED'
        grants=c.execute("""SELECT id,agent_id,status FROM agent_task_grants
            WHERE task_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(task_id,)).fetchall()
        for grant in grants:
            if grant_status=='COMPLETED':
                c.execute("""UPDATE agent_task_grants SET status='COMPLETED',completed_at=?,updated_at=?
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(stamp,stamp,grant['id']))
                event_type='agent.task_grant.completed'
                reason='Task completed'
            else:
                c.execute("""UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                    revoked_by_member_id=?,revoke_reason=?
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                    (stamp,stamp,actor_member_id,'Task became '+target_status,grant['id']))
                event_type='agent.task_grant.revoked'
                reason='Task became '+target_status
            event(c,event_type,actor_member_id,task_id,{'grant_id':grant['id'],
                'agent_id':grant['agent_id'],'reason':reason})
        return len(grants)

    def _revoke_task_agent_grants_for_assignee_change(c, task_id, actor_member_id, reason, stamp=None, assignee_member_id=None):
        stamp=stamp or now()
        if not assignee_member_id:
            return 0
        grants=c.execute("""SELECT id,agent_id FROM agent_task_grants
            WHERE task_id=? AND human_assignee_member_id=?
              AND status IN ('AUTHORIZED','ACCEPTED')""",(task_id,assignee_member_id)).fetchall()
        for grant in grants:
            c.execute("""UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                revoked_by_member_id=?,revoke_reason=?
                WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                (stamp,stamp,actor_member_id,reason,grant['id']))
            event(c,'agent.task_grant.revoked',actor_member_id,task_id,{
                'grant_id':grant['id'],'agent_id':grant['agent_id'],'reason':reason})
        return len(grants)

    def _agent_policy_payload(policy):
        return {**dict(policy),'allow_multiple_agents':bool(policy['allow_multiple_agents'])}
    return {
        "AGENT_TASK_GRANT_SCOPES": AGENT_TASK_GRANT_SCOPES,
        "require_agent_task_grant": require_agent_task_grant,
        "_grant_effective_status": _grant_effective_status,
        "_grant_task_context": _grant_task_context,
        "_lock_agent_policy_task": _lock_agent_policy_task,
        "_lock_member_agent_grants": _lock_member_agent_grants,
        "_ensure_agent_task_policy": _ensure_agent_task_policy,
        "_active_agent_grants": _active_agent_grants,
        "_close_task_agent_grants": _close_task_agent_grants,
        "_revoke_task_agent_grants_for_assignee_change": _revoke_task_agent_grants_for_assignee_change,
        "_agent_policy_payload": _agent_policy_payload,
    }
