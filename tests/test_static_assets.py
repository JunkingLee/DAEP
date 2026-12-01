from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_dashboard_serves_agent_script_from_static_mount():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert '<script src="/static/agents.js"></script>' in dashboard.text

    script = client.get("/static/agents.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"].lower()
    assert "function init()" in script.text


def test_dashboard_does_not_render_hardcoded_demo_metrics():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    # Business metrics must come from live project data, never demo defaults.
    for demo_value in (
        "Apollo 项目",
        "健康度 92",
        "2026-06-30",
        "+12%",
        "+8%",
        "+5%",
        "[38,48,55,62,68,76,84]",
        "p.completion_percent||76",
        "['项目健康','92'",
        "['治理事项','3'",
        "['异常协调','6'",
        "['待跟进','4'",
        "['交付进度','76%'",
    ):
        assert demo_value not in content

    assert "暂无历史趋势数据" in content
    assert "projectHealthScore??'—'" in content
    assert "raw!==null&&raw!==undefined&&Number.isFinite(Number(raw))" in content


def test_delegation_status_does_not_assume_pending_when_missing():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text
    assert "esc(x.status||'状态未知')" in content
    assert "esc(x.status||'PENDING')" not in content


def test_work_item_status_does_not_default_to_healthy_or_pending():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    # Missing risk/status fields must not be presented as healthy or pending.
    assert "esc(w.risk_state||'状态未知')" in content
    assert "esc(w.risk_state||'ON_TRACK')" not in content
    assert "esc(x.status||x.risk_state||'状态未知')" in content
    assert "esc(x.status||x.risk_state||'待处理')" not in content


def test_static_mount_does_not_intercept_api_routes():
    response = client.get("/readyz")
    assert response.status_code == 200


def test_task_detail_exposes_collaboration_workspace_contract():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "Task 协作空间" in dashboard.text
    assert "decideTaskProposal" in dashboard.text
    assert "sendTaskCollaborationMessage" in dashboard.text
    assert "/collaboration-proposals/" in dashboard.text
    assert "/collaboration-messages" in dashboard.text


def test_member_inbox_exposes_unread_read_and_all_views_for_collaboration_notices():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert 'data-testid="inbox-pending"' in dashboard.text
    assert 'data-testid="inbox-acknowledged"' in dashboard.text
    assert 'data-testid="inbox-all"' in dashboard.text
    assert "inboxStatus='PENDING'" in dashboard.text
    assert "/api/v1/me/notifications?status=" in dashboard.text
    assert "标记已读" in dashboard.text
    assert "授权到期提醒" in dashboard.text


def test_readme_svg_assets_are_well_formed_xml():
    import xml.etree.ElementTree as ET

    root = Path(__file__).resolve().parents[1]
    svg_files = sorted((root / "docs" / "images").glob("*.svg"))
    assert svg_files, "README SVG assets directory must not be empty"
    for svg_file in svg_files:
        parsed = ET.parse(svg_file)
        assert parsed.getroot().tag == "{http://www.w3.org/2000/svg}svg", svg_file.name


def test_readme_svg_references_resolve_to_existing_assets():
    import re

    root = Path(__file__).resolve().parents[1]
    readmes = (root / "README.md", root / "README.en.md", root / "README.zh-CN.md")
    for readme in readmes:
        content = readme.read_text(encoding="utf-8")
        references = re.findall(r"!\[[^\]]*\]\(([^)]+\.svg)\)", content)
        assert references, f"{readme.name} should include product SVG diagrams"
        for reference in references:
            assert (root / reference).is_file(), f"{readme.name} references missing asset: {reference}"


def test_chinese_readme_uses_localized_diagrams():
    import re

    root = Path(__file__).resolve().parents[1]
    content = (root / "README.zh-CN.md").read_text(encoding="utf-8")
    references = re.findall(r"!\[[^\]]*\]\(([^)]+\.svg)\)", content)
    assert references, "README.zh-CN.md should include product SVG diagrams"
    assert all("-zh-CN.svg" in reference for reference in references), references

def test_project_switch_discards_stale_project_responses():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    # Every project-scoped loader snapshots its project ID and ignores late responses
    # after the user has switched to another project.
    for loader in (
        "loadProjectMembers",
        "loadRequirements",
        "loadTasks",
        "loadOverview",
        "loadGovernance",
        "loadCollaboration",
        "loadPackages",
        "loadExceptions",
        "loadDelegationBoard",
    ):
        marker = f"async function {loader}()"
        start = content.index(marker)
        end = content.find("\nasync function ", start + len(marker))
        if end < 0:
            end = len(content)
        body = content[start:end]
        assert "const projectId=selectedProject,selectionSeq=projectSelectionSeq" in body, loader
        assert "if(selectionSeq!==projectSelectionSeq||projectId!==selectedProject)return" in body, loader

    select_start = content.index("async function selectProject(")
    select_end = content.find("\nasync function ", select_start + 1)
    select_body = content[select_start:select_end]
    assert "selectionSeq!==projectSelectionSeq||selectedProject!==id" in select_body


def test_project_switch_clears_old_data_and_uses_selection_generation_guard():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    assert "projectSelectionSeq=0" in content
    assert "function resetProjectView()" in content
    assert "closeModal();renderRoleShell()" in content
    assert "projectMembers=[];selectedProjectRole='';selectedWorkFunction='';requirements=[];projectTasks=[]" in content
    assert "const selectionSeq=++projectSelectionSeq" in content
    assert "selectionSeq!==projectSelectionSeq||selectedProject!==id" in content
    assert "项目数据加载失败，请检查网络后重试" in content
    assert "projectSelectionSeq++;resetProjectView();$('projectSelect').disabled=false" in content

    # All project-scoped async loaders must reject stale responses even when
    # the user switches A -> B -> A and the project ID matches again.
    for loader in (
        "loadProjectMembers",
        "loadRequirements",
        "loadTasks",
        "loadOverview",
        "loadGovernance",
        "loadCollaboration",
        "loadPackages",
        "loadExceptions",
        "loadDelegationBoard",
    ):
        marker = f"async function {loader}()"
        start = content.index(marker)
        end = content.find("\nasync function ", start + len(marker))
        if end < 0:
            end = len(content)
        body = content[start:end]
        assert "const projectId=selectedProject,selectionSeq=projectSelectionSeq" in body, loader
        assert "if(selectionSeq!==projectSelectionSeq||projectId!==selectedProject)return" in body, loader


def test_task_collaboration_drafts_are_scoped_to_task_and_project():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    assert "taskCollabDrafts={}" in content
    assert "taskCollabDraftTaskId=''" in content
    assert "taskCollabDrafts[taskCollabDraftTaskId]=previousDraftInput.value" in content
    assert "const collaborationDraft=taskCollabDrafts[id]||''" in content
    assert "taskCollabDraftTaskId=id" in content
    assert "taskCollabDrafts[taskId]='';if(input)input.value='';taskCollabDraftTaskId='';await openTask(taskId)" in content
    assert "selectionSeq!==projectSelectionSeq||projectId!==selectedProject||requestSeq!==taskOpenRequestSeq" in content
    assert "requestSeq===taskOpenRequestSeq&&selectionSeq===projectSelectionSeq&&projectId===selectedProject" in content
    assert "activeTaskDetail?.id!==taskId||taskCollabDraftTaskId!==taskId" in content


def test_mutation_refreshes_are_bound_to_originating_project_and_task():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        end = content.find("\nasync function ", start + len(marker))
        return content[start:] if end < 0 else content[start:end]

    project_mutations = (
        "closeSelectedProject",
        "reopenSelectedProject",
        "submitManagerDecision",
        "saveProjectGate",
    )
    for name in project_mutations:
        body = function_body(name)
        assert "const selectionSeq=projectSelectionSeq,projectId=selectedProject" in body, name
        assert "projectId!==selectedProject" in body, name

    task_mutations = (
        "transitionTaskWorkflow",
        "reviewTaskFromDetail",
        "reviewWorkPackage",
        "updateTaskCollaborationSession",
        "decideTaskProposal",
    )
    for name in task_mutations:
        body = function_body(name)
        assert "selectionSeq=projectSelectionSeq,taskSeq=taskOpenRequestSeq" in body, name
        assert "taskSeq!==taskOpenRequestSeq" in body, name
        assert "projectId!==selectedProject" in body, name

    # Refreshes and notifications must only run while the originating context
    # is still active; task review actions must also retain the same detail.
    assert "if(selectionSeq!==projectSelectionSeq||taskSeq!==taskOpenRequestSeq||projectId!==selectedProject)return;await loadOverview()" in function_body("transitionTaskWorkflow")
    assert "activeTaskDetail?.id!==taskId" in function_body("reviewTaskFromDetail")
    assert "activeTaskDetail?.id!==taskId" in function_body("reviewWorkPackage")


def test_agent_and_workbench_mutations_ignore_stale_project_or_task_context():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        end = content.find("\nasync function ", start + len(marker))
        return content[start:] if end < 0 else content[start:end]

    task_actions = (
        "revokeTaskCollaborationGrant",
        "testerSetProgress",
        "testerBlockTask",
        "testerAddArtifact",
    )
    for name in task_actions:
        body = function_body(name)
        assert "selectionSeq=projectSelectionSeq,taskSeq=taskOpenRequestSeq,projectId=selectedProject" in body, name
        assert "taskSeq!==taskOpenRequestSeq" in body, name
        assert "projectId!==selectedProject" in body, name

    project_actions = (
        "reassignCoordinationPackage",
        "scanProjectHealth",
        "scanStalledWorkPackages",
    )
    for name in project_actions:
        body = function_body(name)
        assert "selectionSeq=projectSelectionSeq,projectId=selectedProject" in body, name
        assert "projectId!==selectedProject" in body, name

    assert "await openTask(taskId)" in function_body("revokeTaskCollaborationGrant")
    assert "await openTask(id)" in function_body("testerAddArtifact")

    for name in ("assignTaskToAgent", "recoverAgentAssignment"):
        body = function_body(name)
        assert "selectionSeq=projectSelectionSeq,taskSeq=taskOpenRequestSeq,projectId=selectedProject" in body, name
        assert "taskSeq!==taskOpenRequestSeq" in body, name
        assert "activeTaskDetail?.id!==taskId" in body, name



def test_auth_session_changes_invalidate_stale_requests_and_cross_tab_state():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    # Every API request is bound to the token/session that initiated it.
    assert "let authSessionSeq=0" in content
    assert "const requestSeq=authSessionSeq,requestToken=token" in content
    assert "requestSeq!==authSessionSeq||requestToken!==token" in content
    assert "stale.name='StaleSessionError'" in content
    assert "if(e?.name==='StaleSessionError'||e?.name==='AuthExpiredError')return" in content

    # Login, restore, logout and credential rotation must advance the session
    # generation so responses from the previous identity cannot be applied.
    assert "const attemptSeq=++authSessionSeq" in content
    assert "ownedSessionSeq=++authSessionSeq" in content
    assert "const restoreSeq=++authSessionSeq" in content
    assert "authSessionSeq++;token='';localStorage.removeItem(AUTH_STORAGE_KEY)" in content
    assert "token=d.access_token;authSessionSeq++;localStorage.setItem(AUTH_STORAGE_KEY,token)" in content

    # Other tabs may replace or remove the token; the current tab must discard
    # all identity/project state and either restore the new session or return
    # to the login screen.
    assert "window.addEventListener('storage',event=>" in content
    assert "event.key!==AUTH_STORAGE_KEY||event.newValue===token" in content
    assert "if(token){$('auth').classList.add('hidden');$('boot').classList.remove('hidden');restoreSession()}" in content
    assert "taskCollabDrafts={};taskCollabDraftTaskId='';closeModal()" in content

    # Session bootstrap must stop between asynchronous stages if identity
    # changes while project/inbox/admin data is loading.
    activate_start = content.index("async function activateSession()")
    activate_end = content.find("\nasync function ", activate_start + 1)
    activate = content[activate_start:activate_end]
    assert activate.count("if(sessionSeq!==authSessionSeq)return") >= 4
    assert "$('app').classList.add('hidden')" in activate
    assert "$('app').classList.remove('hidden')" in activate
    assert "await loadProjects();if(sessionSeq!==authSessionSeq)return;await loadInbox()" in activate


def test_expired_auth_is_cleared_but_forbidden_responses_keep_session():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    api_start = content.index("async function api(")
    api_end = content.find("\nfunction ", api_start + 1)
    api_source = content[api_start:api_end]
    assert "if(r.status===401&&requestToken&&!path.startsWith('/api/v1/auth/login'))" in api_source
    assert "invalidateAuthSession('登录凭证已失效，请重新登录',requestSeq,requestToken)" in api_source
    assert "error.status=r.status" in api_source

    # Expiry handling is bound to the exact session that received the 401.
    invalidation_start = content.index("function invalidateAuthSession(")
    invalidation_end = content.find("\nasync function api(", invalidation_start + 1)
    invalidation = content[invalidation_start:invalidation_end]
    assert "expectedSeq!==authSessionSeq||expectedToken!==token||!expectedToken" in invalidation
    assert "authSessionSeq++;token='';localStorage.removeItem(AUTH_STORAGE_KEY)" in invalidation
    assert "projects=[];users=[];memberCandidates=[]" in invalidation
    assert "requirements=[];projectTasks=[];projectMembers=[]" in invalidation
    assert "taskCollabDrafts={};taskCollabDraftTaskId='';inboxStatus='PENDING'" in invalidation
    assert "$('app').classList.add('hidden')" in invalidation
    assert "$('auth').classList.remove('hidden')" in invalidation

    # A 403 is a permission error, not an authentication failure.
    assert "if(!r.ok){const error=new Error(d.detail||d.message||r.statusText);error.status=r.status;throw error}" in api_source
    assert "e?.status===403?'当前账号没有执行此操作的权限'" in content
    assert "e?.name==='StaleSessionError'||e?.name==='AuthExpiredError'" in content



def test_modal_mutations_lock_duplicate_submissions_and_restore_controls():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    # Modal write actions share a lock, disable their own submit button, surface
    # failures, and always restore controls even when the request raises.
    assert "const activeUiActions=new Set()" in content
    helper_start = content.index("async function runUiAction(")
    helper_end = content.find("\nfunction ", helper_start + 1)
    helper = content[helper_start:helper_end]
    assert "if(activeUiActions.has(key))return" in helper
    assert "activeUiActions.add(key)" in helper
    assert "button.disabled=true" in helper
    assert "button.setAttribute('aria-busy','true')" in helper
    assert "catch(e){showError(e)}finally" in helper
    assert "activeUiActions.delete(key)" in helper
    assert "button.disabled=wasDisabled" in helper
    assert "button.removeAttribute('aria-busy')" in helper

    # Critical account/project writes must go through the shared lock.
    for name in ("createProject", "createTask", "saveWorkflowDesigner", "saveProfile", "savePassword"):
        assert f"runUiAction('{name}',async()=>" in content, name

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        end = content.find("\nasync function ", start + len(marker))
        return content[start:] if end < 0 else content[start:end]

    task = function_body("createTask")
    assert "const selectionSeq=projectSelectionSeq,projectId=selectedProject" in task
    assert "selectionSeq!==projectSelectionSeq||projectId!==selectedProject" in task
    assert "closeModal();await loadTasks()" in task

    workflow = function_body("saveWorkflowDesigner")
    assert "const selectionSeq=projectSelectionSeq,projectId=selectedProject" in workflow
    assert "projectId!==selectedProject" in workflow

    profile = function_body("saveProfile")
    assert "const sessionSeq=authSessionSeq" in profile
    assert "if(sessionSeq!==authSessionSeq)return" in profile

    password = function_body("savePassword")
    assert "const sessionSeq=authSessionSeq" in password
    assert "if(sessionSeq!==authSessionSeq)return" in password


def test_task_detail_error_handler_uses_its_own_request_generation():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    start = content.index("async function openTask(")
    end = content.find("\nasync function ", start + 1)
    body = content[start:] if end < 0 else content[start:end]
    assert "requestSeq===taskOpenRequestSeq&&selectionSeq===projectSelectionSeq&&projectId===selectedProject" in body
    assert "taskSeq===taskOpenRequestSeq" not in body

def test_admin_and_review_mutations_lock_duplicate_submissions_and_bind_context():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    helper_start = content.index("async function runUiAction(")
    helper_end = content.find("\nfunction ", helper_start + 1)
    helper = content[helper_start:helper_end]
    assert "document.querySelectorAll('button[onclick]')" in helper
    assert "b.offsetParent!==null" in helper

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        end = content.find("\nasync function ", start + len(marker))
        return content[start:] if end < 0 else content[start:end]

    locked = (
        "addMember", "removeProjectMember", "toggleUserStatus",
        "resetUserPassword", "createUser", "decideRequirementAcceptance",
        "reviewArtifactVersion", "saveProjectQualityRisk", "saveQualityPolicy",
        "saveNotificationPreferences", "ack",
    )
    for name in locked:
        assert f"runUiAction('{name}',async()=>" in function_body(name), name

    for name in ("addMember", "removeProjectMember", "decideRequirementAcceptance",
                 "saveProjectQualityRisk", "saveQualityPolicy"):
        body = function_body(name)
        assert "const projectId=selectedProject,selectionSeq=projectSelectionSeq" in body
        assert "selectionSeq!==projectSelectionSeq||projectId!==selectedProject" in body

    for name in ("toggleUserStatus", "resetUserPassword", "createUser",
                 "saveNotificationPreferences", "ack"):
        body = function_body(name)
        assert "const sessionSeq=authSessionSeq" in body
        assert "sessionSeq!==authSessionSeq" in body

    artifact_review = function_body("reviewArtifactVersion")
    assert "const projectId=selectedProject,selectionSeq=projectSelectionSeq,taskSeq=taskOpenRequestSeq" in artifact_review
    assert "activeTaskDetail?.id!==taskId" in artifact_review


def test_postgresql_security_document_covers_rc53_to_rc56_global_table_boundaries():
    from pathlib import Path

    document = (Path(__file__).resolve().parents[1] / "docs" / "POSTGRESQL_SECURITY.md").read_text()
    assert "## RC53–RC56: database ownership and global-table RLS" in document
    for table in ("oidc_states", "schema_meta", "schema_migrations", "tenants"):
        assert f"`{table}`" in document
    assert "daep_schema_owner" in document
    assert "daep_lifecycle_guard" in document
    assert "ACTIVE" in document


def test_remaining_task_and_project_mutations_lock_duplicate_submissions():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    # Mutations rendered in task details, governance and work-package dialogs
    # must use the shared lock so double clicks cannot create duplicate writes.
    locked = (
        "createRequirement",
        "submitWorkPackageFromDetail",
        "decideTaskProposal",
        "reviewTaskFromDetail",
        "reviewWorkPackage",
        "revokeTaskCollaborationGrant",
        "updateTaskCollaborationSession",
        "transitionTaskWorkflow",
        "saveProjectGate",
        "submitManagerDecision",
        "assignTaskToAgent",
        "recoverAgentAssignment",
        "testerSetProgress",
        "testerBlockTask",
        "testerAddArtifact",
    )
    for name in locked:
        marker = f"async function {name}("
        start = content.index(marker)
        end_candidates = [
            content.find("\\nasync function ", start + len(marker)),
            content.find("\\nfunction ", start + len(marker)),
        ]
        end_candidates = [end for end in end_candidates if end >= 0]
        end = min(end_candidates) if end_candidates else len(content)
        body = content[start:end]
        assert f"runUiAction('{name}',async()=>{{" in body, name

    # Context guards remain inside the locked operation; locking must not
    # weaken the project/task generation checks already preventing stale UI.
    for name in (
        "decideTaskProposal",
        "reviewTaskFromDetail",
        "reviewWorkPackage",
        "revokeTaskCollaborationGrant",
        "updateTaskCollaborationSession",
    ):
        start = content.index(f"async function {name}(")
        end_candidates = [
            content.find("\\nasync function ", start + 1),
            content.find("\\nfunction ", start + 1),
        ]
        end_candidates = [end for end in end_candidates if end >= 0]
        body = content[start:min(end_candidates) if end_candidates else len(content)]
        assert "selectionSeq!==projectSelectionSeq" in body, name
        assert "taskSeq!==taskOpenRequestSeq" in body, name

    for name in ("saveProjectGate", "submitManagerDecision"):
        start = content.index(f"async function {name}(")
        end = content.find("\\nasync function ", start + 1)
        body = content[start:] if end < 0 else content[start:end]
        assert "selectionSeq!==projectSelectionSeq" in body, name


def test_remaining_project_and_task_mutations_lock_and_reject_stale_context():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        ends = [
            content.find("\\nasync function ", start + len(marker)),
            content.find("\\nfunction ", start + len(marker)),
        ]
        ends = [end for end in ends if end >= 0]
        return content[start:min(ends) if ends else len(content)]

    for name in (
        "closeSelectedProject", "reopenSelectedProject", "scanProjectHealth",
        "saveTaskDependencies", "scanStalledWorkPackages",
        "reassignCoordinationPackage",
    ):
        body = function_body(name)
        assert f"runUiAction('{name}',async()=>{{" in body, name

    for name in (
        "closeSelectedProject", "reopenSelectedProject", "scanProjectHealth",
        "scanStalledWorkPackages", "reassignCoordinationPackage",
    ):
        body = function_body(name)
        assert "selectionSeq=projectSelectionSeq,projectId=selectedProject" in body, name
        assert "selectionSeq!==projectSelectionSeq||projectId!==selectedProject" in body, name

    dependencies = function_body("saveTaskDependencies")
    assert "taskSeq=taskOpenRequestSeq" in dependencies
    assert "taskSeq!==taskOpenRequestSeq" in dependencies

    for name in ("createRequirement", "submitWorkPackageFromDetail"):
        body = function_body(name)
        assert "runUiAction('" + name + "',async()=>{" in body
        assert "selectionSeq!==projectSelectionSeq" in body

    package = function_body("submitWorkPackageFromDetail")
    assert "activeTaskDetail?.id!==parentId" in package
    assert "taskSeq!==taskOpenRequestSeq" in package

    project = function_body("createProject")
    assert "sessionSeq=authSessionSeq" in project
    assert "if(sessionSeq!==authSessionSeq)return" in project


def test_async_modal_loaders_ignore_closed_replaced_and_stale_contexts():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    assert "let modalLifecycleSeq=0,modalRequestSeq=0;" in content
    assert "function openModal(title,html){modalLifecycleSeq++;" in content
    assert "function closeModal(){modalLifecycleSeq++;" in content

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        ends = [
            content.find("\\nasync function ", start + len(marker)),
            content.find("\\nfunction ", start + len(marker)),
        ]
        ends = [end for end in ends if end >= 0]
        return content[start:min(ends) if ends else len(content)]

    for name in (
        "openUserDetail",
        "showRequirementAcceptance",
        "openProjectQualityRisk",
        "openQualityPolicyDesigner",
    ):
        body = function_body(name)
        assert "requestSeq=++modalRequestSeq" in body, name
        assert "lifecycleSeq=modalLifecycleSeq" in body, name
        assert "requestSeq!==modalRequestSeq" in body, name
        assert "lifecycleSeq!==modalLifecycleSeq" in body, name

    for name in (
        "showRequirementAcceptance",
        "openProjectQualityRisk",
        "openQualityPolicyDesigner",
    ):
        body = function_body(name)
        assert "selectionSeq=projectSelectionSeq,projectId=selectedProject" in body
        assert "selectionSeq!==projectSelectionSeq||projectId!==selectedProject" in body

    user_detail = function_body("openUserDetail")
    assert "sessionSeq=authSessionSeq" in user_detail
    assert "sessionSeq!==authSessionSeq" in user_detail

    candidates = function_body("loadMemberCandidates")
    assert "lifecycleSeq=modalLifecycleSeq" in candidates
    assert "projectId!==selectedProject" in candidates
    assert "$('modal')?.classList.contains('hidden')" in candidates


def test_modal_templates_preserve_details_and_task_modal_checks_final_await():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        ends = [
            content.find("\\nasync function ", start + len(marker)),
            content.find("\\nfunction ", start + len(marker)),
        ]
        ends = [end for end in ends if end >= 0]
        return content[start:min(ends) if ends else len(content)]

    risk = function_body("openProjectQualityRisk")
    for marker in (
        "已发生 ", "r.occurrence_count", "r.task_title||r.task_id",
        "r.artifact_version_id", "r.first_seen_at", "r.last_seen_at",
        "失败发生记录", "项目审计时间线", "d.occurrences", "d.audit_events",
        "requestSeq!==modalRequestSeq", "lifecycleSeq!==modalLifecycleSeq",
    ):
        assert marker in risk, marker

    acceptance = function_body("showRequirementAcceptance")
    for marker in (
        "验收标准", "交付任务", "质量门禁检查",
        "decideRequirementAcceptance(", "requestSeq!==modalRequestSeq",
        "lifecycleSeq!==modalLifecycleSeq",
    ):
        assert marker in acceptance, marker

    policy = function_body("openQualityPolicyDesigner")
    for marker in (
        "qpCoverage", "qpFailed", "qpTypes", "qpCommit",
        "qpReport", "qpStages", "saveQualityPolicy()",
        "requestSeq!==modalRequestSeq", "lifecycleSeq!==modalLifecycleSeq",
    ):
        assert marker in policy, marker

    user_detail = function_body("openUserDetail")
    assert "openResetPassword(" in user_detail
    assert "toggleUserStatus(" in user_detail
    members = function_body("openMembers")
    assert "removeProjectMember(" in members
    assert "await loadMemberCandidates()" in members

    task = function_body("openTask")
    assert "lifecycleSeq=modalLifecycleSeq" in task
    assert "lifecycleSeq!==modalLifecycleSeq)return;activeTaskDetail=t;" in task
    assert "const collaborationPanel=await renderTaskCollaborationPanel(" in task
    assert (
        "lifecycleSeq!==modalLifecycleSeq)return;openModal(t.title,"
        in task
    )
    assert "+collaborationPanel+'<h3>依赖关系</h3>" in task
    assert "await renderTaskCollaborationPanel(" not in task[task.index("openModal(t.title"):]


def test_auth_scoped_and_project_scoped_loaders_reject_stale_responses():
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    content = dashboard.text

    def function_body(name):
        marker = f"async function {name}("
        start = content.index(marker)
        ends = [
            content.find("\\nasync function ", start + len(marker)),
            content.find("\\nfunction ", start + len(marker)),
        ]
        ends = [end for end in ends if end >= 0]
        return content[start:min(ends) if ends else len(content)]

    projects = function_body("loadProjects")
    assert "sessionSeq=authSessionSeq" in projects
    assert "requestSeq=++projectsRequestSeq" in projects
    assert "sessionSeq!==authSessionSeq||requestSeq!==projectsRequestSeq" in projects

    users = function_body("loadUsers")
    assert "sessionSeq=authSessionSeq" in users
    assert "requestSeq=++usersRequestSeq" in users
    assert "sessionSeq!==authSessionSeq||requestSeq!==usersRequestSeq" in users

    inbox = function_body("loadInbox")
    assert "requestSeq=++inboxRequestSeq" in inbox
    assert "requestedStatus=inboxStatus" in inbox
    assert "requestedStatus!==inboxStatus" in inbox
    assert "sessionSeq!==authSessionSeq" in inbox

    preferences = function_body("loadNotificationPreferences")
    assert "sessionSeq=authSessionSeq" in preferences
    assert "requestSeq=++notificationPrefsRequestSeq" in preferences
    assert "sessionSeq!==authSessionSeq||requestSeq!==notificationPrefsRequestSeq" in preferences

    matches = function_body("recommendProjectAgents")
    assert "projectId=selectedProject,selectionSeq=projectSelectionSeq" in matches
    assert "selectionSeq!==projectSelectionSeq||projectId!==selectedProject" in matches
