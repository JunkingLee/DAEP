import hashlib
import os

from fastapi.testclient import TestClient

from app.core.database.connection import conn
from app.main import app

app.state.services.init()
client = TestClient(app)
ADMIN = {"Authorization": "Bearer " + os.environ["DAEP_ADMIN_TOKEN"]}
WORKER = {"Authorization": "Bearer " + os.environ["DAEP_WORKER_TOKEN"]}


def setup_project_task():
    p = client.post("/api/v1/projects", headers=ADMIN, json={"name": "Demo"})
    assert p.status_code == 200
    pid = p.json()["id"]
    m = client.post("/api/v1/members", headers=ADMIN, json={"name": "Developer"})
    assert m.status_code == 200
    mid, token = m.json()["id"], m.json()["token"]
    db = conn()
    stored = db.execute("SELECT token FROM members WHERE id=?", (mid,)).fetchone()[0]
    db.close()
    assert stored == hashlib.sha256(token.encode()).hexdigest() and stored != token
    r = client.post(
        "/api/v1/requirements", headers=ADMIN, json={"project_id": pid, "title": "Order API"}
    )
    assert r.status_code == 200
    t = client.post(
        "/api/v1/tasks",
        headers=ADMIN,
        json={"requirement_id": r.json()["id"], "title": "Implement API", "assignee_member_ids": [mid]},
    )
    assert t.status_code == 200
    return pid, mid, token, t.json()["id"]


def bind_agent_to_task_project(agent_id, task_id, headers=ADMIN):
    with conn() as db:
        row = db.execute(
            "SELECT r.project_id FROM tasks t JOIN requirements r ON r.id=t.requirement_id WHERE t.id=?",
            (task_id,),
        ).fetchone()
    assert row, f"Task {task_id} must exist before binding an Agent"
    response = client.post(
        f"/api/v1/agents/{agent_id}/projects",
        headers=headers,
        json={"project_id": row["project_id"], "role": "member", "work_function": "developer"},
    )
    assert response.status_code == 200, response.text
