from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_local_compose_wires_bootstrap_admin_password():
    compose = (ROOT / "docker-compose.rc8.yaml").read_text(encoding="utf-8")
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "LOCAL_DEVELOPMENT.md").read_text(encoding="utf-8")
    assert "DAEP_BOOTSTRAP_ADMIN_PASSWORD: ${DAEP_BOOTSTRAP_ADMIN_PASSWORD:?Set DAEP_BOOTSTRAP_ADMIN_PASSWORD}" in compose
    assert "DAEP_BOOTSTRAP_ADMIN_PASSWORD=" in env
    assert "用户名：`admin`" in guide
    assert "首次 Web 管理员登录密码" in guide


def test_local_compose_uses_explicit_local_privileged_database_url():
    compose = (ROOT / "docker-compose.rc8.yaml").read_text(encoding="utf-8")
    assert "DAEP_PRIVILEGED_DATABASE_URL: postgresql://daep:${DAEP_POSTGRES_PASSWORD}@postgres:5432/daep" in compose
    assert "Local-only RC8 profile" in compose


def test_first_login_without_projects_has_direct_create_project_entry():
    overview = (ROOT / "web2.0" / "src" / "views" / "OverviewView.vue").read_text(encoding="utf-8")
    assert "欢迎使用 DAEP，先创建你的第一个项目" in overview
    assert "appState.modals.createProject = true" in overview
    assert "创建第一个项目" in overview


def test_local_guide_distinguishes_platform_accounts_from_project_roles():
    guide = (ROOT / "docs" / "LOCAL_DEVELOPMENT.md").read_text(encoding="utf-8")
    assert "项目成员账号与项目角色是两件事" in guide
    assert "平台角色（admin / manager / member）" in guide
    assert "一次性 API Token" in guide


def test_project_member_panel_uses_existing_membership_apis_and_role_boundaries():
    panel = (ROOT / "web2.0" / "src" / "components" / "ProjectMembersPanel.vue").read_text(encoding="utf-8")
    overview = (ROOT / "web2.0" / "src" / "views" / "OverviewView.vue").read_text(encoding="utf-8")
    assert "/member-candidates" in panel
    assert "method: 'POST'" in panel and "work_function: workFunction.value" in panel
    assert "method: 'PATCH'" in panel and "work_function: value" in panel
    assert "method: 'DELETE'" in panel
    assert "canGrantManager" in panel and "canGrantOwner" in panel
    assert "ProjectMembersPanel" in overview and "项目成员与角色" in overview


def test_platform_member_ui_requires_a_known_initial_web_password():
    modal = (ROOT / "web2.0" / "src" / "components" / "modals" / "AdminAndProfileModals.vue").read_text(encoding="utf-8")
    assert "初始密码（必填，12-256 位）" in modal
    assert 'type="password" required minlength="12" maxlength="256"' in modal
    assert "留空自动生成随机安全密码" not in modal


def test_task_creation_starts_workflow_run_from_current_project_snapshot():
    modal = (ROOT / "web2.0" / "src" / "components" / "modals" / "ProjectAndWorkModals.vue").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    task_crud = (ROOT / "app" / "api" / "tasks" / "crud.py").read_text(encoding="utf-8")
    run_store = (ROOT / "app" / "workflow" / "stores" / "runs.py").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "LOCAL_DEVELOPMENT.md").read_text(encoding="utf-8")
    assert "await api('/api/v1/tasks'" in modal
    assert "start_workflow_run(" in task_crud
    assert "workflow_config=project_workflow_config(c,req['project_id'])" in task_crud
    assert "workflow_snapshot_digest(snapshot_json)" in run_store
    assert "创建 Task 时，后端会在同一业务操作中" in guide
    assert "建议先应用并确认模板，再创建用于验证的 Task" in guide


def test_workflow_execution_timeline_distinguishes_node_actors_and_runtime_state():
    view = (ROOT / "web2.0" / "src" / "views" / "WorkflowExecutionView.vue").read_text(encoding="utf-8")
    assert "AGENT:'Agent 节点'" in view
    assert "SCRIPT:'脚本节点'" in view
    assert "CONDITION:'条件判断节点'" in view
    assert "SUBWORKFLOW:'子流程节点'" in view
    assert "SYSTEM:'系统节点'" in view
    assert "未代表外部 Runtime 已启动" in view
    assert "不调用外部 Agent" in view


def test_optional_agent_runtime_settings_reach_local_worker_container():
    compose = (ROOT / "docker-compose.rc8.yaml").read_text(encoding="utf-8")
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "LOCAL_DEVELOPMENT.md").read_text(encoding="utf-8")
    worker_block = compose.split("  daep-worker:", 1)[1].split("\n  volumes:", 1)[0]
    assert "DAEP_AGENT_RUNTIME_URL: ${DAEP_AGENT_RUNTIME_URL:-}" in worker_block
    assert "DAEP_AGENT_RUNTIME_TOKEN: ${DAEP_AGENT_RUNTIME_TOKEN:-}" in worker_block
    assert "DAEP_AGENT_RUNTIME_URL=" in env
    assert "DAEP_AGENT_RUNTIME_TOKEN=" in env
    assert "当前没有内置的 Agent 模拟器" in guide
    assert "不是 Dry Run" in guide



def test_database_configuration_no_longer_defaults_to_sqlite():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    alembic_ini = (ROOT / "alembic.ini").read_text(encoding="utf-8")
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "DAEP_DB_PATH" not in dockerfile
    assert "sqlite" not in alembic_ini.lower()
    assert "image: postgres:17" in compose
    assert "DATABASE_URL: postgresql://" in compose
    assert "DAEP_DB_PATH" not in compose


def test_application_runtime_requires_postgresql_without_fallback():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "PostgreSQL is required: set DATABASE_URL" in main
    assert "DATABASE_URL must point to PostgreSQL" in conftest

 
def test_single_web_entrypoint_and_no_v2_ui_prefix():
    guide = (ROOT / "docs" / "LOCAL_DEVELOPMENT.md").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    vite = (ROOT / "web2.0" / "vite.config.ts").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "`http://localhost:8000/`" in guide
    assert "`http://localhost:8000/v2/`" not in guide
    assert "WEB_DIR" not in main and "'/v2/assets'" not in main
    assert "base: '/'" in vite
    assert "COPY web ./web" not in dockerfile
