from typing import Optional
from pydantic import BaseModel, Field

class ProjectIn(BaseModel):
    name:str=Field(min_length=1,max_length=160)
    description:str=Field(default='',max_length=5000)
    tenant_id:str=Field(default='tenant-default',min_length=1,max_length=120)

class ProjectMemberFunctionIn(BaseModel):
    work_function:str=Field(pattern='^(developer|tester|product|architect|other)$')

class RequirementIn(BaseModel):
    project_id:str
    title:str=Field(min_length=1,max_length=200)
    description:str=Field(default='',max_length=10000)
    acceptance_criteria:list[str]=Field(default_factory=list)

class TaskIn(BaseModel):
    requirement_id:str
    title:str=Field(min_length=1,max_length=200)
    description:str=Field(default='',max_length=10000)
    assignee_member_ids:list[str]=Field(default_factory=list)
    dependencies:list[str]=Field(default_factory=list)

class TaskDependenciesIn(BaseModel):
    dependencies:list[str]=Field(default_factory=list,max_length=100)

class ProgressIn(BaseModel):
    progress:int=Field(ge=0,le=100)
    note:str=Field(default='',max_length=2000)

class MessageIn(BaseModel):
    recipient_member_id:str
    project_id:Optional[str]=None
    task_id:Optional[str]=None
    message_type:str='COLLABORATION'
    title:str=Field(min_length=1,max_length=200)
    content:str=Field(min_length=1,max_length=20000)
    priority:str=Field(default='NORMAL',pattern='^(LOW|NORMAL|HIGH|URGENT)$')

class AckIn(BaseModel):
    status:str='ACKNOWLEDGED'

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

class ArtifactIn(BaseModel):
    artifact_type:str=Field(min_length=1,max_length=80)
    uri:str=Field(min_length=1,max_length=2048)
    commit_sha:Optional[str]=None
    metadata:dict=Field(default_factory=dict)

class WorkResultIn(BaseModel):
    outcome:str=Field(pattern='^(COMPLETE|FAILED)$')
    summary:str=Field(min_length=1,max_length=5000)
    idempotency_key:str=Field(default='',max_length=200)

class WorkPackageScanIn(BaseModel):
    stale_after_seconds:int=Field(default=3600,ge=300,le=604800)

class WorkPackageReassignIn(BaseModel):
    assignee_member_id:str=Field(min_length=1,max_length=120)
    agent_name:str=Field(min_length=1,max_length=120)
    reason:str=Field(min_length=1,max_length=2000)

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
    run_status:Optional[str]=Field(default=None,pattern='^(ACTIVE|COMPLETED|CANCELLED)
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
)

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
