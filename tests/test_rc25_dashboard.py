from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
OVERVIEW = (ROOT / "web2.0" / "src" / "views" / "OverviewView.vue").read_text(encoding="utf-8")
KANBAN = (ROOT / "web2.0" / "src" / "views" / "WorkKanbanView.vue").read_text(encoding="utf-8")
TASK = (ROOT / "web2.0" / "src" / "components" / "modals" / "TaskDetailModal.vue").read_text(encoding="utf-8")
DEPENDENCIES = (ROOT / "web2.0" / "src" / "views" / "DependenciesView.vue").read_text(encoding="utf-8")
PACKAGES = (ROOT / "web2.0" / "src" / "views" / "WorkPackagesView.vue").read_text(encoding="utf-8")
STORE = (ROOT / "web2.0" / "src" / "store" / "appStore.ts").read_text(encoding="utf-8")


def test_web2_dashboard_exposes_project_metrics_and_task_board():
    assert "workHealth" in OVERVIEW
    assert "appState.tasks" in OVERVIEW or "tasks" in OVERVIEW
    assert "任务看板" in KANBAN
    assert "appState.tasks" in KANBAN


def test_web2_task_detail_uses_existing_authorized_collaboration_apis():
    for feature in ("/work-packages", "/work-timeline", "actor_name", "actor_type"):
        assert feature in TASK
    assert "localStorage" in STORE


def test_web2_dependency_graph_is_interactive_and_accessible():
    assert "dependencyEdges" in DEPENDENCIES
    assert "<svg" in DEPENDENCIES
    assert 'aria-label="任务依赖图"' in DEPENDENCIES
    assert "前置依赖任务" in DEPENDENCIES


def test_project_task_listing_includes_dependency_ids():
    endpoint = MAIN.split("@app.get('/api/v1/projects/{pid}/tasks')", 1)[1].split("@app.post('/api/v1/requirements')", 1)[0]
    assert "item['dependencies']" in endpoint
    assert "depends_on_task_id" in endpoint


def test_web2_dependency_editor_uses_task_detail_and_authorized_api():
    assert "dependencies" in TASK
    assert "isManager" in TASK
    assert "method: 'PUT'" in TASK or "method: \"PUT\"" in TASK


def test_dependency_update_endpoint_has_scope_and_cycle_guards():
    start = MAIN.index("@app.put('/api/v1/tasks/{tid}/dependencies')")
    end = MAIN.index("@app.get('/api/v1/me/tasks')", start)
    endpoint = MAIN[start:end]
    assert "require_project_access(c,project_id,a,write=True)" in endpoint
    assert "Dependencies must belong to the same project" in endpoint
    assert "Dependency would create a cycle" in endpoint
    assert "task.dependencies.updated" in endpoint


def test_web2_work_package_board_uses_project_health_surface():
    assert "Work Package" in PACKAGES
    assert "scan-health" in PACKAGES
    assert "work-packages" in PACKAGES
    assert "health" in PACKAGES.lower()
