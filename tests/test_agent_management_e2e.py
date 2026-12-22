"""Real-browser acceptance test for the user-owned Agent management workflow.

Run with:
    DAEP_RUN_BROWSER_E2E=1 pytest -q tests/test_agent_management_e2e.py

The test starts an isolated PostgreSQL-backed DAEP server using the CI test database.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run browser acceptance tests", allow_module_level=True)

playwright_api = pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "browser-e2e-admin-password-2026"


@pytest.fixture(scope="session")
def daep_server(tmp_path_factory):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": os.environ["DATABASE_URL"],
            "DAEP_PRIVILEGED_DATABASE_URL": os.environ.get("DAEP_PRIVILEGED_DATABASE_URL", os.environ["DATABASE_URL"]),
            "DAEP_ADMIN_TOKEN": "browser-e2e-admin-token-" + ("x" * 40),
            "DAEP_WORKER_TOKEN": "browser-e2e-worker-token-" + ("y" * 40),
            "DAEP_BOOTSTRAP_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "PYTHONUNBUFFERED": "1",
        }
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"DAEP test server exited with code {process.returncode}")
            try:
                with urllib.request.urlopen(base_url + "/readyz", timeout=2) as response:
                    if response.status == 200:
                        break
            except (urllib.error.URLError, TimeoutError, OSError):
                time.sleep(0.4)
        else:
            raise RuntimeError("DAEP test server did not become ready within 60 seconds")
        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_agent_management_full_browser_lifecycle(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            page.goto(daep_server, wait_until="networkidle")
            expect(page.locator("#login-username")).to_be_visible()
            page.locator("#login-username").fill(ADMIN_USERNAME)
            page.locator("#login-password").fill(ADMIN_PASSWORD)
            page.get_by_role("button", name="登录并进入平台").click()
            expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)
            expect(page.get_by_text("DAEP", exact=False).first).to_be_visible()

            result = page.evaluate("""async () => {
                const token = localStorage.getItem('daep.web.access_token');
                const call = async (path, method='GET', body, bearer=token) => {
                    const headers = {'Authorization':'Bearer '+bearer};
                    if (body !== undefined) headers['Content-Type']='application/json';
                    const response = await fetch(path,{method,headers,body:body===undefined?undefined:JSON.stringify(body)});
                    const data = await response.json();
                    if (!response.ok) throw new Error(method+' '+path+' => '+response.status+' '+JSON.stringify(data));
                    return data;
                };
                const project = await call('/api/v1/projects','POST',{name:'Web2 Agent E2E Project',description:'modern frontend acceptance'});
                const requirement = await call('/api/v1/requirements','POST',{project_id:project.id,title:'Agent lifecycle requirement'});
                const task = await call('/api/v1/tasks','POST',{requirement_id:requirement.id,title:'Agent lifecycle task',assignee_member_ids:[(await call('/api/v1/me')).id]});
                const created = await call('/api/v1/agents','POST',{name:'Web2 E2E Agent',description:'Agent management'});
                const agent = created.agent;
                const binding = await call('/api/v1/agents/'+agent.id+'/projects','POST',{
                    project_id:project.id,role:'member',work_function:'developer'
                });
                if (binding.status !== 'ACTIVE') throw new Error('Expected admin-approved active Agent project binding: '+JSON.stringify(binding));
                const grant = await call('/api/v1/tasks/'+task.id+'/agent-grants','POST',{
                    agent_id:agent.id,requested_scope:['task.read','task.progress.report']
                });
                const accepted = await call('/api/v1/agent-grants/'+grant.id+'/accept','POST',{},created.token);
                const listed = await call('/api/v1/agents');
                return {project:project.id,task:task.id,agent:agent.id,grant:grant.id,accepted:accepted.status,listed:listed.some(x=>x.id===agent.id)};
            }""")
            assert result["project"] and result["task"] and result["agent"] and result["grant"]
            assert result["accepted"] in ("ACCEPTED", "AUTHORIZED")
            assert result["listed"] is True
        finally:
            browser.close()


def test_agent_security_negative_browser_flows(daep_server):
    """Prove ownership, project-role and revoked-token checks in real sessions."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        admin = browser.new_page()
        owner = browser.new_page()
        attacker = browser.new_page()
        manager = browser.new_page()
        try:
            def login(page, username, password):
                page.goto(daep_server, wait_until="domcontentloaded")
                expect(page.locator("#login-username")).to_be_visible()
                page.locator("#login-username").fill(username)
                page.locator("#login-password").fill(password)
                page.get_by_role("button", name="登录并进入平台").click()
                expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)

            def api(page, method, path, body=None, bearer=None):
                return page.evaluate(
                    """async ({method, path, body, bearer}) => {
                        const token = bearer || localStorage.getItem('daep.web.access_token');
                        const headers = token ? {'Authorization': 'Bearer ' + token} : {};
                        if (body !== null && body !== undefined) headers['Content-Type'] = 'application/json';
                        const response = await fetch(path, {
                            method, headers,
                            body: body === null || body === undefined ? undefined : JSON.stringify(body)
                        });
                        let data = null;
                        try { data = await response.json(); } catch (_) {}
                        return {status: response.status, body: data};
                    }""",
                    {"method": method, "path": path, "body": body, "bearer": bearer},
                )

            login(admin, ADMIN_USERNAME, ADMIN_PASSWORD)
            suffix = str(time.time_ns())
            owner_username = "e2e.owner." + suffix
            attacker_username = "e2e.attacker." + suffix
            owner_password = "owner-e2e-password-2026"
            attacker_password = "attacker-e2e-password-2026"

            owner_result = api(admin, "POST", "/api/v1/members", {
                "name": "Browser E2E Agent Owner",
                "username": owner_username,
                "password": owner_password,
                "role": "member",
            })
            assert owner_result["status"] == 200, owner_result
            attacker_result = api(admin, "POST", "/api/v1/members", {
                "name": "Browser E2E Agent Attacker",
                "username": attacker_username,
                "password": attacker_password,
                "role": "member",
            })
            assert attacker_result["status"] == 200, attacker_result
            manager_username = "e2e.manager." + suffix
            manager_password = "manager-e2e-password-2026"
            manager_result = api(admin, "POST", "/api/v1/members", {
                "name": "Browser E2E Project Manager",
                "username": manager_username,
                "password": manager_password,
                "role": "member",
            })
            assert manager_result["status"] == 200, manager_result

            project_result = api(admin, "POST", "/api/v1/projects", {
                "name": "Browser E2E Restricted Project " + suffix,
                "description": "Isolated project for negative authorization checks",
                "tenant_id": "tenant-default",
            })
            assert project_result["status"] == 200, project_result
            project_id = project_result["body"]["id"]
            membership = api(admin, "POST", f"/api/v1/projects/{project_id}/members", {
                "member_id": attacker_result["body"]["id"],
                "role": "member",
                "work_function": "developer",
            })
            assert membership["status"] == 200, membership
            manager_membership = api(admin, "POST", f"/api/v1/projects/{project_id}/members", {
                "member_id": manager_result["body"]["id"],
                "role": "manager",
                "work_function": "product",
            })
            assert manager_membership["status"] == 200, manager_membership

            login(owner, owner_username, owner_password)
            owner_agent = api(owner, "POST", "/api/v1/agents", {
                "name": "Private Owner Agent",
                "description": "Must not be accessible by another member",
            })
            assert owner_agent["status"] == 200, owner_agent
            owner_agent_id = owner_agent["body"]["agent"]["id"]
            owner_agent_token = owner_agent["body"]["token"]

            login(attacker, attacker_username, attacker_password)
            attacker_agent = api(attacker, "POST", "/api/v1/agents", {
                "name": "Member Agent Without Manager Role",
                "description": "Cannot bind to a project as a regular member",
            })
            assert attacker_agent["status"] == 200, attacker_agent
            attacker_agent_id = attacker_agent["body"]["agent"]["id"]

            # Every ownership-sensitive operation must be rejected server-side.
            detail = api(attacker, "GET", f"/api/v1/agents/{owner_agent_id}")
            assert detail["status"] == 403, detail
            update = api(attacker, "PATCH", f"/api/v1/agents/{owner_agent_id}", {
                "name": "Unauthorized Rename",
                "description": "must not persist",
                "status": "ACTIVE",
            })
            assert update["status"] == 403, update
            rotate = api(attacker, "POST", f"/api/v1/agents/{owner_agent_id}/tokens/rotate")
            assert rotate["status"] == 403, rotate
            revoke = api(attacker, "POST", f"/api/v1/agents/{owner_agent_id}/tokens/revoke")
            assert revoke["status"] == 403, revoke

            # Agent owner can request binding as an ordinary project member.
            bind = api(attacker, "POST", f"/api/v1/agents/{attacker_agent_id}/projects", {
                "project_id": project_id,
                "work_function": "product",
                "role": "member",
            })
            assert bind["status"] == 200, bind
            assert bind["body"]["status"] == "PENDING"
            own_agents = api(attacker, "GET", "/api/v1/agents")
            assert own_agents["status"] == 200, own_agents
            own_agent_row = next(x for x in own_agents["body"] if x["id"] == attacker_agent_id)
            assert own_agent_row["project_requests"][0]["status"] == "PENDING"

            # Ordinary members cannot inspect or approve project binding requests.
            denied_inbox = api(attacker, "GET", f"/api/v1/projects/{project_id}/agent-binding-requests")
            assert denied_inbox["status"] == 403, denied_inbox
            denied_approval = api(attacker, "POST", f"/api/v1/agent-project-binding-requests/{bind['body']['id']}/approve", {})
            assert denied_approval["status"] == 403, denied_approval

            # The manager can review the request but cannot see the owner's private Agent inventory.
            login(manager, manager_username, manager_password)
            manager_agents = api(manager, "GET", "/api/v1/agents")
            assert manager_agents["status"] == 200, manager_agents
            assert all(x["id"] != attacker_agent_id for x in manager_agents["body"])
            inbox = api(manager, "GET", f"/api/v1/projects/{project_id}/agent-binding-requests")
            assert inbox["status"] == 200, inbox
            assert len(inbox["body"]["items"]) == 1
            assert inbox["body"]["items"][0]["agent_name"] == "Member Agent Without Manager Role"
            approved = api(manager, "POST", f"/api/v1/agent-project-binding-requests/{bind['body']['id']}/approve", {
                "review_note": "Approved for product analysis"
            })
            assert approved["status"] == 200, approved
            assert approved["body"]["status"] == "APPROVED"
            empty_inbox = api(manager, "GET", f"/api/v1/projects/{project_id}/agent-binding-requests")
            assert empty_inbox["status"] == 200 and empty_inbox["body"]["items"] == [], empty_inbox

            owner_detail = api(attacker, "GET", f"/api/v1/agents/{attacker_agent_id}")
            assert owner_detail["status"] == 200, owner_detail
            assert any(x["project_id"] == project_id for x in owner_detail["body"]["projects"])

            rejected_agent = api(attacker, "POST", "/api/v1/agents", {
                "name": "Agent Request To Reject",
                "description": "Verify explicit rejection and owner visibility",
            })
            assert rejected_agent["status"] == 200, rejected_agent
            rejected_request = api(attacker, "POST", f"/api/v1/agents/{rejected_agent['body']['agent']['id']}/projects", {
                "project_id": project_id,
                "work_function": "product",
                "role": "member",
            })
            assert rejected_request["status"] == 200, rejected_request
            rejected = api(manager, "POST", f"/api/v1/agent-project-binding-requests/{rejected_request['body']['id']}/reject", {
                "review_note": "Project scope does not currently require this Agent"
            })
            assert rejected["status"] == 200, rejected
            assert rejected["body"]["status"] == "REJECTED"
            rejected_owner_list = api(attacker, "GET", "/api/v1/agents")
            rejected_row = next(x for x in rejected_owner_list["body"] if x["id"] == rejected_agent["body"]["agent"]["id"])
            assert rejected_row["project_requests"][0]["status"] == "REJECTED"

            # The real owner revokes the credential; MCP authentication must fail.
            revoke_own = api(owner, "POST", f"/api/v1/agents/{owner_agent_id}/tokens/revoke")
            assert revoke_own["status"] == 200, revoke_own
            mcp = api(owner, "GET", "/api/v1/mcp/context", bearer=owner_agent_token)
            assert mcp["status"] == 401, mcp
            agent_tasks = api(owner, "GET", "/api/v1/agents/me/tasks", bearer=owner_agent_token)
            assert agent_tasks["status"] == 401, agent_tasks

            # Ensure rejected cross-owner mutations did not rename the resource.
            owner_detail = api(owner, "GET", f"/api/v1/agents/{owner_agent_id}")
            assert owner_detail["status"] == 200, owner_detail
            assert owner_detail["body"]["name"] == "Private Owner Agent"
        finally:
            browser.close()


def test_operator_personal_agent_list_and_count_only_show_the_current_owner(daep_server):
    import uuid

    suffix = uuid.uuid4().hex[:8]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            endpoint = daep_server + "/api/v1"

            def post(path, body, token=None):
                r = page.request.post(endpoint + path, data=body,
                                      headers={"Authorization": f"Bearer {token}"} if token else {})
                assert r.ok, r.text()
                return r.json()

            name = f"Owned browser agent {suffix}"
            other_name = f"Another member agent {suffix}"
            admin = post("/auth/login", {"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})["access_token"]
            own = post("/agents", {"name": name}, admin)["agent"]
            other = post("/members", {"name": f"Other owner {suffix}"}, admin)
            foreign = post("/agents", {"name": other_name}, other["token"])["agent"]
            headers = {"Authorization": f"Bearer {admin}"}
            global_response = page.request.get(endpoint + "/agents", headers=headers)
            assert global_response.ok, global_response.text()
            assert {own["id"], foreign["id"]} <= {row["id"] for row in global_response.json()}
            owned_response = page.request.get(endpoint + "/agents?owned_only=true", headers=headers)
            assert owned_response.ok, owned_response.text()
            personal = owned_response.json()
            assert own["id"] in {row["id"] for row in personal}
            assert all(row["owner_member_id"] == own["owner_member_id"] for row in personal)

            page.goto(daep_server, wait_until="domcontentloaded")
            page.locator("#login-username").fill(ADMIN_USERNAME)
            page.locator("#login-password").fill(ADMIN_PASSWORD)
            page.get_by_role("button", name="登录并进入平台").click()
            count = page.get_by_role("button", name="我的本地 Agent", exact=False)
            expect(count.locator("b")).to_have_text(str(len(personal)), timeout=20000)
            count.click()
            card = page.get_by_role("article").filter(has=page.get_by_role("heading", name=name, exact=True))
            expect(card.get_by_role("button", name="重新生成 Token", exact=True)).to_be_visible()
            expect(card.get_by_role("button", name="申请接入项目", exact=True)).to_be_visible()
            expect(card.get_by_role("button", name="配置执行授权", exact=True)).to_be_visible()
            expect(page.get_by_role("heading", name=other_name, exact=True)).to_have_count(0)
            expect(page.get_by_text(foreign["id"], exact=True)).to_have_count(0)
        finally:
            browser.close()
