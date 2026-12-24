"""A published workflow phase is independent of Agent task progress."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
from pathlib import Path
import sys
import uuid

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for Workflow browser tests", allow_module_level=True)

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_published_task_drawer_opens_original_run_without_skipping_step(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            api_url = daep_server + "/api/v1"

            def call(method, endpoint, token=None, body=None):
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                response = page.request.fetch(api_url + endpoint, method=method, headers=headers, data=body)
                assert response.ok, (endpoint, response.text())
                return response.json()

            admin = call("POST", "/auth/login", body={
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })["access_token"]
            suffix = uuid.uuid4().hex[:8]
            pid = call("POST", "/projects", admin, {"name": f"Run context {suffix}"})["id"]
            base = f"/projects/{pid}"
            username, password = f"run-context-{suffix}", f"test-run-context-{suffix}"
            member = call("POST", "/members", admin, {
                "name": "Run context PM", "username": username, "password": password,
            })
            call("POST", base + "/members", admin, {"member_id": member["id"], "role": "manager"})
            pm = call("POST", "/auth/login", body={"username": username, "password": password})["access_token"]
            requirement = call("POST", "/requirements", admin, {"project_id": pid, "title": "Run context"})["id"]
            title, legacy_title = f"Published task {suffix}", f"Legacy task {suffix}"
            stages = [{"key": key, "name": label, "order": index + 1, "next_keys": next_keys,
                       "node_config": {"node_type": "MANUAL", "actor_member_ids": [member["id"]]}}
                      for index, (key, label, next_keys) in enumerate((
                          ("READY", "Locked intake", ["IN_PROGRESS"]),
                          ("IN_PROGRESS", "Locked execution", ["REVIEW"]),
                          ("REVIEW", "Locked review", []),
                      ))]
            version = call("POST", base + "/workflow-versions", admin, {"stages": stages})
            # A mutable project graph must not supply names or edges for this published Run.
            call("PUT", base + "/workflow", admin, {"enabled": True, "stages": [
                {**stage, "name": "Legacy " + stage["key"]} for stage in stages
            ]})
            task = call("POST", "/tasks", admin, {"requirement_id": requirement, "title": title,
                "workflow_version_id": version["id"], "assignee_member_ids": [member["id"]]})
            legacy = call("POST", "/tasks", admin, {"requirement_id": requirement, "title": legacy_title,
                "assignee_member_ids": [member["id"]]})
            assert call("GET", f"/tasks/{legacy['id']}", pm)["workflow_context"]["kind"] == "legacy"
            run = next(run for run in call("GET", base + "/workflow-runs", pm)["items"]
                       if run["task_id"] == task["id"])
            run_path = base + f"/workflow-runs/{run['id']}"
            before = call("GET", run_path + "/execution-center", pm)
            assert before["workflow_run"]["current_stage_key"] == "READY"
            assert [step["key"] if "key" in step else step["step_key"] for step in before["steps"]] == ["READY"]

            agent = call("POST", "/agents", pm, {"name": f"Run context agent {suffix}"})
            call("POST", f"/agents/{agent['agent']['id']}/projects", admin, {
                "project_id": pid, "role": "member", "work_function": "developer",
            })
            grant = call("POST", f"/tasks/{task['id']}/agent-grants", pm, {"agent_id": agent["agent"]["id"],
                "requested_scope": ["task.read", "task.progress.report"]})
            call("POST", f"/agent-grants/{grant['id']}/accept", agent["token"])
            audit = call("GET", f"/tasks/{task['id']}/work-timeline", pm)["items"]
            accepted_event = next(row for row in audit if row.get("event_type") == "agent.task_grant.accepted")
            assert accepted_event["payload"]["grant_id"] == grant["id"]

            async def report_progress():
                root = Path(__file__).resolve().parents[1]
                env = {**os.environ, "DAEP_API_URL": daep_server, "DAEP_AGENT_TOKEN": agent["token"]}
                env.pop("DAEP_MEMBER_TOKEN", None)
                params = StdioServerParameters(command=sys.executable, args=[str(root / "daep_mcp/server.py")], env=env)
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as host:
                        await host.initialize()
                        result = await host.call_tool("report_task_progress", {
                            "task_id": task["id"], "progress": 30, "note": "RUN_TAG: browser workflow context",
                        })
                        assert not result.isError, result
                        value = result.structuredContent or json.loads(result.content[0].text)
                        assert value.get("result", value)["progress"] == 30

            # Keep the SDK event loop separate from Playwright's sync driver.
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(lambda: asyncio.run(report_progress())).result(timeout=35)
            assert call("GET", f"/tasks/{task['id']}", pm)["progress"] == 30
            unchanged = call("GET", run_path + "/execution-center", pm)
            assert unchanged["workflow_run"]["current_stage_key"] == "READY"
            assert unchanged["timeline"] == before["timeline"]
            assert unchanged["steps"] == before["steps"]
            submitted = call("POST", f"/tasks/{task['id']}/artifacts", pm, {
                "artifact_type": "test_report", "uri": "https://example.invalid/manual-stage-timing",
            })
            assert submitted["review_status"] == "PENDING"

            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(pm) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(pid)
            page.locator(".agenda-row").filter(has_text=legacy_title).click()
            page.get_by_test_id("open-handoff-task").click()
            legacy_drawer = page.get_by_role("dialog", name=legacy_title)
            expect(legacy_drawer.get_by_role("button", name="流转阶段", exact=True)).to_be_visible()
            expect(legacy_drawer.get_by_role("option", name="[推荐下一步] Legacy IN_PROGRESS (IN_PROGRESS)", exact=True)).to_have_count(1)
            legacy_drawer.get_by_role("button", name="关闭窗口").click()
            expect(legacy_drawer).to_be_hidden()

            # An older or partial response must not be guessed to be legacy.
            legacy_url = api_url + f"/tasks/{legacy['id']}"
            def omit_context(route):
                response = route.fetch()
                data = response.json()
                del data["workflow_context"]
                route.fulfill(response=response, json=data)

            page.route(legacy_url, omit_context)
            page.locator(".agenda-row").filter(has_text=legacy_title).click()
            page.get_by_test_id("open-handoff-task").click()
            expect(legacy_drawer.get_by_text("暂无法确认此任务的工作流类型，阶段操作暂不可用。")).to_be_visible()
            expect(legacy_drawer.get_by_role("button", name="流转阶段", exact=True)).to_have_count(0)
            legacy_drawer.get_by_role("button", name="关闭窗口").click()
            expect(legacy_drawer).to_be_hidden()
            page.unroute(legacy_url, omit_context)

            # The same Task legitimately has both an execution duty and a pending artifact review.
            expect(page.get_by_label("制品版本审核队列").get_by_role("button").filter(has_text=title)).to_have_count(1)
            execution_row = page.locator('.agenda-row[data-reason="mine"]').filter(has_text=title)
            expect(execution_row).to_have_count(1)
            execution_row.click()

            page.get_by_test_id("open-handoff-task").click()
            drawer = page.get_by_role("dialog", name=title)
            entry = drawer.get_by_role("button", name="查看交付依据", exact=True)
            writes = []
            def capture_map_write(request):
                if "/api/v1/" in request.url and request.method not in {"GET", "HEAD", "OPTIONS"}:
                    writes.append((request.method, request.url))
            page.on("request", capture_map_write)
            with page.expect_response(lambda resp: resp.url == api_url + run_path + "/delivery-preflight") as preflight:
                entry.click()
            assert preflight.value.ok, preflight.value.text()
            record = preflight.value.json()
            assert record["execution"]["run_id"] == run["id"] and record["task"]["id"] == task["id"]
            assert record["requirement"]["id"] == requirement
            evidence = page.get_by_role("dialog", name="交付证据地图")
            expect(evidence.get_by_role("region", name="三轨交付依据")).to_be_visible()
            expect(evidence.get_by_text("只读事实", exact=True)).to_be_visible()
            expect(evidence.locator(".e-track h3")).to_have_text([re.compile("来源"), re.compile("执行"), re.compile("签收")])
            assert evidence.locator(".history").evaluate("(el)=>!el.open")
            assert evidence.locator(".e-tracks").evaluate("(el)=>getComputedStyle(el).backgroundImage.includes('radial-gradient')")
            expect(evidence.get_by_role("button", name="删除节点", exact=True)).to_have_count(0)
            expect(evidence.get_by_role("button", name="确认任务交付", exact=True)).to_have_count(0)
            expect(evidence.locator("[data-node=gate]")).to_have_attribute("data-tone", "alert")
            expect(evidence.locator("[data-node=gate]")).to_contain_text("已阻塞")
            expect(evidence.locator("[data-node=qa]")).to_contain_text("开放")
            run_card = evidence.locator("[data-node=run]")
            run_card.focus()
            run_card.press("Enter")
            expect(run_card).to_have_attribute("aria-pressed", "true")
            expect(evidence.locator("[data-node=gate]")).to_have_attribute("aria-pressed", "false")
            assert run_card.evaluate("""el => {
                const styles = getComputedStyle(el);
                const probe=document.createElement('span');probe.style.color='var(--e-blue)';el.append(probe);
                const blue=getComputedStyle(probe).color;probe.remove();
                return styles.outlineColor===blue && parseFloat(styles.outlineWidth)>=2;
            }""")
            expect(evidence.get_by_label("所选证据节点")).to_contain_text(run["id"])
            assert evidence.get_by_label("证据详情内容").evaluate("(el)=>getComputedStyle(el).overflowY==='auto'")
            expect(evidence.get_by_role("button", name="查看所选节点详情", exact=True)).to_be_hidden()
            page.set_viewport_size({"width":390,"height":844})
            assert evidence.locator(".evidence-paper").evaluate("(e) => e.scrollWidth <= e.clientWidth + 1")
            expect(evidence.locator("[data-node=qa]")).to_be_in_viewport()
            assert evidence.locator(".map-layout").evaluate("(el)=>getComputedStyle(el).gridTemplateColumns.split(' ').length===1")
            expect(evidence.get_by_text("窄屏详情在图下方。", exact=True)).to_be_visible()
            previous_hash = page.evaluate("location.hash")
            evidence.get_by_role("button", name="查看所选节点详情", exact=True).click()
            expect(evidence.get_by_label("所选证据节点")).to_be_focused()
            expect(evidence.get_by_label("所选证据节点")).to_contain_text(run["id"])
            assert page.evaluate("location.hash") == previous_hash
            evidence.get_by_role("button", name="收起地图，返回原事项").click()
            expect(entry).to_be_focused()
            expect(drawer).to_be_visible()
            assert not writes
            page.remove_listener("request", capture_map_write)
            page.set_viewport_size({"width":1280,"height":800})
            # Missing/unavailable server facts are not stale green (or stale red).
            preflight_url = api_url + run_path + "/delivery-preflight"
            page.route(preflight_url, lambda route: route.fulfill(status=503, json={"detail":"offline"}))
            entry.click()
            expect(evidence.get_by_role("alert")).to_contain_text("未能核实")
            expect(evidence.locator("[data-node=gate]")).to_contain_text("未核验")
            assert evidence.locator("[data-node=gate]").get_attribute("data-tone") is None
            expect(evidence.get_by_text("已阻塞",exact=True)).to_have_count(0)
            evidence.get_by_role("button", name="收起地图，返回原事项").click()
            page.unroute(preflight_url)
            box = drawer.get_by_role("region", name="发布版工作流运行")
            expect(drawer.get_by_text("任务汇报进度 30%", exact=True)).to_be_visible()
            expect(box.get_by_text("当前运行阶段：Locked intake（READY）", exact=True)).to_be_visible()
            expect(drawer.get_by_text("推荐下一步", exact=False)).to_have_count(0)
            expect(drawer.get_by_role("button", name="流转阶段", exact=True)).to_have_count(0)
            expect(drawer.get_by_role("button", name="审核通过 (DONE)", exact=True)).to_have_count(0)
            accepted_label = drawer.locator('[data-event-code="agent.task_grant.accepted"]')
            expect(accepted_label).to_have_text("Agent 已接受执行授权")
            expect(accepted_label).to_have_attribute("title", "agent.task_grant.accepted")
            with page.expect_response(lambda response: response.url == api_url + run_path + "/execution-center"
                                      and response.request.method == "GET") as loaded:
                box.get_by_role("button", name="前往此 Run 的执行中心").click()
            assert loaded.value.ok, loaded.value.text()
            assert loaded.value.json()["workflow_run"]["id"] == run["id"]
            expect(drawer).to_be_hidden()
            expect(page.get_by_text("本 Run 已有任务制品记录，但当前人工阶段尚未确认。", exact=False)).to_be_visible()
            page.get_by_role("button", name="确认开始人工阶段 · Locked intake", exact=True).click()
            page.get_by_role("button", name="确认完成人工阶段 · Locked intake", exact=True).click()
            expect(page.get_by_role("button", name="确认开始人工阶段 · Locked execution", exact=True)).to_be_visible()
            expect(page.locator(".eyeline").get_by_text(run["id"], exact=True)).to_be_visible()
            progressed = call("GET", run_path + "/execution-center", pm)
            assert progressed["workflow_run"]["current_stage_key"] == "IN_PROGRESS"
            assert any(row["kind"] == "RUN_EVENT" and row["title"] == "STEP_ACTIVATED"
                       for row in progressed["timeline"])
            assert progressed["workflow_run"]["id"] == run["id"]
            history = progressed["timeline"]
            artifact_index = next(i for i, item in enumerate(history)
                                  if item["kind"] == "TASK_ARTIFACT_SUBMITTED"
                                  and item["payload"]["artifact_version_id"] == submitted["artifact_version_id"])
            human_index = next(i for i, item in enumerate(history) if item["kind"] == "HUMAN_EXECUTION")
            assert artifact_index < human_index
            assert any(item["kind"] == "HUMAN_EXECUTION_COMPLETED" for item in history)
        finally:
            browser.close()
