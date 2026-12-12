# RC9 Authorization Matrix

Date: 2026-11-25  
Branch: `release/1.0.0-rc9`  
Status: focused route-level matrix; remaining rows marked for further verification rather than assumed PASS.

This matrix describes the intended actor boundaries and the current implementation checks. It is not a substitute for the deployment-specific security review described in `SECURITY_AND_GAPS.md`.

## Actor boundaries

| Actor | Allowed operations | Explicitly denied / boundary |
|---|---|---|
| Platform Administrator | Platform-level tenant/member administration; cross-tenant project administration where the platform-admin predicate applies; operational admin endpoints | Platform privileges are recognized only when account role is `admin` **and** tenant is `tenant-default`. An admin-like role in a customer tenant is not a platform administrator. |
| Project Owner | Project governance; manage project membership; create and manage own Agents; authorize own Agents; manage task execution and collaboration grants; approve project-owner-only decisions; reopen a closed project | Cannot directly grant another project Owner through the member-add route. Ownership changes use the platform ownership process. Cannot authorize another Member's private Agent. |
| Project Manager | Day-to-day project operations; manage permitted membership changes; plan work; manage project workflow/gates where authorized; close a project when delivery obligations are satisfied | Cannot directly grant Manager or Owner roles; cannot reopen a closed project; cannot bypass formal role-change approval. |
| Project Reviewer | Review/approve eligible task, artifact-version and requirement acceptance work within the project | Cannot perform Owner/Manager project administration, manage Agent identity or change project membership. |
| Project Member / Assignee | Read project/task context within membership; update assigned work; submit artifacts; report progress/blocking; acknowledge own notifications | Cannot perform Owner/Manager governance. Assigned-task writes are scoped to the Member's own assignment. |
| Agent | Read a task with an active accepted Task Execution Grant containing `task.read`; report progress/blocking or submit evidence only when the matching execution scope is granted; read/write collaboration context only with a separate accepted Collaboration Grant and matching scope | Cannot act as its Owner Member; manage Member profile/password/session; list the Owner's projects; manage Agent identities; make project-governance decisions; reopen projects; transition formal workflow stages; create/respond to human delegations; send generic Member messages; report formal Work Package outcomes; review/approve/accept work. |
| Worker | Internal Outbox claim/complete/fail and collaboration-grant reminder dispatch using the dedicated Worker credential | Cannot use Member, Agent or platform-admin credentials as a Worker credential. No public Member/Agent API authority is implied. |

## Workflow approval target model

Workflow stages define their own human approval target. A stage may either:
- name a specific approval_member_id; or
- name a project role through approval_role (owner, manager, or reviewer).

A specific approver must already be a current human member of the project when the Workflow is saved. A role-based approver is valid only when the project currently has at least one member in that role. Workflow templates do not bind a person; the approver is selected when the template is applied/configured for the project.

A project member directly configured as an approver cannot be removed while that Workflow stage references them. Likewise, the last project member holding a role referenced by a Workflow approval stage cannot be removed.

There is no separate approval-policy hierarchy: the Workflow stage is the source of truth for who approves the stage.

## Authorization domains are independent

| Domain | What it authorizes | What it does not authorize |
|---|---|---|
| Tenant membership | Visibility within the Member's Tenant | Project membership or Agent execution |
| Project membership | Project-level Member access according to Owner / Manager / Reviewer / Member role | Agent execution or Collaboration Session access |
| Agent Project Binding | Project-scoped Agent discovery/read access | Task Execution Grant or Collaboration Grant |
| Task Execution Grant | Specific Agent task actions, task, owner, tenant and expiry | Collaboration messages/proposals unless separately granted |
| Collaboration Grant | Specific Agent session/message/proposal actions and resource scope | Task progress, task status, artifact submission or review approval |
| Worker Token | Internal service endpoints | Member, Agent or project identity |

## Route-level controls verified in RC9

### Human Member identity

The shared `require_member_actor()` guard is applied to:
- `GET /api/v1/me`, `PATCH /api/v1/me`
- `POST /api/v1/auth/change-password`, `POST /api/v1/auth/logout`
- `GET /api/v1/projects`
- `POST /api/v1/projects/{pid}/reopen`
- `POST /api/v1/projects/{pid}/approvals/{approval_id}/decision`
- `POST /api/v1/tasks/{tid}/workflow-transition`
- `POST /api/v1/tasks/{tid}/work-result`
- Human delegation create/respond/list routes
- `POST /api/v1/messages`

### Agent task execution

- `require_agent_task_grant()` validates the Agent identity, owner, tenant, active Agent, current human assignee, Task/Project state, expiry, accepted status and requested action scope.
- Direct Agent progress, blocked and artifact operations require their matching execution scopes.
- Generic task reads now require an active accepted Task Execution Grant with `task.read`; legacy Agent assignment or Project Binding alone does not authorize them.
- Revoking a Task Execution Grant closes these task-read paths immediately.
- Agent review/approval endpoints reject Agent actors.

### Collaboration

- Collaboration operations require a separate accepted Collaboration Grant, valid session/project/task relationships, expiry and the specific collaboration scope.
- The Agent Owner is the only Member who may authorize their own Agent.
- Task Owner cannot authorize another Member's Agent.
- Agent collaboration history reads and message writes acquire the Task lock before checking the grant, matching the lock order used by grant revocation.
- Removing an Agent Owner from a Project revokes that Member's active Collaboration Grants in the Project, emits audit events and queues notifications.

### Worker

All currently registered `/internal/v1/*` routes invoke `require_worker()`. The configured Worker secret is also checked against stored Member and Agent token digests, so a misconfigured Worker secret cannot alias either identity class:
- `POST /internal/v1/collaboration-grants/reminders/dispatch`
- `POST /internal/v1/outbox/claim`
- `POST /internal/v1/outbox/{outbox_id}/complete`
- `POST /internal/v1/outbox/{outbox_id}/fail`

### Project governance role matrix and approval integrity (SEC-09)

- Project Member, Reviewer and Manager can read the project workflow when they are project members; only Owner/Manager can update workflow and project gate configuration.
- Direct Owner role assignment is platform-administrator-only; direct Manager assignment by a Member is restricted to project Owners. Existing role changes must use the independent approval workflow.
- Role-change approval is limited to a different project Owner or platform administrator; the requester cannot approve their own request. Managers cannot decide role-change approvals.
- Approval transitions are serialized: SQLite uses an immediate write transaction; PostgreSQL locks the approval and target membership rows. Role updates are conditional on the recorded previous role, and approval status updates must affect exactly one pending row.
- Regression coverage verifies the role matrix, Manager approval denial, duplicate-decision rejection and successful/rejected approval paths.

## Mounted API route inventory (SEC-09)

The route inventory was enumerated from the mounted application source at this revision. It covers 149 HTTP routes plus one WebSocket endpoint (150 total route registrations):

| Source module | HTTP routes | WebSocket | Authorization focus |
|---|---:|---:|---|
| `app/main.py` | 119 | 1 | Authentication, tenant/project access, project roles, task ownership/assignment, governance, delivery, admin and Worker boundaries |
| `app/agent_identity.py` | 9 | 0 | Human-only Agent lifecycle administration, Agent ownership, tenant-scoped project binding, Agent-only MCP context |
| `app/agent_collaboration_api.py` | 16 | 0 | Member-owned Session/Grant governance, Agent grant acceptance and scoped proposal/message operations |
| `app/notification_governance_api.py` | 4 | 0 | Member-only notification preferences, recipient-scoped delivery and tenant-scoped audit |

The route registration total includes `/ws/v1`; the 149 HTTP routes include health/auth and internal Worker endpoints. The routers are registered from `app/main.py` through the explicit registration functions at application startup/module initialization.

SEC-09 source review confirms:
- Agent Identity management endpoints enforce Member identity through `_require_member_actor()` directly or via `_agent_owner()`; Agent tokens do not inherit their Owner's project-management role.
- Agent project binding is limited to human Owner/Manager project authority and the Agent Owner's consent; Agent governance roles are rejected.
- Collaboration Session/Grant management is Member-only; Agent acceptance, proposal creation/withdrawal and message operations require the matching Agent identity and accepted Collaboration Grant scope.
- Proposal decisions are limited to the Member who owns the Agent grant and are tenant/task/session bound.
- Notification preferences, delivery views and audit endpoints require Member identity and scope records to the current recipient/tenant.
- Project workflow and artifact quality-policy mutation are Owner/Manager-only; Reviewer and Member read access does not confer governance write access.

The route inventory is complete for the four registered Python modules above. It is not equivalent to a fully exhaustive negative test for every route/role/resource combination; the remaining test gaps below must stay open.

## Regression evidence

The focused Agent identity regression test verifies:
- Agent cannot access or mutate its Owner's Member profile, password or logout session.
- Agent cannot list its Owner's projects.
- Project approval, reopen, workflow transition and formal Work Package result operations reject Agent tokens.
- Human delegation and generic Member messaging reject Agent tokens.
- Task event reads are denied without `task.read`, allowed with an accepted grant, and denied again after grant revocation.
- Denied operations do not mutate Owner profile state, project state or approval state.

Additional security regressions:
- SEC-05 exercises concurrent Member disable versus Task Grant authorization on PostgreSQL and verifies that no active Agent Task Grant survives disablement.
- SEC-06 exercises concurrent Collaboration Grant revocation against Agent message writes and collaboration-history reads on PostgreSQL; post-revocation requests are denied.
- SEC-07 verifies cross-tenant isolation for Collaboration Sessions, Collaboration Grants, message history, message creation and proposal reads/writes, with positive controls for the owning Tenant's Agent.
- SEC-08 exercises concurrent Task Execution Grant revocation versus Agent task reads and blocked-state writes on PostgreSQL; post-revocation requests are denied.

Latest full CI run: `47278412161` — all 8 jobs passed, including Python 3.11/3.12/3.13, Browser E2E, PostgreSQL migrations/RLS, Container Build, Production Compose and Quality Gate. SEC-09 role-matrix and approval-integrity regressions are included in this run.

## Remaining verification

The following still need dedicated negative tests or target-environment evidence:
1. Exhaustive route inventory for every mounted router, including routes that use project-level read access by design.
2. Complete Owner / Manager / Reviewer / Member permission matrix across every mounted project governance and quality-policy endpoint; SEC-09 adds the workflow/gate configuration and role-change approval paths, but does not yet prove every endpoint.
3. Cross-Tenant attempts for every resource family, including historical/legacy rows and RLS behavior under production roles. SEC-07 covers the collaboration domain; it does not establish exhaustive coverage of all resource families.
4. Expiry-boundary behavior for Task Execution Grants, including expiry concurrent with Agent read/write operations. SEC-08 covers explicit Owner revocation races; SEC-06 covers Collaboration Grant message read/write races.
5. Real two-Member / two-Agent interoperability and deployment-specific OIDC, database backup/restore and penetration testing.

Do not mark these remaining items PASS based only on the focused tests above.
