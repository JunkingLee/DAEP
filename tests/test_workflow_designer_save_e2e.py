"""Regression for saving and reopening the project workflow designer."""
import json
import os
import re
import uuid

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for Workflow browser tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_workflow_designer_saves_optional_and_named_approvals(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            base_url = daep_server + "/api/v1"

            def call(method, endpoint, token=None, body=None):
                headers = {"Authorization": "Bearer " + token} if token else {}
                response = page.request.fetch(base_url + endpoint, method=method, headers=headers, data=body)
                assert response.ok, response.text()
                return response.json()

            admin = call("POST", "/auth/login", body={
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })["access_token"]
            suffix = uuid.uuid4().hex[:8]
            project = call("POST", "/projects", admin, {"name": f"Workflow save {suffix}"})["id"]
            base = f"/projects/{project}"
            username = f"wf-save-pm-{suffix}"
            password = f"workflow-browser-{suffix}"
            manager = call("POST", "/members", admin, {
                "name": "Workflow project manager", "username": username, "password": password,
            })
            reviewer = call("POST", "/members", admin, {"name": "Workflow designated reviewer"})
            for member, role in ((manager, "manager"), (reviewer, "reviewer")):
                call("POST", base + "/members", admin, {"member_id": member["id"], "role": role})
            token = call("POST", "/auth/login", body={"username": username, "password": password})["access_token"]
            stages = [
                {"key": "READY", "name": "Ready to start", "order": 1, "approval_member_id": reviewer["id"],
                 "next_keys": ["IN_PROGRESS", "REVIEW"], "node_config": {
                     "node_type": "MANUAL", "actor_member_ids": [manager["id"]],
                 }},
                {"key": "IN_PROGRESS", "name": "Work in progress", "order": 2, "approval_member_id": reviewer["id"],
                 "next_keys": ["REVIEW"], "node_config": {"node_type": "MANUAL"}},
                {"key": "REVIEW", "name": "Review check", "order": 3, "next_keys": ["DONE"],
                 "node_config": {"node_type": "MANUAL"}},
                {"key": "DONE", "name": "Finished", "order": 4, "node_config": {"node_type": "SYSTEM"}},
            ]
            call("PUT", base + "/workflow", admin, {"enabled": True, "stages": stages})
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(project)
            page.get_by_role("button", name="项目", exact=True).click()

            page.get_by_role("button", name="治理与门禁").click()

            launch = page.get_by_role("button", name="打开画布拖拽编排器")
            dialog = page.get_by_role("dialog", name="项目工作流可视化编排器")
            mode = dialog.get_by_role("combobox", name="审批方式", exact=True)
            approver = dialog.get_by_role("combobox", name="指定审批人", exact=True)
            stage_list = dialog.get_by_text("节点序列 (4)", exact=True).locator("xpath=following-sibling::div[1]")
            save = dialog.get_by_role("button", name="保存并应用工作流")
            save_url = base_url + base + "/workflow"
            writes = []
            page.on("request", lambda request: writes.append(request)
                    if request.method == "PUT" and request.url == save_url else None)

            def traditional():
                dialog.get_by_role("button", name="流转与验收", exact=True).click()
                dialog.get_by_text("兼容旧流程 · 传统阶段审批", exact=True).click()
            launch.click()
            expect(dialog.get_by_role("heading", name="谁来做")).to_be_visible()
            expect(mode).to_have_count(0)
            traditional()
            # The first node is selected in the canvas on open; remove its extra edge.
            expect(dialog.get_by_role("heading", name=re.compile("正在编辑：READY"))).to_be_visible()
            expect(mode.locator('option[value="reviewer"]')).to_contain_text("1 人")
            expect(mode.locator('option[value="manager"]')).to_contain_text("1 人")
            expect(mode).to_have_value("member")
            expect(approver).to_have_value(reviewer["id"])
            mode.select_option("reviewer")
            expect(approver).to_be_disabled()
            review_edge = dialog.get_by_role("button", name="移除普通出口 REVIEW", exact=True)
            expect(review_edge).to_be_visible()
            review_edge.click()
            expect(dialog.get_by_text("有未保存修改", exact=True)).to_be_visible()

            # Use the same designer's list to select subsequent nodes deterministically.
            dialog.get_by_role("button", name="列表排序视图").click()
            stage_list.get_by_text("Work in progress", exact=True).click()
            traditional()
            expect(mode).to_have_value("member")
            mode.select_option("none")
            expect(approver).to_be_disabled()
            stage_list.get_by_text("Review check", exact=True).click()
            traditional()
            mode.select_option("member")
            expect(approver).to_be_enabled()
            expect(approver).to_have_value("")
            save.click()
            expect(dialog.get_by_role("alert").get_by_text("节点「Review check」请选择指定审批人", exact=True)).to_be_visible()
            # Keep the single actionable error in the inspector, not in a second
            # floating notification that overlaps the editor's save controls.
            expect(page.locator(".app-toast").filter(has_text="节点「Review check」请选择指定审批人")).to_have_count(0)
            expect(mode).to_have_attribute("aria-invalid", "true")
            expect(dialog).to_be_visible()
            assert not writes

            approver.select_option(reviewer["id"])
            save.scroll_into_view_if_needed()
            assert save.evaluate("""el => {
                const b = el.getBoundingClientRect();
                const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
                return hit && (hit === el || el.contains(hit));
            }"""), "the visible save control must receive the actual pointer hit after validation"
            held_refresh = []
            def delay_refresh(route):
                if route.request.method == "GET":
                    # Keep the real subsequent GET pending while immediately reopening from the PUT receipt.
                    held_refresh.append(route)
                else:
                    route.continue_()
            page.route(save_url, delay_refresh)
            with page.expect_response(lambda response: response.url == save_url
                                      and response.request.method == "PUT") as saved:
                save.click()
            assert saved.value.ok, saved.value.text()
            assert len(writes) == 1
            sent = {stage["key"]: stage for stage in writes[0].post_data_json["stages"]}
            assert sent["READY"]["next_keys"] == ["IN_PROGRESS"]
            assert sent["READY"]["approval_role"] == "reviewer" and sent["READY"]["approval_member_id"] is None
            assert sent["IN_PROGRESS"]["approval_role"] == "none" and sent["IN_PROGRESS"]["approval_member_id"] is None
            assert sent["REVIEW"]["approval_role"] == "none" and sent["REVIEW"]["approval_member_id"] == reviewer["id"]
            returned = {stage["key"]: stage for stage in saved.value.json()["config"]["stages"]}
            assert returned["READY"]["node_config"]["actor_member_ids"] == [manager["id"]]

            expect(dialog).to_be_hidden()
            expect(page.get_by_text("项目工作流节点与流转规则已更新", exact=True)).to_be_visible()
            launch.click()
            traditional()
            expect(mode).to_have_value("reviewer")
            # Reopen and inspect persisted approval/ordinary edge before the refresh GET can settle.
            assert held_refresh
            expect(review_edge).to_have_count(0)
            for route in held_refresh:
                route.continue_()
            page.unroute(save_url, delay_refresh)
            expect(dialog.get_by_role("button", name="移除普通出口 IN_PROGRESS", exact=True)).to_be_visible()
            expect(dialog.get_by_label("添加普通出口").locator('option[value="REVIEW"]')).to_have_count(1)
            dialog.get_by_role("button", name="列表排序视图").click()
            stage_list.get_by_text("Work in progress", exact=True).click()
            traditional()
            expect(mode).to_have_value("none")
            expect(approver).to_be_disabled()
            stage_list.get_by_text("Review check", exact=True).click()
            traditional()
            expect(mode).to_have_value("member")
            expect(approver).to_have_value(reviewer["id"])
        finally:
            browser.close()


def test_designer_publish_gate_paths_and_readonly_are_real(daep_server):
    """Real API + Chromium: separate mutable config, immutable publication and gate branches."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            api = daep_server + "/api/v1"
            def call(method, path, token=None, body=None):
                response = page.request.fetch(api + path, method=method, data=body,
                    headers={"Authorization": "Bearer " + token} if token else {})
                assert response.ok, response.text()
                return response.json()
            token = call("POST", "/auth/login", body={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})["access_token"]
            slug = uuid.uuid4().hex[:8]
            pid = call("POST", "/projects", token, {"name": "Designer gate " + slug})["id"]
            base = "/projects/" + pid
            actor = call("POST", "/members", token, {"name": "Gate operator " + slug})
            other = call("POST", "/members", token, {"name": "Gate approver " + slug})
            for member in (actor, other):
                call("POST", base + "/members", token, {"member_id": member["id"], "role": "member", "work_function": "product"})
            workflow = {"enabled": True, "stages": [
                {"key": "READY", "name": "Prepare", "order": 1, "next_keys": ["REVIEW"], "run_status": "ACTIVE",
                 "node_config": {"node_type": "MANUAL", "actor_member_ids": [actor["id"],other["id"]]}},
                {"key": "REVIEW", "name": "Review", "order": 2, "next_keys": ["VERIFY"],
                 "approval_member_id": other["id"], "node_config": {"node_type": "MANUAL", "actor_member_ids": [other["id"]]}},
                {"key": "VERIFY", "name": "Verify", "order": 3, "next_keys": ["PACKAGE"], "node_config": {"node_type": "SYSTEM"}},
                {"key": "PACKAGE", "name": "Package", "order": 4, "next_keys": ["CONFIRM"], "node_config": {"node_type": "SYSTEM"}},
                {"key": "CONFIRM", "name": "Confirm", "order": 5, "next_keys": ["DONE"], "node_config": {"node_type": "SYSTEM"}},
                {"key": "DONE", "name": "Finish", "order": 6, "node_config": {"node_type": "SYSTEM"}}]}
            saved = call("PUT", base + "/workflow", token, workflow)["config"]
            initial = call("POST", base + "/workflow-versions", token, workflow)
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server)
            page.get_by_label("切换当前项目").select_option(pid)
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="治理与门禁", exact=True).click()
            launch = page.get_by_role("button", name="打开画布拖拽编排器")
            held_versions = []
            versions_url = api + base + "/workflow-versions"
            def hold_initial_versions(route):
                if route.request.method == "GET" and not held_versions:
                    stale = route.fetch()
                    assert stale.ok
                    held_versions.append((route, stale))
                else:
                    route.continue_()
            page.route(versions_url, hold_initial_versions)
            launch.click()
            designer = page.get_by_role("dialog", name="项目工作流可视化编排器")
            expect(designer.get_by_role("heading", name="谁来做")).to_be_visible()
            expect(designer.get_by_text("正在读取已发布版本…", exact=True)).to_be_visible()
            assert designer.locator(".wide-shell").evaluate("(el)=>el.getBoundingClientRect().width") > 1350
            viewport = designer.locator(".wf-main .overflow-auto")
            names = ("Prepare", "Review", "Verify", "Package", "Confirm", "Finish")
            for name in names:
                expect(designer.get_by_role("button", name="节点 " + name, exact=True)).to_be_visible()
            page.evaluate("async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); }")
            # Take one coherent browser layout sample (individual async bounding_box calls
            # may straddle a font/layout shift). Exact inline coordinates verify the grid.
            sample = viewport.evaluate("""(el,names) => {
                const rect = n => {const r=n.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}};
                const cards = names.map(name => {
                    const n=el.querySelector('[aria-label="节点 '+name+'"]');
                    return {box:rect(n),left:parseFloat(n.style.left),top:parseFloat(n.style.top)};
                });
                return {bounds:rect(el),cards};
            }""", names)
            bounds = sample["bounds"]
            cards = sample["cards"]
            for card in cards:
                box = card["box"]
                assert box["x"] >= bounds["x"] and box["y"] >= bounds["y"]
                assert box["x"] + box["width"] <= bounds["x"] + bounds["width"] + 1
                assert box["y"] + box["height"] <= bounds["y"] + bounds["height"] + 1
            assert [(c["left"],c["top"]) for c in cards] == [(48,56),(300,56),(552,56),(48,240),(300,240),(552,240)]
            boxes = [card["box"] for card in cards]
            assert max(b["y"] for b in boxes[:3])-min(b["y"] for b in boxes[:3]) <= 1
            assert max(b["y"] for b in boxes[3:])-min(b["y"] for b in boxes[3:]) <= 1
            assert min(b["y"] for b in boxes[3:])-max(b["y"] for b in boxes[:3]) >= 100
            assert all(abs(boxes[i]["x"]-boxes[i+3]["x"]) <= 1 for i in range(3))
            designer.get_by_role("button", name="同步看板列序", exact=True).click()
            keys = designer.get_by_label("人工执行人").evaluate("(e)=>Array.from(e.selectedOptions).map(o=>o.value)")
            assert set(keys) == {actor["id"], other["id"]}
            designer.get_by_role("button", name=re.compile("怎样算完成")).click()
            expect(designer.get_by_role("region", name="实际完成依据")).to_be_focused()
            designer.get_by_role("button", name="基础", exact=True).click()
            designer.get_by_role("button", name=re.compile("完成后去哪")).click()
            expect(designer.get_by_role("region", name="普通流转")).to_be_focused()
            expect(designer.get_by_role("combobox", name="审批方式")).to_have_count(0)
            designer.get_by_label("发布版 · 执行后审批门禁").check()
            designer.get_by_label("门禁审批人").select_option([other["id"]])
            designer.get_by_label("门禁通过后进入").select_option("REVIEW")
            publish = designer.get_by_role("button", name="发布版本", exact=True)
            writes = []
            page.on("request", lambda req: writes.append(req) if req.method == "POST" and req.url == api + base + "/workflow-versions" else None)
            publish.click()
            expect(designer.get_by_role("alert")).to_contain_text("补齐执行后审批人")
            assert not writes
            designer.get_by_label("门禁驳回后返工").select_option("READY")
            expect(designer.get_by_role("button", name=re.compile(r"READY 到 REVIEW.*门禁通过"))).to_be_visible()
            with page.expect_response(lambda r: r.request.method == "POST" and r.url == api + base + "/workflow-versions") as result:
                publish.click()
            assert result.value.ok, result.value.text()
            newest = result.value.json()
            assert newest["version_number"] > initial["version_number"]
            version_select = designer.get_by_label("已发布版本")
            expect(version_select).to_have_value(newest["id"])
            expect(version_select).to_be_enabled()
            assert len(held_versions) == 1
            route, stale = held_versions[0]
            assert [x["id"] for x in stale.json()["items"]] == [initial["id"]]
            with page.expect_response(lambda response: response.url == versions_url and response.request.method == "GET") as late:
                route.fulfill(response=stale)
            assert late.value.ok and late.value.finished() is None
            assert [x["id"] for x in late.value.json()["items"]] == [initial["id"]]
            # Ensure the delivered old body and its UI update have had an opportunity to run.
            page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
            page.unroute(versions_url, hold_initial_versions)
            expect(version_select).to_have_value(newest["id"])
            expect(version_select.locator(f'option[value="{newest["id"]}"]')).to_have_count(1)
            assert [s["key"] for s in newest["stages"]] == ["READY","REVIEW","VERIFY","PACKAGE","CONFIRM","DONE"]
            first = newest["stages"][0]
            assert first["run_status"] == "ACTIVE" and first["next_keys"] == ["REVIEW"]
            assert first["node_config"]["gate"] == {"enabled": True, "key": "READY", "approver_member_ids": [other["id"]],
                "approved_next_key": "REVIEW", "rejected_next_key": "READY"}
            assert newest["stages"][1]["approval_member_id"] == other["id"]
            assert call("GET", base + "/workflow", token)["config"] == saved
            versions = call("GET", base + "/workflow-versions", token)["items"]
            assert next(x for x in versions if x["id"] == initial["id"])["stages"] == initial["stages"]
            page.once("dialog", lambda warning: warning.accept())
            designer.get_by_role("button", name="关闭窗口").click()
            expect(designer).to_be_hidden()
            call("POST", base + "/close", token, {"reason": "isolated designer fixture"})
            try:
                page.reload()
                page.get_by_label("切换当前项目").select_option(pid)
                page.get_by_role("button", name="项目", exact=True).click()
                page.get_by_role("button", name="治理与门禁", exact=True).click()
                page.get_by_role("button", name="查看工作流配置（只读）", exact=True).click()
                expect(designer.get_by_label("人工执行人")).to_be_disabled()
                expect(designer.get_by_role("button", name="发布版本", exact=True)).to_have_count(0)
                expect(designer.get_by_role("button", name="保存并应用工作流", exact=True)).to_have_count(0)
                expect(designer.get_by_role("button", name="流转与验收", exact=True)).to_be_enabled()
            finally:
                call("POST", base + "/reopen", token, {"reason": "fixture cleanup"})
        finally:
            browser.close()


def test_designer_project_context_does_not_retarget_draft_or_late_publish(daep_server):
    """Actual Chromium project switch while an A publish response is delayed; B is never mutated."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            api = daep_server + "/api/v1"
            def call(method, path, token=None, body=None):
                response = page.request.fetch(api + path, method=method, data=body,
                    headers={"Authorization": "Bearer " + token} if token else {})
                assert response.ok, response.text()
                return response.json()
            token = call("POST", "/auth/login", body={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})["access_token"]
            slug = uuid.uuid4().hex[:8]
            aa = call("POST", "/projects", token, {"name": "A " + slug})["id"]
            bb = call("POST", "/projects", token, {"name": "B " + slug})["id"]
            for pid, prefix in ((aa, "A"), (bb, "B")):
                call("PUT", f"/projects/{pid}/workflow", token, {"enabled": True, "stages": [
                    {"key": "READY", "name": prefix+" ready", "order": 1, "next_keys": ["REVIEW"], "node_config": {"node_type": "SYSTEM"}},
                    {"key": "REVIEW", "name": prefix+" review", "order": 2, "node_config": {"node_type": "SYSTEM"}}]})
            b_before = call("GET", f"/projects/{bb}/workflow", token)
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server)
            switcher = page.get_by_label("切换当前项目")
            switcher.select_option(aa)
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="治理与门禁", exact=True).click()
            launch = page.get_by_role("button", name="打开画布拖拽编排器")
            designer = page.get_by_role("dialog", name="项目工作流可视化编排器")
            launch.click()
            expect(designer.get_by_role("heading", name=re.compile("A ready"))).to_be_visible()
            requests = []
            page.on("request", lambda req: requests.append(req.url) if req.method in ("PUT", "POST") and "/workflow" in req.url else None)
            # Project change is the same real HTML selector event. Drive it from script to simulate
            # navigation concurrent with an open modal, whose overlay intentionally blocks clicks.
            def switch_to(pid):
                switcher.evaluate("(e,pid)=>{ e.value=pid; e.dispatchEvent(new Event('change',{bubbles:true})); }", pid)
            switch_to(bb)
            expect(designer).to_be_hidden()
            assert not requests
            switcher.select_option(aa)
            launch.click()
            expect(designer.get_by_role("heading", name=re.compile("A ready"))).to_be_visible()
            held = []
            publish_url = api + f"/projects/{aa}/workflow-versions"
            def hold(route):
                response = route.fetch()
                assert response.ok
                held.append((route,response))
            page.route(publish_url, hold)
            with page.expect_request(lambda req: req.url==publish_url and req.method=="POST"):
                designer.get_by_role("button", name="发布版本", exact=True).click()
            page.wait_for_function("()=>document.querySelector('.wf-editor-foot') !== null")
            switch_to(bb)
            expect(designer).to_be_hidden()
            launch.click()
            expect(designer.get_by_role("heading", name=re.compile("B ready"))).to_be_visible()
            assert len(held)==1
            route,response=held.pop()
            route.fulfill(response=response)
            expect(designer.get_by_role("heading", name=re.compile("B ready"))).to_be_visible()
            expect(designer.get_by_role("button", name="发布版本", exact=True)).to_be_enabled()
            assert requests == [publish_url]
            actual_a = call("GET", f"/projects/{aa}/workflow-versions", token)["items"]
            assert len(actual_a) == 1 and actual_a[0]["id"] == response.json()["id"]
            assert call("GET", f"/projects/{bb}/workflow", token) == b_before
            assert call("GET", f"/projects/{bb}/workflow-versions", token)["items"] == []
        finally:
            browser.close()
