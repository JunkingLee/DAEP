from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
ACCESS = (ROOT / "app" / "core" / "access" / "policies.py").read_text(encoding="utf-8")


def test_access_policies_are_extracted_from_application_composition():
    for marker in (
        "build_access_policy_services",
        "def is_admin",
        "def require_member_actor",
        "def require_project_planning_access",
        "def require_project_access",
        "def task_project",
        "def require_task_access",
        "Tenant isolation violation",
        "Agent project binding required",
        "Human Member task assignment required",
    ):
        assert marker in ACCESS
    for marker in (
        "def is_admin",
        "def require_member_actor",
        "def require_project_planning_access",
        "def require_project_access",
        "def task_project",
        "def require_task_access",
    ):
        assert marker not in MAIN
    container = (ROOT / "app/core/container.py").read_text(encoding="utf-8")
    assert "build_access_policy_services" in container
