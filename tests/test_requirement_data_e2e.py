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


def _assert_modal_item_fits(page, item, full_value, *, one_line_actions):
    """Measure the rendered content, not just Playwright's 'visible' flag on a clipped element."""
    original = page.viewport_size
    for width in (1440, 910, 390):
        page.set_viewport_size({"width": width, "height": 900})
        item.scroll_into_view_if_needed()
        expect(item.get_by_text(full_value, exact=True).first).to_be_visible()
        faults = item.evaluate("""(item, actions) => {
            const box = item.getBoundingClientRect();
            const parent = item.closest('ul').getBoundingClientRect();
            const dialog = item.closest('[role="dialog"]').getBoundingClientRect();
            const left = Math.max(box.left, parent.left, dialog.left, 0) - 1;
            const right = Math.min(box.right, parent.right, dialog.right, innerWidth) + 1;
            const faults = [];
            const check = (name, rect) => {
                if (rect.width && (rect.left < left || rect.right > right)) faults.push(name);
            };
            for (const el of item.querySelectorAll('button,select,dt,dd,span')) {
                check(el.tagName, el.getBoundingClientRect());
                if (el.tagName === 'SELECT') continue; // native popup options have no layout
                for (const node of el.childNodes) {
                    if (node.nodeType !== Node.TEXT_NODE || !node.textContent.trim()) continue;
                    const range = new Range();
                    range.selectNodeContents(node);
                    const rects = [...range.getClientRects()].filter(r => r.width);
                    rects.forEach(r => check(node.textContent.trim(), r));
                    if (actions.includes(node.textContent.trim()) && rects.length !== 1)
                        faults.push('wrapped action: ' + node.textContent.trim());
                }
            }
            return faults;
        }""", one_line_actions)
        assert not faults, (width, faults)
    if original:
        page.set_viewport_size(original)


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

            long_task_title = "ArtifactDigest" + "A" * 72

            def add_ready_requirement(title):
                requirement = call("/api/v1/requirements", "POST", {
                    "project_id": pid, "title": title, "acceptance_criteria": criteria,
                }, admin_token)
                rid = requirement["id"]
                task = call("/api/v1/tasks", "POST", {
                    "requirement_id": rid, "title": long_task_title,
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
            linked = modal.get_by_role("list", name="关联任务与交付证据").get_by_role("listitem")
            expect(linked.get_by_role("button", name=long_task_title)).to_be_visible()
            for value in ("状态", "交付物数", "最新审核"):
                expect(linked.get_by_text(value, exact=True)).to_be_visible()
            review_tag = linked.get_by_role("status").filter(has_text="已通过")
            expect(review_tag).to_have_text("已通过")
            expect(review_tag).to_have_attribute("title", "APPROVED")
            expect(linked.get_by_role("button", name="查看交付依据")).to_be_visible()
            _assert_modal_item_fits(member_page, linked, long_task_title, one_line_actions=["查看交付依据"])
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
            review_url = daep_server + analysis_path + f"/{analysis['id']}/review"
            with page.expect_response(lambda r: r.url == review_url and r.request.method == "POST") as conversion:
                page.get_by_role("button", name="审核通过并创建正式需求", exact=True).click()
            assert conversion.value.ok, conversion.value.text()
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

            # Continue the actual intake-converted requirement instead of seeding a look-alike.
            rid = requirements[0]["id"]
            converted = conversion.value.json()
            assert (converted["decision"], converted["analysis_id"], converted["requirement_id"]) == (
                "APPROVE", analysis["id"], rid)
            base = f"/api/v1/projects/{pid}"
            def person(prefix, role):
                user = call("/api/v1/members", "POST", {"name": prefix + suffix, "username": prefix + suffix,
                    "password": "Raw-browser-" + suffix}, admin)
                call(base + "/members", "POST", {"member_id": user["id"], "role": role}, admin)
                return user

            author = person("rawauthor", "member")
            tech = person("rawtech", "reviewer")
            qa = person("rawqa", "reviewer")
            assert len({u["id"] for u in (author, tech, qa)}) == 3
            stage = {"key": "DONE", "name": "人工核对", "order": 1,
                     "node_config": {"node_type": "MANUAL", "actor_member_ids": [tech["id"]]}}
            published = call(base + "/workflow-versions", "POST", {"stages": [stage]}, admin)
            task = call("/api/v1/tasks", "POST", {"requirement_id": rid, "title": "由原始需求交付 " + suffix,
                "workflow_version_id": published["id"], "assignee_member_ids": [author["id"]]}, admin)
            tid = task["id"]
            path = "/api/v1/tasks/" + tid
            scope = call(path, token=admin)["technical_acceptance"]
            call(path + "/technical-acceptance-scope", "PUT", {"baseline_sha256": scope["baseline_sha256"],
                "criterion_ids": [k["id"] for k in scope["criteria"]], "reason": "核对需求回放标准"}, admin)
            scope = call(path, token=admin)["technical_acceptance"]
            run = scope["run_id"]
            rpath = base + "/workflow-runs/" + run
            step = call(rpath + "/execution-center", token=tech["token"])["workflow_run"]["current_step_instance_id"]
            human = call(rpath + f"/steps/{step}/human-execution", "POST", {
                "actor_member_id": tech["id"], "idempotency_key": step}, tech["token"])["human_execution"]
            call(rpath + f"/human-executions/{human['id']}/complete", "POST", token=tech["token"])
            assert call(rpath + "/execution-center", token=admin)["workflow_run"]["status"] == "COMPLETED"
            assert call(path, token=admin)["status"] != "DONE"
            ids = [k["id"] for k in scope["criteria"] if k["applicable"]]
            assert len(ids) == 1
            from hashlib import sha256
            ref = "https://example.invalid/raw-lineage/" + suffix
            submitted = call(path + "/artifacts", "POST", {"artifact_type": "test_report", "uri": ref,
                "metadata": {"test_summary": {"total": 1, "passed": 1, "failed": 0}},
                "technical_acceptance": {"scope_sha256": scope["scope_sha256"], "run_id": run, "checks": [{
                    "criterion_id": ids[0], "outcome": "PASS", "note": "隔离测试生成的回放记录",
                    "evidence": [{"reference": ref, "sha256": sha256(ref.encode()).hexdigest()}]}]}}, author["token"])
            vid = submitted["artifact_version_id"]
            tech_event = call("/api/v1/artifact-versions/" + vid + "/review", "POST", {"decision": "APPROVE",
                "comment": "审核本任务制品", "technical_acceptance": {"scope_sha256": scope["scope_sha256"],
                "confirmed_criterion_ids": ids}}, tech["token"])["event_id"]
            signed = call(rpath + "/finalize-delivery", "POST", {"comment": "交付可验证成果"}, tech["token"])
            assert signed["task_id"] == tid and not signed["idempotent_replay"]

            qp = browser.new_page()
            qp.goto(daep_server)
            qp.locator("#login-username").fill(qa["username"])
            qp.locator("#login-password").fill("Raw-browser-" + suffix)
            qp.get_by_role("button", name="登录并进入平台").click()
            qp.get_by_label("切换当前项目").select_option(pid)
            qp.get_by_label("独立 QA 验收队列").get_by_role("button").filter(has_text=verified_title).click()
            qp.get_by_role("button", name="核对需求验收报告").click()
            dialog = qp.get_by_role("dialog", name=verified_title, exact=True)
            dialog.get_by_role("button", name="查看交付依据").click()
            graph = qp.get_by_role("dialog", name="交付证据地图")
            detail = graph.get_by_label("所选证据节点")
            for key, values in (("origin", [iid]), ("analysis", [analysis["id"], converted["review_id"]]),
                                ("requirement", [rid]), ("tech", [vid, run, tech_event, tech["id"]]),
                                ("artifact", [vid, run, signed["event_id"]])):
                graph.locator(f'[data-node="{key}"]').click()
                for value in values:
                    expect(detail).to_contain_text(value)
            graph.get_by_role("button", name="收起地图，返回原事项").click()
            dialog.get_by_role("checkbox", name=requirements[0]["acceptance_criteria"][0]).check()
            qa_url = daep_server + f"/api/v1/requirements/{rid}/acceptance"
            with qp.expect_response(lambda r: r.url == qa_url and r.request.method == "POST") as final:
                dialog.get_by_role("button", name="验收通过 (ACCEPT)").click()
            assert final.value.ok, final.value.text()
            decision = final.value.json()
            assert decision["status"] == "ACCEPTED"
            assert {(x["task_id"], x["artifact_version_id"]) for x in decision["artifact_versions"]} == {(tid, vid)}
            audit = {e["id"]: e["actor_member_id"] for e in call(base + "/audit", token=admin)["items"]}
            assert audit[tech_event] == audit[signed["event_id"]] == tech["id"]
            assert audit[decision["event_id"]] == qa["id"]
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
                    # A descriptive duty change neither grants unauthorized access
                    # nor invalidates the real, accepted Task Grant in this stdio session.
                    absent = await host.call_tool("get_task_detail", {"task_id": tid})
                    assert absent.isError and "403" in str(absent)
                    assert (await invoke("accept_agent_task_grant", grant_id=grant["id"]))["status"] == "ACCEPTED"
                    call("PATCH", base + f"/members/{person['id']}/function", admin, {"work_function": "product"})
                    another = call("POST", "/api/v1/tasks", admin, {
                        "requirement_id": accepted["requirement_id"], "title": "Unassigned restricted work"})
                    denied_other = await host.call_tool("get_task_detail", {"task_id": another["id"]})
                    assert denied_other.isError and "403" in str(denied_other)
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
                    call("PATCH", base + f"/members/{person['id']}/function", admin, {"work_function": "tester"})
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

                page.get_by_role("button", name="治理与门禁", exact=True).click()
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
        qa_id, qa_user = seed("m" + "a" * 80, "member")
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
                qa_row = dialog.get_by_role("list", name="当前项目成员").get_by_role("listitem").filter(has_text=qa_user)
                mgr_row = dialog.get_by_role("list", name="当前项目成员").get_by_role("listitem").filter(has_text=manager_user)
                expect(qa_row.get_by_role("button", name="移出项目", exact=True)).to_be_visible()
                expect(qa_row.get_by_role("combobox")).to_have_value("tester")
                _assert_modal_item_fits(manager_page, qa_row, qa_user, one_line_actions=["修改角色", "移出项目"])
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

                manager_page.get_by_role("button", name="治理与门禁", exact=True).click()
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


def test_published_delivery_two_rounds_keep_exact_qa_and_run_receipts(daep_server):
    """Live API + Chromium, independent reviewers; one explicitly injected stale GET tests fail-closed UX."""
    from urllib.parse import parse_qs, urlsplit

    marker = uuid4().hex[:10]
    criterion = "同一需求的真实公开运行证据"
    title = "连续两轮独立签收 " + marker
    with sync_playwright() as pw:
        request = pw.request.new_context(base_url=daep_server)
        browser = pw.chromium.launch()
        try:
            def api(method, path, token=None, data=None):
                response = request.fetch("/api/v1" + path, method=method, data=data,
                    headers={"Authorization": "Bearer " + token} if token else {})
                assert response.ok, (method, path, response.status, response.text())
                return response.json()

            admin = api("POST", "/auth/login", data={
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})["access_token"]
            pid = api("POST", "/projects", admin, {"name": title})["id"]
            base = f"/projects/{pid}"
            pw_secret = "browser-qa-fixture-" + marker
            def member(tag, role):
                who = api("POST", "/members", admin, {
                    "name": tag + marker, "username": tag + marker, "password": pw_secret})
                api("POST", base + "/members", admin, {"member_id": who["id"], "role": role})
                return who

            author, tech, qa = member("author", "member"), member("tech", "reviewer"), member("qa", "reviewer")
            assert len({m["id"] for m in (author, tech, qa)}) == 3
            rid = api("POST", "/requirements", admin, {
                "project_id": pid, "title": title, "acceptance_criteria": [criterion]})["id"]
            manual = {"node_type": "MANUAL", "actor_member_ids": [tech["id"]]}
            version = api("POST", base + "/workflow-versions", admin, {"stages": [
                {"key": "READY", "name": "核对输入", "order": 1, "next_keys": ["DONE"], "node_config": manual},
                {"key": "DONE", "name": "结束运行", "order": 2, "node_config": manual}]})
            task = api("POST", "/tasks", admin, {"requirement_id": rid, "title": "交付 " + marker,
                "workflow_version_id": version["id"], "assignee_member_ids": [author["id"]]})
            tid = task["id"]
            path = "/tasks/" + tid
            original = api("GET", path, admin)["technical_acceptance"]
            api("PUT", path + "/technical-acceptance-scope", admin, {
                "baseline_sha256": original["baseline_sha256"],
                "criterion_ids": [x["id"] for x in original["criteria"]], "reason": "唯一任务覆盖此标准"})
            qpath = base + "/qa-decisions/" + rid
            def run_url(run):
                return base + "/workflow-runs/" + run

            version_links = {}
            def sign(ordinal):
                scope = api("GET", path, admin)["technical_acceptance"]
                run = scope["run_id"]
                endpoint = run_url(run)
                for stage in ("READY", "DONE"):
                    sel = api("GET", endpoint + "/execution-center", tech["token"])["workflow_run"]
                    assert sel["current_stage_key"] == stage
                    step = sel["current_step_instance_id"]
                    human = api("POST", endpoint + f"/steps/{step}/human-execution", tech["token"],
                        {"actor_member_id": tech["id"], "idempotency_key": step})["human_execution"]
                    api("POST", endpoint + f"/human-executions/{human['id']}/complete", tech["token"])
                assert api("GET", path, admin)["status"] != "DONE"
                assert api("GET", endpoint + "/execution-center", tech["token"])["workflow_run"]["status"] == "COMPLETED"
                assert api("GET", qpath, qa["token"])["state"] != "PENDING"
                ids = [x["id"] for x in scope["criteria"] if x["applicable"]]
                ref = f"https://example.invalid/evidence/{marker}/{ordinal}"
                submitted = api("POST", path + "/artifacts", author["token"], {
                    "artifact_type": "test_report", "uri": ref,
                    "metadata": {"test_summary": {"total": 1, "passed": 1, "failed": 0}},
                    "technical_acceptance": {"scope_sha256": scope["scope_sha256"], "run_id": run,
                        "checks": [{"criterion_id": k, "outcome": "PASS", "note": "真实 API 合成样本",
                            "evidence": [{"reference": ref, "sha256": f"{ordinal:064x}"}]} for k in ids]}})
                vid = submitted["artifact_version_id"]
                reviewer_page = login(tech)
                try:
                    row = reviewer_page.get_by_label("制品版本审核队列").get_by_role("button").filter(has_text="交付 " + marker)
                    row.click()
                    version_link = reviewer_page.get_by_role("link", name="此制品版本的事项链接").get_attribute("href")
                    version_links[ordinal] = version_link
                    keys = parse_qs(version_link.split("?", 1)[1])
                    assert keys["version"] == [vid] and keys["task"] == [tid] and keys["run"] == [run]
                    reviewer_page.get_by_role("button", name="核对并办理此制品版本").click()
                    drawer = reviewer_page.get_by_role("dialog", name="交付 " + marker, exact=True)
                    expect(drawer.get_by_text("原事项：制品", exact=False)).to_contain_text(vid)
                    drawer.get_by_role("button", name="审核技术证据", exact=True).click()
                    tech_panel = drawer.get_by_label("制品技术证据详情")
                    expect(tech_panel).to_contain_text(run)
                    expect(tech_panel).to_contain_text(vid)
                    tech_panel.get_by_role("checkbox").check()
                    tech_panel.get_by_label("技术审核结论").fill("核对本运行及精确版本的真实来源")
                    if ordinal == 1:
                        # Only the precise pre-submit GET is a fixture: a stale Run reply must never send a review.
                        detail_url = daep_server + f"/api/v1/projects/{pid}/tasks/{tid}/artifact-decisions/{vid}"
                        review_url = daep_server + f"/api/v1/artifact-versions/{vid}/review"
                        writes = []
                        def count_review(req):
                            if req.url == review_url and req.method == "POST":
                                writes.append(req.url)
                        def stale_run(route):
                            actual = route.fetch()
                            assert actual.ok
                            route.fulfill(response=actual, json={**actual.json(), "run_id": "previous-run-fixture"})
                        reviewer_page.on("request", count_review)
                        reviewer_page.route(detail_url, stale_run)
                        tech_panel.get_by_role("button", name="确认技术审核通过").click()
                        expect(drawer.get_by_role("alert").filter(has_text="未提交审核")).to_be_visible()
                        assert not writes
                        reviewer_page.unroute(detail_url, stale_run)
                        reviewer_page.remove_listener("request", count_review)
                        reviewer_page.keyboard.press("Escape")
                        expect(drawer).to_be_hidden()
                        reviewer_page.get_by_role("button", name="核对并办理此制品版本").click()
                        drawer.get_by_role("button", name="审核技术证据", exact=True).click()
                        tech_panel.get_by_role("checkbox").check()
                        tech_panel.get_by_label("技术审核结论").fill("重新核实同一次运行及原版本")
                    with reviewer_page.expect_response(lambda r: r.url == daep_server + f"/api/v1/artifact-versions/{vid}/review" and r.request.method == "POST") as reviewed:
                        tech_panel.get_by_role("button", name="确认技术审核通过").click()
                    assert reviewed.value.ok, reviewed.value.text()
                    assert reviewed.value.request.post_data_json["review_context"] == {
                        "project_id": pid, "task_id": tid, "artifact_version_id": vid, "run_id": run,
                    }
                    reviewer_page.keyboard.press("Escape")
                    expect(drawer).to_be_hidden()
                    expect(row).to_have_count(0)
                    reviewer_page.goto(daep_server + "/" + version_link)
                    # A fragment-only URL may preserve the previous modal; a fresh load independently verifies it.
                    reviewer_page.reload()
                    expect(reviewer_page.get_by_text("原版本审核结果：已通过", exact=False)).to_be_visible()
                    expect(reviewer_page.get_by_role("button", name="核对并办理此制品版本")).to_have_count(0)
                finally:
                    reviewer_page.close()
                signed = api("POST", endpoint + "/finalize-delivery", tech["token"], {"comment": "正式任务签收"})
                assert signed["task_id"] == tid and not signed["idempotent_replay"]
                assert api("GET", qpath, qa["token"])["state"] == "PENDING"
                return run, vid, signed["event_id"]

            def login(person):
                pg = browser.new_page()
                pg.set_default_timeout(20000)
                pg.goto(daep_server)
                pg.locator("#login-username").fill(person["username"])
                pg.locator("#login-password").fill(pw_secret)
                with pg.expect_response(lambda r: r.url == daep_server + "/api/v1/auth/login"
                                        and r.request.method == "POST") as login_response:
                    pg.get_by_role("button", name="登录并进入平台").click()
                assert login_response.value.ok
                issued = login_response.value.json()
                assert issued["member_id"] == person["id"]
                person["token"] = issued["access_token"]
                pg.get_by_label("切换当前项目").select_option(pid)
                return pg

            run1, a1, s1 = sign(1)
            page = login(qa)
            # A trailing icon may disappear on narrow screens; the label must never disappear with it.
            original_viewport = page.viewport_size or {"width": 1280, "height": 720}
            queue_item = page.get_by_label("独立 QA 验收队列").get_by_role("button").filter(has_text=title)
            page.set_viewport_size({"width": 390, "height": 844})
            expect(queue_item.locator(".row-copy strong")).to_be_visible()
            expect(queue_item.locator(".material-symbols-outlined")).to_be_hidden()
            expect(page.get_by_role("button", name="原始需求录入与评审")).to_be_visible()
            page.set_viewport_size(original_viewport)
            expect(queue_item.locator(".material-symbols-outlined")).to_be_visible()
            search = page.get_by_role("searchbox", name="筛选待办")
            search.fill(marker)
            queue_item.click()
            page.get_by_role("link", name="当前需求验收链接").click()
            expect(page.get_by_role("button", name="返回原队列")).to_be_visible()
            page.go_back()
            expect(search).to_have_value(marker)
            expect(queue_item).to_be_focused()

            def check_map(run, version_id, signed_event, forbidden=None):
                graph = page.get_by_role("dialog", name="交付证据地图")
                graph.locator('[data-node="artifact"]').click()
                detail = graph.get_by_label("所选证据节点")
                for value in (version_id, signed_event, run):
                    expect(detail).to_contain_text(value)
                expect(graph.locator('[data-node="qa"]')).to_contain_text("当前需求 QA 验收")
                if forbidden:
                    expect(graph.locator('[data-node="gate"]')).to_contain_text("历史签收已记录（非当前门禁）")
                    assert graph.locator('[data-node="gate"]').get_attribute("data-tone") is None
                    expect(detail).not_to_contain_text(forbidden)
                else:
                    expect(graph.locator('[data-node="gate"]')).to_have_attribute("data-tone", "verified")
                expect(graph.locator('[data-node="origin"]')).to_contain_text("未关联分析")
                graph.locator('[data-node="tech"]').click()
                expect(detail).to_contain_text(tech["id"])
                expect(detail).to_contain_text(version_id)
                expect(detail).to_contain_text(run)
                if forbidden:
                    expect(detail).not_to_contain_text(forbidden)
                graph.get_by_role("button", name="收起地图，返回原事项").click()

            def decide(approve, run, version_id, signed_event):
                queue = page.get_by_label("独立 QA 验收队列")
                queue.get_by_role("button").filter(has_text=title).click()
                expect(page.get_by_text("等待起点未记录", exact=True)).to_be_visible()
                page.get_by_role("button", name="核对需求验收报告").click()
                modal = page.get_by_role("dialog", name=title, exact=True)
                modal.get_by_role("button", name="查看交付依据").click()
                check_map(run, version_id, signed_event)
                if approve:
                    modal.get_by_role("checkbox", name=criterion).check()
                modal.get_by_placeholder("填写需求验收意见或驳回原因…").fill("证据一致" if approve else "需要下一轮证据")
                endpoint = daep_server + f"/api/v1/requirements/{rid}/acceptance"
                with page.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as waiter:
                    modal.get_by_role("button", name="验收通过 (ACCEPT)" if approve else "驳回验收").click()
                response = waiter.value
                assert response.ok, response.text()
                out = response.json()
                assert out["decision"] == ("APPROVE" if approve else "REJECT")
                assert {(v["task_id"], v["artifact_version_id"]) for v in out["artifact_versions"]} == {(tid, version_id)}
                expect(modal).to_be_hidden()
                return out["event_id"]

            e1 = decide(False, run1, a1, s1)
            page.get_by_role("button", name="跟进", exact=True).click()
            page.get_by_label("独立 QA 验收队列").get_by_role("button").filter(has_text=title).click()
            old_link = page.get_by_role("link", name="本次验收回执链接").get_attribute("href")
            keys = parse_qs(old_link.split("?", 1)[1])
            assert keys["event"] == [e1] and keys["requirement"] == [rid] and keys["project"] == [pid]
            reopened = api("POST", run_url(run1) + "/restart", admin, {
                "reason": "独立 QA 驳回同一任务证据，需要新运行", "idempotency_key": "qa-rework-" + marker})
            reopened_task = api("GET", path, admin)
            assert (reopened_task["status"], reopened_task["progress"]) == ("READY", 0)
            run2, a2, s2 = sign(2)
            old_version_page = login(tech)
            try:
                old_version_page.goto(daep_server + "/" + version_links[1])
                original_result = old_version_page.locator(".handoff-detail")
                expect(original_result).to_contain_text(a1)
                expect(original_result).to_contain_text(run1)
                expect(original_result).to_contain_text("原版本审核结果：已通过")
                expect(original_result).not_to_contain_text(a2)
                expect(original_result.get_by_role("button", name="核对并办理此制品版本")).to_have_count(0)
            finally:
                old_version_page.close()
            assert reopened["parent_run_id"] == run1 and reopened["id"] == run2 != run1 and a2 != a1 and s1 != s2
            page.reload()
            page.get_by_label("切换当前项目").select_option(pid)
            page.get_by_role("button", name="待办", exact=True).click()
            e2 = decide(True, run2, a2, s2)
            assert e2 != e1 and api("GET", qpath, qa["token"])["decision"]["event_id"] == e2

            audited = {row["id"]: row for row in api("GET", base + "/audit", admin)["items"]}
            for receipt in (s1, s2):
                assert audited[receipt]["actor_member_id"] == tech["id"]
            for decision in (e1, e2):
                assert audited[decision]["actor_member_id"] == qa["id"]

            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            page.get_by_role("button", name="Workflow 执行中心").click()
            def old_run_list(r):
                url = urlsplit(r.url)
                return url.path == "/api/v1" + base + "/workflow-runs" and parse_qs(url.query).get("search") == [run1]
            with page.expect_response(old_run_list) as listing:
                page.get_by_label("搜索运行实例").fill(run1)
            assert listing.value.ok
            chosen_run = page.locator("button.entry").filter(has_text=task["title"])
            expect(chosen_run).to_have_count(1)
            chosen_run.click()
            page.get_by_role("button", name="查看本 Run 交付依据").click()
            check_map(run1, a1, s1, forbidden=a2)

            # Same live document, from a non-workbench view, without a refresh.
            page.evaluate("(fragment) => { location.hash = fragment }", old_link)
            expect(page.get_by_text(re.compile("原验收决定：驳回"))).to_be_visible()
            expect(page.get_by_role("button", name="核对需求验收报告")).to_have_count(0)
            assert api("GET", qpath + "?event_id=" + e1, qa["token"])["decision"]["decision"] == "REJECT"
            author_page = login(author)
            author_page.goto(daep_server + "/" + old_link)
            expect(author_page.get_by_text(re.compile("当前账号无法核实原事项"))).to_be_visible()
            expect(author_page.get_by_label("独立 QA 验收队列")).to_have_count(0)
            expect(author_page.get_by_role("button", name="核对需求验收报告")).to_have_count(0)
        finally:
            browser.close()
            request.dispose()


def test_member_work_function_is_identity_only_in_browser(daep_server):
    """The same member's changing label must not grant planning/review rights or erase actual assignments."""
    suffix = uuid4().hex[:8]
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            setup = browser.new_page()
            api = daep_server + "/api/v1"
            def call(method, route, token=None, body=None):
                response = setup.request.fetch(api + route, method=method, data=body,
                    headers={"Authorization": "Bearer " + token} if token else {})
                assert response.ok, response.text()
                return response.json()
            admin = call("POST", "/auth/login", body={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})["access_token"]
            pid = call("POST", "/projects", admin, {"name": "角色与职责 " + suffix})["id"]
            base = "/projects/" + pid
            secret = "identity-only-" + suffix
            def person(prefix, role, function):
                user = call("POST", "/members", admin, {"name": prefix + suffix, "username": prefix + suffix, "password": secret})
                call("POST", base + "/members", admin, {"member_id": user["id"], "role": role, "work_function": function})
                return user
            member = person("funcmember", "member", "product")
            auditor = person("funcreviewer", "reviewer", "developer")
            rid = call("POST", "/requirements", admin, {"project_id": pid, "title": "正式需求 " + suffix})["id"]
            title = "明确分派的任务 " + suffix
            tid = call("POST", "/tasks", admin, {"requirement_id": rid, "title": title, "assignee_member_ids": [member["id"]]})["id"]
            analysis_title = "本人提出的分析 " + suffix
            call("POST", base + "/requirement-analyses", member["token"], {"title": analysis_title, "description": "真实普通成员提交分析"})
            def login(user):
                page = browser.new_page()
                page.goto(daep_server)
                page.locator("#login-username").fill(user["username"])
                page.locator("#login-password").fill(secret)
                page.get_by_role("button", name="登录并进入平台").click()
                page.get_by_label("切换当前项目").select_option(pid)
                return page
            for function in ("product", "tester", "developer"):
                call("PATCH", base + "/members/" + member["id"] + "/function", admin, {"work_function": function})
                page = login(member)
                expect(page.locator('.agenda-row[data-reason="mine"]').filter(has_text=title)).to_have_count(1)
                expect(page.get_by_role("button", name="新建任务", exact=True)).to_have_count(0)
                expect(page.get_by_label("独立 QA 验收队列")).to_have_count(0)
                page.get_by_role("button", name="原始需求录入与评审", exact=True).click()
                expect(page.get_by_text("录入原始需求", exact=True)).to_be_visible()
                page.get_by_role("button").filter(has=page.get_by_text(analysis_title, exact=True)).click()
                expect(page.get_by_text("人工审核决策", exact=True)).to_have_count(0)
                page.close()
                task = call("GET", "/tasks/" + tid, admin)
                assert task["status"] == "READY" and {a["id"] for a in task["assignees"]} == {member["id"]}
            page = login(auditor)
            expect(page.get_by_role("button", name="新建任务", exact=True)).to_have_count(0)
            page.get_by_role("button", name="原始需求录入与评审", exact=True).click()
            page.get_by_role("button").filter(has=page.get_by_text(analysis_title, exact=True)).click()
            expect(page.get_by_text("人工审核决策", exact=True)).to_be_visible()
        finally:
            browser.close()


@pytest.mark.parametrize("stale_snapshot", [False, True], ids=["persisted-legacy", "already-repaired"])
def test_legacy_gate_repair_chooses_explicit_roles_and_preserves_conditions(daep_server, stale_snapshot):
    """Real browser+PG repair; separately inject stale GET to prove actual backend 409."""
    import json
    from app.core.database.connection import conn
    from app.core.database.context import _admin_ctx
    suffix = uuid4().hex[:8]
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            api = daep_server + "/api/v1"
            login = page.request.post(api + "/auth/login", data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})
            assert login.ok, login.text()
            token = login.json()["access_token"]
            headers = {"Authorization": "Bearer " + token}
            created = page.request.post(api + "/projects", headers=headers, data={"name": "门禁修复 " + suffix})
            assert created.ok, created.text()
            pid = created.json()["id"]
            gate_list = api + f"/projects/{pid}/gates"
            gate_key = "LEGACY_REPAIR_UI"
            gate = {"enabled": True, "required_roles": ["reviewer"], "applies_to": "DONE",
                    "required_evidence": False, "required_all_tasks_done": True}
            seed = page.request.put(gate_list + "/" + gate_key, headers=headers, data=gate)
            assert seed.ok, seed.text()
            old_gate = {**gate, "required_roles": ["product", "unknown"]}
            if not stale_snapshot:
                # This is an isolated test project, with one exact gate already created through API.
                # Persist only the obsolete roles to simulate history from the old version.
                reset = _admin_ctx.set(True)
                try:
                    with conn() as c:
                        row = c.execute("SELECT config FROM project_gates WHERE project_id=? AND gate_key=?",
                                        (pid, gate_key)).fetchone()
                        assert row and json.loads(row["config"]) == gate
                        updated = c.execute("UPDATE project_gates SET config=? WHERE project_id=? AND gate_key=?",
                                            (json.dumps(old_gate), pid, gate_key))
                        assert updated.rowcount == 1
                finally:
                    _admin_ctx.reset(reset)
                persisted = page.request.get(gate_list, headers=headers)
                assert persisted.ok
                assert persisted.json()["gates"][gate_key]["config"] == old_gate
            page.goto(daep_server)
            page.locator("#login-username").fill(ADMIN_USERNAME)
            page.locator("#login-password").fill(ADMIN_PASSWORD)
            page.get_by_role("button", name="登录并进入平台").click()
            fixture = {"legacy": True}
            def old_get(route):
                response = route.fetch()
                assert response.ok
                body = response.json()
                if fixture["legacy"]:
                    body["gates"][gate_key]["config"]["required_roles"] = ["product", "unknown"]
                route.fulfill(response=response, json=body)
            def concurrent_repair_response(route):
                # Fetch the actual backend response, then expose the current real config on recheck.
                response = route.fetch()
                fixture["legacy"] = False
                route.fulfill(response=response)
            if stale_snapshot:
                page.route(gate_list, old_get)
                page.route(gate_list + "/" + gate_key, concurrent_repair_response)
            page.get_by_label("切换当前项目").select_option(pid)
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="治理与门禁", exact=True).click()
            # The Workbench may already have loaded valid gates; entering governance rereads them.
            repair = page.get_by_role("button", name="修正门禁角色", exact=True)
            expect(repair).to_be_visible()
            expect(page.get_by_role("alert").filter(has_text="历史角色值无效")).to_contain_text("product")
            repair.click()
            save = page.get_by_role("button", name="保存门禁角色")
            expect(save).to_be_disabled()
            page.get_by_role("checkbox", name=re.compile(r"\(manager\)$")).check()
            with page.expect_response(lambda r: r.url == gate_list + "/" + gate_key and r.request.method == "PUT") as result:
                save.click()
            assert result.value.request.post_data_json == {**gate, "required_roles": ["manager"], "repair_legacy_roles": True,
                "expected_legacy_config": old_gate}
            if stale_snapshot:
                assert result.value.status == 409, result.value.text()
                assert result.value.json()["detail"]["code"] == "LEGACY_GATE_REPAIR_REQUIRED"
                expect(page.get_by_text("门禁配置已变化，未覆盖原设置。请重新核对后修正。", exact=True)).to_be_visible()
                expected = gate
            else:
                assert result.value.ok, result.value.text()
                expected = {**gate, "required_roles": ["manager"]}
                assert result.value.json()["config"] == expected
                expect(page.get_by_text("门禁角色已修正，其他规则保留", exact=True)).to_be_visible()
            expect(repair).to_have_count(0)
            browser_token = page.evaluate("localStorage.getItem('daep.web.access_token')")
            reread = page.request.get(gate_list, headers={"Authorization": "Bearer " + browser_token})
            assert reread.ok, reread.text()
            assert reread.json()["gates"][gate_key]["config"] == expected
            assert not reread.json()["gates"][gate_key]["configuration_requires_review"]
        finally:
            browser.close()
