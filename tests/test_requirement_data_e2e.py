"""Real-browser requirement data-shape and acceptance-display regression tests.

The suite creates realistic requirement data through the API, then verifies the
same data through the Web 2.0 Work & Kanban UI and acceptance-report modal.
"""
from __future__ import annotations

import os
import re
from uuid import uuid4

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run browser acceptance tests", allow_module_level=True)

playwright_api = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect
sync_playwright = playwright_api.sync_playwright

from test_agent_management_e2e import daep_server, ADMIN_PASSWORD, ADMIN_USERNAME


def test_requirement_acceptance_criteria_survives_api_to_browser_rendering(daep_server):
    criteria = [
        "用户可以创建需求并保存业务目标",
        "需求列表必须展示正确的验收标准数量",
        "需求详情必须逐条展示结构化验收标准",
        "验收报告必须加载全部验收标准",
        "验收人员可以逐条勾选验收标准",
        "验收状态必须与需求状态保持一致",
        "关联任务完成状态必须在验收报告中可见",
        "交付物证据必须能够关联到任务",
        "页面刷新后验收标准不能丢失",
        "特殊字符与较长文本必须保持原样展示",
    ]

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

            setup = page.evaluate(
                """async (criteria) => {
                    const token = localStorage.getItem('daep.web.access_token');
                    const call = async (path, method='GET', body) => {
                        const headers = {'Authorization':'Bearer '+token};
                        if (body !== undefined) headers['Content-Type']='application/json';
                        const response = await fetch(path, {
                            method, headers,
                            body: body === undefined ? undefined : JSON.stringify(body)
                        });
                        const data = await response.json();
                        if (!response.ok) {
                            throw new Error(method+' '+path+' => '+response.status+' '+JSON.stringify(data));
                        }
                        return data;
                    };

                    const project = await call('/api/v1/projects', 'POST', {
                        name: 'Browser E2E Requirement Data Project',
                        description: 'Realistic requirement data-shape regression'
                    });
                    const requirement = await call('/api/v1/requirements', 'POST', {
                        project_id: project.id,
                        title: 'Browser E2E 十条验收标准需求',
                        description: '验证需求列表、验收报告与刷新后的真实数据展示。',
                        acceptance_criteria: criteria
                    });
                    const listed = await call('/api/v1/projects/'+project.id+'/requirements');
                    const detail = await call('/api/v1/requirements/'+requirement.id);
                    const report = await call('/api/v1/requirements/'+requirement.id+'/acceptance-report');

                    return {
                        projectId: project.id,
                        requirementId: requirement.id,
                        listed,
                        detail,
                        report
                    };
                }""",
                criteria,
            )

            listed = setup["listed"]
            assert len(listed) == 1, listed
            assert isinstance(listed[0]["acceptance_criteria"], list), listed[0]
            assert listed[0]["acceptance_criteria"] == criteria
            assert setup["detail"]["acceptance_criteria"] == criteria
            assert [item["text"] for item in setup["report"]["acceptance_criteria"]] == criteria
            assert [item["index"] for item in setup["report"]["acceptance_criteria"]] == list(range(len(criteria)))

            # The project was created after the app loaded its project list.
            # Reload so the normal session bootstrap fetches the newly created project.
            page.reload(wait_until="networkidle")
            expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)

            # Switch to the project through the real application control.
            project_switcher = page.get_by_role("combobox", name="切换当前项目")
            project_option = project_switcher.locator(f'option[value="{setup["projectId"]}"]')
            expect(project_option).to_have_count(1, timeout=10000)
            project_switcher.select_option(setup["projectId"])

            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            expect(page.get_by_role("heading", name="工作与任务看板")).to_be_visible(timeout=20000)
            page.get_by_role("button", name=re.compile(r"需求列表与验收")).click()

            # The list must render the typed array as a count, not a string artifact.
            expect(page.get_by_text("Browser E2E 十条验收标准需求", exact=True)).to_be_visible()
            expect(page.get_by_text("验收标准 10 条", exact=True)).to_be_visible()
            expect(page.get_by_text("875", exact=True)).to_have_count(0)

            # Open the actual acceptance modal and verify every criterion is visible.
            page.get_by_role("button", name="查看验收报告").click()
            expect(page.get_by_text("验收标准核对清单", exact=True)).to_be_visible(timeout=10000)
            for criterion in criteria:
                expect(page.get_by_text(criterion, exact=True)).to_be_visible()

            # Reload the browser to prove the persisted API payload still renders correctly.
            page.reload(wait_until="networkidle")
            project_switcher = page.get_by_role("combobox", name="切换当前项目")
            project_switcher.select_option(setup["projectId"])
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            expect(page.get_by_role("heading", name="工作与任务看板")).to_be_visible(timeout=20000)
            page.get_by_role("button", name=re.compile(r"需求列表与验收")).click()
            expect(page.get_by_text("验收标准 10 条", exact=True)).to_be_visible()
            expect(page.get_by_text("875", exact=True)).to_have_count(0)
        finally:
            browser.close()


def test_requirement_acceptance_requires_explicit_checks_by_project_reviewer(daep_server):
    suffix = uuid4().hex[:8]
    criteria = ["验收 API 结果", "验收回归报告"]
    password = "isolated-browser-review-2026"

    with sync_playwright() as playwright:
        request = playwright.request.new_context(base_url=daep_server)
        browser = playwright.chromium.launch()
        try:
            def call(path, method="GET", body=None, token=None):
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                response = request.fetch(path, method=method, data=body, headers=headers)
                assert response.ok, f"{method} {path}: {response.status} {response.text()}"
                return response.json()

            admin_token = call("/api/v1/auth/login", "POST", {
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })["access_token"]
            project = call("/api/v1/projects", "POST", {
                "name": f"Browser acceptance decisions {suffix}",
            }, admin_token)
            pid = project["id"]

            def add_member(project_role):
                username = f"acceptance.{project_role}.{suffix}"
                member = call("/api/v1/members", "POST", {
                    "name": username, "username": username, "password": password,
                }, admin_token)
                call(f"/api/v1/projects/{pid}/members", "POST", {
                    "member_id": member["id"], "role": project_role,
                }, admin_token)
                return member

            author = add_member("member")
            reviewer = add_member("reviewer")

            def add_ready_requirement(title):
                requirement = call("/api/v1/requirements", "POST", {
                    "project_id": pid, "title": title, "acceptance_criteria": criteria,
                }, admin_token)
                rid = requirement["id"]
                task = call("/api/v1/tasks", "POST", {
                    "requirement_id": rid, "title": f"Deliver {title}",
                    "assignee_member_ids": [author["id"]],
                }, admin_token)
                tid = task["id"]
                initial = task["technical_acceptance"]
                criterion_ids = [criterion["id"] for criterion in initial["criteria"]]
                scope = call(f"/api/v1/tasks/{tid}/technical-acceptance-scope", "PUT", {
                    "baseline_sha256": initial["baseline_sha256"], "criterion_ids": criterion_ids,
                    "reason": "The browser test task delivers all listed criteria",
                }, admin_token)
                artifact_url = "https://example.invalid/browser-evidence"
                artifact = call(f"/api/v1/tasks/{tid}/artifacts", "POST", {
                    "artifact_type": "test_report", "uri": artifact_url,
                    "metadata": {"test_summary": {"total": 2, "passed": 2, "failed": 0}},
                    "technical_acceptance": {
                        "scope_sha256": scope["scope_sha256"], "run_id": scope["run_id"],
                        "checks": [{"criterion_id": cid, "outcome": "PASS", "note": "Isolated QA fixture",
                                    "evidence": [{"reference": artifact_url, "sha256": "b" * 64}]} for cid in criterion_ids],
                    },
                }, author["token"])
                call(f"/api/v1/tasks/{tid}/progress", "POST", {"progress": 100}, author["token"])
                call(f"/api/v1/artifact-versions/{artifact['artifact_version_id']}/review", "POST", {
                    "decision": "APPROVE", "comment": "Fixture technical evidence verified",
                    "technical_acceptance": {"scope_sha256": scope["scope_sha256"],
                                             "confirmed_criterion_ids": criterion_ids},
                }, reviewer["token"])
                call(f"/api/v1/tasks/{tid}/review", "POST", {"decision": "APPROVE"}, reviewer["token"])
                report = call(f"/api/v1/requirements/{rid}/acceptance-report", token=reviewer["token"])
                assert report["ready_for_acceptance"] is True, report
                versions = [{
                    "task_id": tid, "artifact_version_id": artifact["artifact_version_id"],
                    "version_number": artifact["version_number"],
                }]
                return rid, versions

            first_title = "验收流程需求 A"
            second_title = "验收流程需求 B"
            first_id, _ = add_ready_requirement(first_title)
            second_id, second_versions = add_ready_requirement(second_title)

            def open_requirement_list(page, username=None):
                page.goto(daep_server, wait_until="networkidle")
                if username:
                    page.locator("#login-username").fill(username)
                    page.locator("#login-password").fill(password)
                    page.get_by_role("button", name="登录并进入平台").click()
                switcher = page.get_by_role("combobox", name="切换当前项目")
                expect(switcher.locator(f'option[value="{pid}"]')).to_have_count(1, timeout=20000)
                switcher.select_option(pid)
                page.get_by_role("button", name="项目", exact=True).click()
                page.get_by_role("button", name="工作与看板").click()
                page.get_by_role("button", name=re.compile(r"需求列表与验收")).click()

            def open_report(page, title):
                row = page.get_by_role("heading", name=title, exact=True).locator("xpath=../../..")
                row.get_by_role("button", name="查看验收报告").click()
                modal = page.get_by_role("dialog")
                expect(modal.get_by_role("heading", name="验收标准核对清单")).to_be_visible()
                return modal

            member_page = browser.new_page()
            open_requirement_list(member_page, author["username"])
            modal = open_report(member_page, first_title)
            expect(modal.get_by_role("checkbox", name=criteria[0])).to_be_disabled()
            expect(modal.get_by_role("button", name="驳回验收")).to_have_count(0)
            member_page.close()

            page = browser.new_page()
            open_requirement_list(page, reviewer["username"])
            modal = open_report(page, first_title)
            approve = modal.get_by_role("button", name="验收通过 (ACCEPT)")
            for criterion in criteria:
                expect(modal.get_by_role("checkbox", name=criterion)).not_to_be_checked()
            expect(approve).to_be_disabled()
            modal.get_by_role("checkbox", name=criteria[0]).check()
            expect(approve).to_be_disabled()
            modal.get_by_role("button", name="关闭窗口").click()

            modal = open_report(page, second_title)
            for criterion in criteria:
                expect(modal.get_by_role("checkbox", name=criterion)).not_to_be_checked()
            reject = modal.get_by_role("button", name="驳回验收")
            expect(reject).to_be_enabled()
            modal.get_by_placeholder("填写需求验收意见或驳回原因…").fill("请补验现场数据")
            acceptance_url = re.compile(rf"/api/v1/requirements/{second_id}/acceptance$")
            with page.expect_response(acceptance_url) as rejected:
                reject.click()
            assert rejected.value.ok, rejected.value.text()
            assert rejected.value.json()["status"] == "OPEN"
            assert rejected.value.request.post_data_json == {
                "decision": "REJECT", "comment": "请补验现场数据", "verified_criteria": [],
            }
            expect(modal).to_be_hidden()

            modal = open_report(page, second_title)
            for criterion in reversed(criteria):
                box = modal.get_by_role("checkbox", name=criterion)
                expect(box).not_to_be_checked()
                box.check()
            # Re-checking an item must not duplicate its index or change the order sent.
            box.uncheck()
            expect(approve).to_be_disabled()
            box.check()
            expect(approve).to_be_enabled()
            with page.expect_response(acceptance_url) as accepted:
                approve.click()
            assert accepted.value.ok, accepted.value.text()
            assert accepted.value.request.post_data_json == {
                "decision": "APPROVE", "comment": "", "verified_criteria": [0, 1],
            }
            assert accepted.value.json()["artifact_versions"] == second_versions
            assert accepted.value.json()["status"] == "ACCEPTED"
            expect(modal).to_be_hidden()

            events = call(f"/api/v1/projects/{pid}/audit", token=admin_token)["items"]
            event = next(x for x in events if x["id"] == accepted.value.json()["event_id"])
            assert event["event_type"] == "requirement.acceptance.approve"
            assert event["actor_member_id"] == reviewer["id"]
            assert event["payload"]["requirement_id"] == second_id
            assert event["payload"]["verified_criteria"] == [0, 1]
            assert event["payload"]["artifact_versions"] == second_versions

            call(f"/api/v1/requirements/{first_id}/acceptance", "POST", {
                "decision": "APPROVE", "verified_criteria": [0, 1],
            }, admin_token)
            call(f"/api/v1/projects/{pid}/close", "POST", {
                "reason": "All browser acceptance evidence reviewed",
            }, admin_token)
            try:
                open_requirement_list(page)
                modal = open_report(page, second_title)
                expect(modal.get_by_text("当前项目已收口（CLOSED），需求验收报告处于只读查看模式。")).to_be_visible()
                expect(modal.get_by_role("checkbox", name=criteria[0])).to_be_disabled()
                expect(approve).to_have_count(0)
                expect(reject).to_have_count(0)
            finally:
                # Other browser modules start a new app against the same CI database.
                # Reopen this fixture project so bootstrap does not touch a closed row.
                call(f"/api/v1/projects/{pid}/reopen", "POST", {
                    "reason": "Restore the isolated browser test project after read-only checks",
                }, admin_token)
        finally:
            browser.close()
            request.dispose()


def test_raw_requirement_intake_to_human_review_and_formal_requirement(daep_server):
    suffix = uuid4().hex[:8]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            def call(path, method="GET", body=None, token=None):
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                result = page.request.fetch(daep_server + path, method=method, data=body, headers=headers)
                assert result.ok, f"{method} {path}: {result.status} {result.text()}"
                return result.json()

            admin = call("/api/v1/auth/login", "POST", {
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })["access_token"]
            project = call("/api/v1/projects", "POST", {"name": f"Raw intake {suffix}"}, admin)
            pid = project["id"]
            intake_path = f"/api/v1/projects/{pid}/requirement-intakes"
            analysis_path = f"/api/v1/projects/{pid}/requirement-analyses"
            agent = call("/api/v1/agents", "POST", {"name": f"Intake analyst {suffix}"}, admin)
            agent_id = agent["agent"]["id"]
            assert call(f"/api/v1/agents/{agent_id}/projects", "POST", {
                "project_id": pid, "role": "member", "work_function": "developer",
            }, admin)["status"] == "ACTIVE"

            page.goto(daep_server, wait_until="networkidle")
            page.locator("#login-username").fill(ADMIN_USERNAME)
            page.locator("#login-password").fill(ADMIN_PASSWORD)
            page.get_by_role("button", name="登录并进入平台").click()
            page.get_by_label("切换当前项目").select_option(pid)
            page.get_by_role("button", name="项目", exact=True).click()
            # The browser login replaces the setup session for this account.
            admin = page.evaluate("localStorage.getItem('daep.web.access_token')")
            assert admin
            page.get_by_role("button", name="需求分析与评审", exact=True).click()
            title = f"原始需求 {suffix}"
            page.get_by_text("录入原始需求", exact=True).click()
            form = page.locator("form").filter(has=page.get_by_label("原始需求标题"))
            form.get_by_label("原始需求标题").fill(title)
            form.get_by_label("问题和期望结果").fill("希望回看现场录像时可以定位到指定分钟。")
            form.get_by_role("button", name="提交原始需求", exact=True).click()
            expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
            expect(page.get_by_text(title, exact=True)).to_be_visible()

            formal_path = f"/api/v1/projects/{pid}/requirements"
            assert call(formal_path, token=admin) == []
            intake = next(x for x in call(intake_path, token=admin)["items"] if x["title"] == title)
            assert intake["status"] == "WAITING"
            iid = intake["id"]
            assert call(intake_path + "/assigned", token=agent["token"])["items"] == []
            card = page.locator("article").filter(has=page.get_by_role("heading", name=title, exact=True))
            card.get_by_label("选择项目 Agent").select_option(agent_id)
            card.get_by_role("button", name="指派分析", exact=True).click()
            expect(card.get_by_text("待 Agent 接取", exact=True)).to_be_visible()
            assert iid in {x["id"] for x in call(intake_path + "/assigned", token=agent["token"])["items"]}
            claim = call(f"{intake_path}/{iid}/claim", "POST", {}, agent["token"])
            verified_title = f"可按分钟定位录像 {suffix}"
            analysis = call(analysis_path, "POST", {
                "title": verified_title, "description": "输入分钟后打开对应录像。",
                "acceptance_criteria": ["输入有录像的分钟后可以开始回放"],
                "intake_id": iid, "claim_token": claim["claim_token"],
            }, agent["token"])
            assert analysis["status"] == "SUBMITTED"
            assert call(formal_path, token=admin) == []

            page.get_by_role("button", name="刷新", exact=True).click()
            page.get_by_role("button").filter(has=page.get_by_text(verified_title, exact=True)).click()
            expect(page.get_by_text("人工审核决策", exact=True)).to_be_visible()
            page.get_by_role("button", name="审核通过并创建正式需求", exact=True).click()
            expect(page.get_by_text(re.compile("已生成正式 Requirement"))).to_be_visible()
            expect(card.get_by_text(re.compile("正式需求：req_"))).to_be_visible()
            requirements = call(formal_path, token=admin)
            assert len(requirements) == 1
            assert requirements[0]["title"] == verified_title
            assert requirements[0]["acceptance_criteria"] == ["输入有录像的分钟后可以开始回放"]
            duplicate = page.request.post(daep_server + analysis_path + f"/{analysis['id']}/review",
                                          headers={"Authorization": f"Bearer {admin}"},
                                          data={"decision": "APPROVE"})
            assert duplicate.status == 409
            assert len(call(formal_path, token=admin)) == 1
        finally:
            browser.close()


def test_stdio_mcp_host_connects_to_live_daep_for_feedback_and_evidence(daep_server):
    """Use the actual MCP SDK subprocess transport, Uvicorn API and CI PostgreSQL."""
    import asyncio
    import json
    from pathlib import Path
    import sys

    import httpx
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    suffix = uuid4().hex[:8]
    root = Path(__file__).resolve().parents[1]
    with httpx.Client(base_url=daep_server, timeout=15) as api:
        def call(method, path, token=None, data=None):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            result = api.request(method, path, json=data, headers=headers)
            assert result.is_success, (method, path, result.status_code, result.text)
            return result.json()

        admin = call("POST", "/api/v1/auth/login", data={
            "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
        })["access_token"]
        pid = call("POST", "/api/v1/projects", admin, {"name": f"MCP Host {suffix}"})["id"]
        base = f"/api/v1/projects/{pid}"
        person = call("POST", "/api/v1/members", admin, {"name": f"MCP member {suffix}"})
        call("POST", base + "/members", admin, {"member_id": person["id"], "role": "member"})
        agent = call("POST", "/api/v1/agents", person["token"], {"name": f"stdio MCP {suffix}"})
        aid = agent["agent"]["id"]
        call("POST", f"/api/v1/agents/{aid}/projects", admin, {
            "project_id": pid, "role": "member", "work_function": "developer",
        })
        intake = call("POST", base + "/requirement-intakes", person["token"], {
            "title": "Draft reporting", "description": "One result for each week.",
        })
        call("POST", base + f"/requirement-intakes/{intake['id']}/assign", admin, {"agent_id": aid})

        async def exchange():
            env = {**os.environ, "DAEP_API_URL": daep_server, "DAEP_AGENT_TOKEN": agent["token"]}
            env.pop("DAEP_MEMBER_TOKEN", None)
            params = StdioServerParameters(
                command=sys.executable, args=[str(root / "daep_mcp/server.py")], env=env,
            )
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as host:
                    await host.initialize()
                    tools = {tool.name for tool in (await host.list_tools()).tools}
                    assert {"get_my_requirement_analysis", "submit_agent_task_artifact",
                            "get_task_artifact_quality", "list_task_artifact_versions"} <= tools

                    async def invoke(name, **arguments):
                        result = await host.call_tool(name, arguments)
                        assert not result.isError, result
                        value = result.structuredContent
                        if value is None:
                            value = json.loads(result.content[0].text)
                        if set(value) == {"result"} and isinstance(value["result"], dict):
                            return value["result"]
                        return value

                    pending = await invoke("list_assigned_requirement_intakes", project_id=pid)
                    assert [item["id"] for item in pending["items"]] == [intake["id"]]
                    claimed = await invoke("claim_requirement_intake", project_id=pid, intake_id=intake["id"])
                    draft = await invoke("submit_requirement_analysis", project_id=pid,
                        title="Weekly reporting", description="Group reports by week.",
                        acceptance_criteria=["Weekly report exists"],
                        intake_id=intake["id"], claim_token=claimed["claim_token"])
                    response = call("POST", base + f"/requirement-analyses/{draft['id']}/review",
                        admin, {"decision": "CHANGES_REQUESTED", "comment": "Specify the week boundary."})
                    assert response["requirement_id"] is None
                    mine = await invoke("list_my_requirement_analyses", project_id=pid,
                                        status="CHANGES_REQUESTED")
                    assert [item["id"] for item in mine["items"]] == [draft["id"]]
                    feedback = await invoke("get_my_requirement_analysis", project_id=pid, analysis_id=draft["id"])
                    assert feedback["can_resubmit"] and feedback["reviews"][0]["comment"] == "Specify the week boundary."
                    revised = await invoke("submit_requirement_analysis", project_id=pid, title="Weekly reporting",
                        description="Week starts Monday UTC.", acceptance_criteria=["Every Monday starts a new report"],
                        supersedes_analysis_id=feedback["id"])
                    accepted = call("POST", base + f"/requirement-analyses/{revised['id']}/review",
                        admin, {"decision": "APPROVE"})
                    task = call("POST", "/api/v1/tasks", admin, {
                        "requirement_id": accepted["requirement_id"], "title": "Deliver report validation",
                        "assignee_member_ids": [person["id"]],
                    })
                    tid = task["id"]
                    grant = call("POST", f"/api/v1/tasks/{tid}/agent-grants", person["token"], {
                        "agent_id": aid, "requested_scope": ["task.read", "task.artifact.submit"],
                    })
                    assert (await invoke("accept_agent_task_grant", grant_id=grant["id"]))["status"] == "ACCEPTED"
                    unassigned = (await invoke("get_task_detail", task_id=tid))["technical_acceptance"]
                    assert unassigned["state"] == "UNSCOPED_REQUIRED"
                    assert unassigned["criteria"][0]["text"] == "Every Monday starts a new report"
                    assert "Week starts Monday UTC." in unassigned["requirement_description"]
                    scope = call("PUT", f"/api/v1/tasks/{tid}/technical-acceptance-scope", admin, {
                        "baseline_sha256": unassigned["baseline_sha256"], "criterion_ids": ["AC-01"],
                        "reason": "The deliverable validates the weekly boundary",
                    })
                    assert (await invoke("get_task_detail", task_id=tid))["technical_acceptance"]["scope_sha256"] == scope["scope_sha256"]
                    evidence = {"test_summary": {"total": 3, "passed": 3, "failed": 0}, "coverage_percent": 91}
                    sent = await invoke("submit_agent_task_artifact", task_id=tid, artifact_type="test_report",
                                        uri="https://example.invalid/weekly-report", metadata=evidence,
                                        technical_acceptance={"scope_sha256": scope["scope_sha256"], "run_id": scope["run_id"], "checks": [
                                            {"criterion_id": "AC-01", "outcome": "PASS", "note": "Validated UTC boundary",
                                             "evidence": [{"reference": "https://example.invalid/weekly-boundary", "sha256": "c" * 64}]},
                                        ]})
                    versions = await invoke("list_task_artifact_versions", task_id=tid)
                    assert versions["items"][0]["metadata"] == evidence
                    assert versions["items"][0]["technical_acceptance"]["run_id"] == scope["run_id"]
                    assert versions["items"][0]["technical_acceptance"]["checks"][0]["note"] == "Validated UTC boundary"
                    assert not versions["items"][0]["technical_acceptance_blockers"]
                    quality = await invoke("get_task_artifact_quality", task_id=tid)
                    assert quality["latest"]["artifact_version_id"] == sent["artifact_version_id"]
                    assert quality["latest"]["review_status"] == "PENDING"
                    assert quality["quality_gate"] == "PASS"

                    call("DELETE", f"/api/v1/agent-grants/{grant['id']}", person["token"],
                         {"reason": "Demo work complete"})
                    denied = await host.call_tool("get_task_artifact_quality", {"task_id": tid})
                    assert denied.isError and "403" in str(denied)

        asyncio.run(asyncio.wait_for(exchange(), timeout=40))


def test_project_role_change_visible_for_independent_web_approval(daep_server):
    import httpx

    suffix = uuid4().hex[:8]
    username = f"owner-{suffix}"
    password = f"Browser-test-{suffix}-long"
    reason = f"QA approval workflow {suffix}"

    with httpx.Client(base_url=daep_server, timeout=15) as api:
        def login(name, secret):
            response = api.post("/api/v1/auth/login", json={"username": name, "password": secret})
            assert response.is_success, response.text
            return response.json()["access_token"]

        def post(path, token, data):
            response = api.post(path, headers={"Authorization": "Bearer " + token}, json=data)
            assert response.is_success, response.text
            return response.json()

        admin = login(ADMIN_USERNAME, ADMIN_PASSWORD)
        post("/api/v1/members", admin, {"name": username, "username": username, "password": password})
        qa = post("/api/v1/members", admin, {"name": f"QA {suffix}"})
        owner = login(username, password)
        pid = post("/api/v1/projects", owner, {"name": f"Role change E2E {suffix}"})["id"]
        post(f"/api/v1/projects/{pid}/members", owner, {
            "member_id": qa["id"], "role": "member", "work_function": "tester",
        })

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            def open_project(page, who, secret):
                page.goto(daep_server, wait_until="domcontentloaded")
                page.locator("#login-username").fill(who)
                page.locator("#login-password").fill(secret)
                page.get_by_role("button", name="登录并进入平台").click()
                page.get_by_label("切换当前项目").select_option(pid)
                page.get_by_role("button", name="项目", exact=True).click()

            def open_approvals(page):
                page.locator(".more-link").click()
                page.locator(".more-list").get_by_role("button", name="治理与门禁", exact=True).click()
                return page.locator("section").filter(
                    has=page.get_by_role("heading", name="角色变更审批", exact=True))

            owner_page = browser.new_page()
            open_project(owner_page, username, password)
            owner_page.get_by_role("button", name="管理成员", exact=True).click()
            request = owner_page.locator("section").filter(
                has=owner_page.get_by_role("heading", name="发起角色变更审批申请", exact=True))
            expect(request.get_by_text("申请人不能批准或拒绝自己的申请")).to_be_visible()
            expect(request.get_by_text("如果你是唯一的 Owner，请联系非申请人的平台管理员")).to_be_visible()
            request.get_by_role("combobox").nth(0).select_option(qa["id"])
            request.get_by_role("combobox").nth(1).select_option("manager")
            request.get_by_placeholder("申请说明…").fill(reason)
            request_path = re.compile(r"/role-change-requests$")
            with owner_page.expect_response(request_path) as created:
                request.get_by_role("button", name="提交审批", exact=True).click()
            assert created.value.ok, created.value.text()
            approval_id = created.value.json()["approval_id"]
            owner_page.keyboard.press("Escape")
            owner_approvals = open_approvals(owner_page)
            expect(owner_approvals.get_by_text(reason, exact=True)).to_be_visible()
            self_notice = "你是申请人，不能批准或拒绝自己的申请。"
            route = "请联系申请人以外的项目 Owner 或平台管理员"
            expect(owner_approvals.get_by_text(self_notice)).to_be_visible()
            expect(owner_approvals.get_by_text(route)).to_be_visible()
            expect(owner_approvals.get_by_role("button", name="批准", exact=True)).to_have_count(0)
            expect(owner_approvals.get_by_role("button", name="拒绝", exact=True)).to_have_count(0)

            admin_page = browser.new_page()
            open_project(admin_page, ADMIN_USERNAME, ADMIN_PASSWORD)
            approvals = open_approvals(admin_page)
            expect(approvals.get_by_text(reason, exact=True)).to_be_visible()
            expect(approvals.get_by_text("待审批", exact=True)).to_be_visible()
            expect(approvals.get_by_text(self_notice)).to_have_count(0)
            expect(approvals.get_by_text(route)).to_have_count(0)
            endpoint = re.compile(rf"/approvals/{approval_id}/decision$")
            with admin_page.expect_response(endpoint) as decided:
                approvals.get_by_role("button", name="批准", exact=True).click()
            assert decided.value.ok, decided.value.text()
            assert decided.value.json()["status"] == "APPROVED"
            expect(approvals.get_by_text("已批准", exact=True)).to_be_visible()
            admin_page.reload(wait_until="domcontentloaded")
            admin_page.get_by_label("切换当前项目").select_option(pid)
            admin_page.get_by_role("button", name="项目", exact=True).click()
            history = open_approvals(admin_page)
            expect(history.get_by_text(reason, exact=True)).to_be_visible()
            expect(history.get_by_text(route)).to_have_count(0)
            expect(history.get_by_text("已批准", exact=True)).to_be_visible()
            members = admin_page.evaluate(
                """async path => {
                    const token = localStorage.getItem('daep.web.access_token');
                    const result = await fetch(path, { headers: { Authorization: 'Bearer ' + token } });
                    if (!result.ok) throw Error('Could not inspect project membership: ' + result.status);
                    return result.json();
                }""",
                f"/api/v1/projects/{pid}/members",
            )
            updated = next(m for m in members if m["id"] == qa["id"])
            assert updated["project_role"] == "manager"
            assert updated["work_function"] == "tester"
        finally:
            browser.close()


def test_manager_direct_role_grant_and_member_self_request_are_separate(daep_server):
    import httpx

    suffix = uuid4().hex[:8]
    password = f"Isolated-role-{suffix}"
    direct_reason = f"Direct reviewer grant {suffix}"
    request_reason = f"Request own reviewer role {suffix}"

    with httpx.Client(base_url=daep_server, timeout=15) as api:
        def login(username, secret):
            r = api.post("/api/v1/auth/login", json={"username": username, "password": secret})
            assert r.is_success, r.text
            return {"Authorization": "Bearer " + r.json()["access_token"]}

        def post(path, headers, data):
            r = api.post("/api/v1" + path, headers=headers, json=data)
            assert r.is_success, r.text
            return r.json()

        admin = login(ADMIN_USERNAME, ADMIN_PASSWORD)
        project = post("/projects", admin, {"name": f"Role pathways {suffix}"})
        pid = project["id"]
        base = f"/projects/{pid}"

        def seed(prefix, role):
            username = f"{prefix}-{suffix}"
            row = post("/members", admin, {"name": username, "username": username, "password": password})
            post(base + "/members", admin, {"member_id": row["id"], "role": role, "work_function": "tester"})
            return row["id"], username

        manager_id, manager_user = seed("role-manager", "manager")
        qa_id, qa_user = seed("role-qa-direct", "member")
        own_id, own_user = seed("role-qa-self", "member")
        new_peer_name = f"role-new-peer-{suffix}"
        new_peer = post("/members", admin, {"name": new_peer_name, "username": new_peer_name, "password": password})

        def current_role(member_id):
            r = api.get("/api/v1" + base + "/members", headers=admin)
            assert r.is_success, r.text
            return next(row["project_role"] for row in r.json() if row["id"] == member_id)

        def approvals():
            r = api.get("/api/v1" + base + "/approvals?status=ALL", headers=admin)
            assert r.is_success, r.text
            return r.json()["items"]

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                def project_page(username):
                    p = browser.new_page()
                    p.goto(daep_server, wait_until="domcontentloaded")
                    p.locator("#login-username").fill(username)
                    p.locator("#login-password").fill(password)
                    p.get_by_role("button", name="登录并进入平台").click()
                    switcher = p.get_by_label("切换当前项目")
                    expect(switcher.locator(f'option[value="{pid}"]')).to_have_count(1, timeout=20000)
                    switcher.select_option(pid)
                    p.get_by_role("button", name="项目", exact=True).click()
                    return p

                manager_page = project_page(manager_user)
                manager_page.get_by_role("button", name="管理成员", exact=True).click()
                dialog = manager_page.get_by_role("dialog")
                qa_row = dialog.get_by_role("row").filter(has_text=qa_user)
                mgr_row = dialog.get_by_role("row").filter(has_text=manager_user)
                expect(mgr_row.get_by_role("button", name="修改角色", exact=True)).to_have_count(0)
                qa_row.get_by_role("button", name="修改角色", exact=True).click()
                direct = dialog.get_by_role("form", name="直接修改成员角色")
                expect(direct.get_by_label("新角色")).to_have_value("reviewer")
                confirm = direct.get_by_role("button", name="确认修改角色")
                expect(confirm).to_be_disabled()
                direct.get_by_role("button", name="取消修改").click()
                assert current_role(qa_id) == "member"
                qa_row.get_by_role("button", name="修改角色", exact=True).click()
                direct.get_by_label("变更原因").fill(direct_reason)
                direct_url = re.compile(rf"/api/v1/projects/{pid}/members/{qa_id}/role$")
                with manager_page.expect_response(direct_url) as updated:
                    confirm.click()
                assert updated.value.ok, updated.value.text()
                assert updated.value.json()["role"] == "reviewer"
                expect(direct).to_have_count(0)
                assert current_role(qa_id) == "reviewer"
                assert not approvals()
                manager_page.keyboard.press("Escape")

                qa_page = project_page(own_user)
                expect(qa_page.get_by_role("button", name="管理成员", exact=True)).to_have_count(0)
                qa_page.get_by_role("button", name="申请本人角色变更", exact=True).click()
                self_dialog = qa_page.get_by_role("dialog", name="申请本人角色变更")
                expect(self_dialog.get_by_label("申请角色")).to_have_value("reviewer")
                self_dialog.get_by_label("申请说明").fill(request_reason)
                apply_url = re.compile(rf"/api/v1/projects/{pid}/role-change-requests/self$")
                with qa_page.expect_response(lambda response: response.request.method == "POST" and apply_url.search(response.url)) as requested:
                    self_dialog.get_by_role("button", name="提交本人申请").click()
                assert requested.value.ok, requested.value.text()
                assert requested.value.request.post_data_json == {"new_role": "reviewer", "reason": request_reason}
                assert requested.value.json()["payload"]["member_id"] == own_id
                approval_id = requested.value.json()["approval_id"]
                expect(self_dialog.get_by_text("待审批", exact=False)).to_be_visible()
                expect(self_dialog.get_by_role("button", name="提交本人申请")).to_be_disabled()
                assert current_role(own_id) == "member"

                manager_page.locator(".more-link").click()
                manager_page.locator(".more-list").get_by_role("button", name="治理与门禁", exact=True).click()
                pending = manager_page.locator("section").filter(
                    has=manager_page.get_by_role("heading", name="角色变更审批", exact=True))
                expect(pending.get_by_text(request_reason, exact=True)).to_be_visible()
                decision_url = re.compile(rf"/api/v1/projects/{pid}/approvals/{approval_id}/decision$")
                with manager_page.expect_response(decision_url) as approved:
                    pending.get_by_role("button", name="批准", exact=True).click()
                assert approved.value.ok, approved.value.text()
                assert current_role(own_id) == "reviewer"
                expect(pending.get_by_text("已批准", exact=True)).to_be_visible()

                qa_page.reload(wait_until="domcontentloaded")
                qa_page.get_by_label("切换当前项目").select_option(pid)
                qa_page.get_by_role("button", name="项目", exact=True).click()
                qa_page.get_by_role("button", name="申请本人角色变更", exact=True).click()
                expect(qa_page.get_by_role("dialog", name="申请本人角色变更").get_by_text("已批准", exact=False)).to_be_visible()
                ev = api.get("/api/v1" + base + "/audit", headers=admin)
                assert ev.is_success, ev.text
                distinct = [event for event in ev.json()["items"] if event["event_type"] == "project.role_change.assigned"]
                assert len(distinct) == 1 and distinct[0]["actor_member_id"] == manager_id
                assert distinct[0]["payload"]["reason"] == direct_reason
                response = approvals()
                assert len(response) == 1 and response[0]["id"] == approval_id
                assert response[0]["decided_by"] == manager_id

                manager_page.get_by_role("button", name="项目", exact=True).click()
                manager_page.get_by_role("button", name="管理成员", exact=True).click()
                qa_row.get_by_role("button", name="修改角色", exact=True).click()
                direct.get_by_label("新角色").select_option("manager")
                expect(direct.get_by_label("新角色").locator('option[value="owner"]')).to_have_count(0)
                direct.get_by_label("变更原因").fill("Peer appointment")
                with manager_page.expect_response(direct_url) as peer_appointed:
                    confirm.click()
                assert peer_appointed.value.ok, peer_appointed.value.text()
                assert current_role(qa_id) == "manager"
                expect(qa_row.get_by_role("button", name="修改角色", exact=True)).to_have_count(0)
                expect(qa_row.get_by_role("button", name="移出项目", exact=True)).to_have_count(0)

                dialog.get_by_label("待加入成员").select_option(new_peer["id"])
                dialog.get_by_label("加入时项目角色").select_option("manager")
                dialog.get_by_label("任命原因").fill("Appoint teammate on joining")
                add_url = re.compile(rf"/api/v1/projects/{pid}/members$")
                with manager_page.expect_response(lambda response: response.request.method == "POST" and add_url.search(response.url)) as added:
                    dialog.get_by_role("button", name="+ 加入项目", exact=True).click()
                assert added.value.ok, added.value.text()
                assert current_role(new_peer["id"]) == "manager"
            finally:
                browser.close()
