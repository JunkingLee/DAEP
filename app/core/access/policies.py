"""Tenant-aware project and task access policies.

The application composition root supplies the Agent task-grant checker;
this module deliberately does not import app.main.
"""
from fastapi import HTTPException

from app.core.service_types import AccessPolicies


def task_project(c, tid):
    """Resolve a task's project through its owning requirement."""
    row = c.execute(
        'SELECT r.project_id FROM tasks t JOIN requirements r ON r.id=t.requirement_id WHERE t.id=?',
        (tid,),
    ).fetchone()
    return row['project_id'] if row else None


def build_access_policy_services(*, require_agent_task_grant) -> AccessPolicies:
    """Build access policies around the task-grant service boundary."""

    def is_admin(a):
        return a.get('role') == 'admin' and a.get('tenant_id') == 'tenant-default'

    def require_member_actor(a):
        if a.get('actor_type') != 'MEMBER':
            raise HTTPException(403, 'Human Member authentication required')

    def require_project_access(c, project_id, a, write=False):
        project = c.execute(
            'SELECT tenant_id,status FROM projects WHERE id=?', (project_id,)
        ).fetchone()
        if not project:
            raise HTTPException(404, 'Project not found')
        if project['tenant_id'] != a.get('tenant_id', 'tenant-default') and not is_admin(a):
            raise HTTPException(403, 'Tenant isolation violation')
        if write and project['status'] == 'CLOSED':
            raise HTTPException(409, 'Project is closed')
        if is_admin(a):
            return
        if a.get('actor_type') == 'AGENT':
            binding = c.execute(
                "SELECT 1 FROM agent_project_bindings WHERE project_id=? AND agent_id=? AND status='ACTIVE'",
                (project_id, a['agent_id']),
            ).fetchone()
            if not binding:
                raise HTTPException(403, 'Agent project binding required')
            if write:
                raise HTTPException(403, 'Agent cannot perform project-level governance or administration')
            return
        row = c.execute(
            'SELECT role FROM project_members WHERE project_id=? AND member_id=?',
            (project_id, a['id']),
        ).fetchone()
        if not row:
            raise HTTPException(403, 'Project membership required')
        if write and row['role'] not in ('owner', 'manager'):
            raise HTTPException(403, 'Project manager role required')

    def require_project_planning_access(c, project_id, a):
        """Allow project product owners to create requirements and tasks, not govern projects."""
        require_project_access(c, project_id, a, write=False)
        project = c.execute('SELECT status FROM projects WHERE id=?', (project_id,)).fetchone()
        if project and project['status'] == 'CLOSED':
            raise HTTPException(409, 'Project is closed')
        if is_admin(a):
            return
        if a.get('actor_type') == 'AGENT':
            raise HTTPException(403, 'Agent cannot create project requirements or tasks')
        row = c.execute(
            'SELECT role,work_function FROM project_members WHERE project_id=? AND member_id=?',
            (project_id, a['id']),
        ).fetchone()
        if not row or (row['role'] not in ('owner', 'manager') and row['work_function'] != 'product'):
            raise HTTPException(403, 'Project manager or product work function required')

    def require_task_access(c, tid, a, assigned_only=False):
        project_id = task_project(c, tid)
        if not project_id:
            raise HTTPException(404, 'Task not found')
        project = c.execute('SELECT status FROM projects WHERE id=?', (project_id,)).fetchone()
        closed = bool(project and project['status'] == 'CLOSED')
        if is_admin(a):
            if assigned_only and closed:
                raise HTTPException(409, 'Project is closed')
            return
        if a.get('actor_type') == 'AGENT':
            if assigned_only:
                raise HTTPException(403, 'Human Member task assignment required')
            require_agent_task_grant(c, a, tid, 'task.read')
            return
        if assigned_only:
            if closed:
                raise HTTPException(409, 'Project is closed')
            assigned = c.execute(
                'SELECT 1 FROM assignments WHERE task_id=? AND member_id=?', (tid, a['id'])
            ).fetchone()
            if not assigned:
                raise HTTPException(403, 'Task assignment required')
        else:
            require_project_access(c, project_id, a)

    return {
        'is_admin': is_admin,
        'require_member_actor': require_member_actor,
        'require_project_planning_access': require_project_planning_access,
        'require_project_access': require_project_access,
        'task_project': task_project,
        'require_task_access': require_task_access,
    }
