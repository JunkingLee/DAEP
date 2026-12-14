from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OVERVIEW = (ROOT / "web2.0" / "src" / "views" / "OverviewView.vue").read_text(encoding="utf-8")
WORKBENCH = (ROOT / "web2.0" / "src" / "views" / "WorkbenchView.vue").read_text(encoding="utf-8")
DEPENDENCIES = (ROOT / "web2.0" / "src" / "views" / "DependenciesView.vue").read_text(encoding="utf-8")
PACKAGES = (ROOT / "web2.0" / "src" / "views" / "WorkPackagesView.vue").read_text(encoding="utf-8")
STORE = (ROOT / "web2.0" / "src" / "store" / "appStore.ts").read_text(encoding="utf-8")
MAIN = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
TASK_CRUD = (ROOT / "app" / "api" / "tasks" / "crud.py").read_text(encoding="utf-8")


def test_dashboard_exposes_project_metrics_and_task_workbench():
    for marker in ("totalTasks", "doneTasks", "reviewTasks", "blockedTasks", "activeTasks", "appState.tasks"):
        assert marker in OVERVIEW
    assert "/api/v1/me/workbench" in WORKBENCH
    assert "appState.activeTaskId = item.id" in WORKBENCH
    assert "appState.tasks" in WORKBENCH


def test_task_detail_and_project_work_package_views_use_authorized_apis():
    assert "work-packages" in PACKAGES
    assert "/review" in PACKAGES and "/reassign" in PACKAGES
    assert "activeTaskId" in STORE


def test_dependency_graph_is_interactive_and_accessible():
    assert "dependencyEdges" in DEPENDENCIES
    assert "<svg" in DEPENDENCIES
    assert "@click" in DEPENDENCIES
    assert "role=" in DEPENDENCIES or "aria-" in DEPENDENCIES


def test_project_task_listing_includes_dependency_ids():
    endpoint = TASK_CRUD.split("@app.get('/api/v1/projects/{pid}/tasks')", 1)[1].split("@app.post('/api/v1/requirements')", 1)[0]
    assert "item['dependencies']" in endpoint
    assert "depends_on_task_id" in endpoint


def test_dependency_editor_is_project_role_gated_and_calls_authorized_api():
    assert "DependenciesView" in (ROOT / "web2.0" / "src" / "App.vue").read_text(encoding="utf-8")
    assert "@app.put('/api/v1/tasks/{tid}/dependencies')" in TASK_CRUD
    assert "require_project_access(c,project_id,a,write=True)" in TASK_CRUD


def test_dependency_update_endpoint_has_scope_and_cycle_guards():
    start = TASK_CRUD.index("@app.put('/api/v1/tasks/{tid}/dependencies')")
    endpoint = TASK_CRUD[start:]
    assert "require_project_access(c,project_id,a,write=True)" in endpoint
    assert "Dependencies must belong to the same project" in endpoint
    assert "Dependency would create a cycle" in endpoint
    assert "task.dependencies.updated" in endpoint


def test_project_work_package_board_uses_final_health_surface():
    for marker in ("scan-health", "work-packages", "isManager", "isReviewer"):
        assert marker in PACKAGES
    assert "workHealthItems" in STORE
