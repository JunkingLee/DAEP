"""UX-08: real project/Run facts drive a read-only ordering in the browser."""
import json
import os
from uuid import uuid4

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run Workflow browser tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_kanban_ordering_preserves_lanes_task_context_and_project_scope(daep_server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            api = daep_server + "/api/v1"
            def call(method, path, token=None, body=None):
                response = page.request.fetch(api + path, method=method, data=body,
                    headers={"Authorization": "Bearer " + token} if token else {})
                assert response.ok, (method, path, response.status, response.text())
                return response.json()

            token = call("POST", "/auth/login", body={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD})["access_token"]
            actor = call("GET", "/me", token)["id"]
            suffix = uuid4().hex[:8]
            pid = call("POST", "/projects", token, {"name": "Sort A " + suffix})["id"]
            other_pid = call("POST", "/projects", token, {"name": "Sort B " + suffix})["id"]
            base = "/projects/" + pid
            other_base = "/projects/" + other_pid
            rid = call("POST", "/requirements", token, {"project_id": pid, "title": "真实看板排序 " + suffix})["id"]
            other_req = call("POST", "/requirements", token, {"project_id": other_pid, "title": "独立项目 " + suffix})["id"]
            stages = [
                {"key": "READY", "name": "准备任务", "order": 1, "next_keys": ["CHECKPOINT"],
                 "node_config": {"node_type": "MANUAL", "actor_member_ids": [actor],
                    "gate": {"enabled": True, "key": "SIGN", "approver_member_ids": [actor],
                             "approved_next_key": "CHECKPOINT", "rejected_next_key": "READY"}}},
                {"key": "CHECKPOINT", "name": "系统检查点", "order": 2, "next_keys": ["REVIEW"],
                 "node_config": {"node_type": "SYSTEM"}},
                {"key": "REVIEW", "name": "审核阶段", "order": 3, "next_keys": ["DONE"],
                 "node_config": {"node_type": "MANUAL", "actor_member_ids": [actor]}},
                {"key": "DONE", "name": "正式完成", "order": 4, "node_config": {"node_type": "SYSTEM"}},
            ]
            call("PUT", base + "/workflow", token, {"enabled": True, "stages": stages})
            version = call("POST", base + "/workflow-versions", token, {"stages": stages})
            def task(title, **fields):
                return call("POST", "/tasks", token, {"requirement_id": rid, "title": title + " " + suffix, **fields})
            gate_task = task("关注 门禁", workflow_version_id=version["id"], assignee_member_ids=[actor])
            system_task = task("关注 系统", workflow_version_id=version["id"], assignee_member_ids=[actor])
            dependent = task("关注 依赖", assignee_member_ids=[actor], dependencies=[gate_task["id"]])
            unassigned = task("关注 未指定成员")
            ordinary = task("常规最新任务", assignee_member_ids=[actor])
            other = call("POST", "/tasks", token, {"requirement_id": other_req, "title": "项目B唯一任务 " + suffix,
                                                  "assignee_member_ids": [actor]})

            def open_gate(tid):
                run = next(run for run in call("GET", base + "/workflow-runs", token)["items"] if run["task_id"] == tid)
                path = base + "/workflow-runs/" + run["id"]
                center = call("GET", path + "/execution-center", token)
                step = center["workflow_run"]["current_step_instance_id"]
                human = call("POST", path + "/steps/" + step + "/human-execution", token,
                             {"actor_member_id": actor, "idempotency_key": step})["human_execution"]
                call("POST", path + "/human-executions/" + human["id"] + "/complete", token)
                waiting = next(g for g in call("GET", path + "/execution-center", token)["gates"] if g["status"] == "WAITING")
                return run, path, waiting

            gate_run, gate_path, gate = open_gate(gate_task["id"])
            system_run, system_path, system_gate = open_gate(system_task["id"])
            call("POST", system_path + "/gates/" + system_gate["id"] + "/decision", token,
                 {"decision": "APPROVED", "comment": "进入真实系统步骤", "idempotency_key": system_gate["id"]})
            facts = {t["id"]: t for t in call("GET", base + "/tasks", token)}
            creation_order = [ordinary, unassigned, dependent, system_task, gate_task]
            ranking = [gate_task, system_task, dependent, unassigned, ordinary]
            assert {t["status"] for t in facts.values()} == {"READY"}
            assert [t["id"] for t in sorted(facts.values(), key=lambda t: t["created_at"], reverse=True)] == [t["id"] for t in creation_order]
            assert facts[gate_task["id"]]["kanban_attention"]["reason"] == "GATE_WAITING"
            assert facts[gate_task["id"]]["kanban_attention"]["waiting_since"] == gate["opened_at"]
            assert facts[system_task["id"]]["kanban_attention"]["reason"] == "SYSTEM_READY"
            assert facts[dependent["id"]]["dependencies"] == [gate_task["id"]]
            assert facts[unassigned["id"]]["assignees"] == []
            assert facts[ordinary["id"]]["kanban_attention"]["reason"] is None
            before_gate = call("GET", gate_path + "/execution-center", token)
            before_system = call("GET", system_path + "/execution-center", token)
            assert before_system["workflow_run"]["current_stage_key"] == "CHECKPOINT"

            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            switcher = page.get_by_label("切换当前项目")
            switcher.select_option(pid)
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板", exact=True).click()
            lanes = page.locator(".lanes > section")
            ready = lanes.filter(has=page.get_by_role("heading", name="准备任务", exact=True))
            headings = lanes.locator("header h2")
            expected_lanes = ["准备任务", "系统检查点", "阻塞中", "审核阶段", "正式完成"]
            expect(headings).to_have_text(expected_lanes)
            expect(ready).to_have_count(1)
            sorter = page.get_by_label("列内排序", exact=True)
            titles = ready.locator("article h3")
            def assert_order(tasks):
                expect(titles).to_have_text([t["title"] for t in tasks])
                expect(headings).to_have_text(expected_lanes)
            def card(title):
                return ready.get_by_role("article").filter(has=page.get_by_role("heading", name=title, exact=True))
            expect(sorter).to_have_value("recommended")
            assert_order(ranking)
            for data, label in zip(ranking[:4], ["门禁待决策", "系统步骤待办理", "有尚未完成的依赖", "未配置任务成员"]):
                expect(card(data["title"]).get_by_test_id("kanban-attention")).to_have_text(label)
            expect(card(ordinary["title"]).get_by_test_id("kanban-attention")).to_have_count(0)

            # Capture only requests made by the visible board actions, after login and setup.
            writes = []
            page.on("request", lambda req: writes.append((req.method, req.url))
                    if req.url.startswith(api + "/") and req.method not in {"GET", "HEAD", "OPTIONS"} else None)
            sorter.select_option("created")
            assert_order(creation_order)
            expect(ready.get_by_test_id("kanban-attention")).to_have_count(0)
            search = page.get_by_role("searchbox", name="全局搜索过滤")
            search.fill("关注")
            assert_order([unassigned, dependent, system_task, gate_task])
            sorter.select_option("recommended")
            assert_order(ranking[:4])
            search.fill("")
            assert_order(ranking)
            assert not writes

            switcher.select_option(other_pid)
            expect(page.get_by_role("heading", name=other["title"], exact=True)).to_be_visible()
            for t in ranking:
                expect(page.get_by_role("heading", name=t["title"], exact=True)).to_have_count(0)
            expect(page.get_by_role("heading", name="系统检查点", exact=True)).to_have_count(0)
            switcher.select_option(pid)
            sorter.select_option("recommended")
            assert_order(ranking)
            expect(page.get_by_role("heading", name=other["title"], exact=True)).to_have_count(0)
            assert not writes

            # The system-step advice must lead to the exact original Task and Run, not move a card.
            system_card = card(system_task["title"])
            task_url = api + "/tasks/" + system_task["id"]
            with page.expect_response(lambda r: r.url == task_url and r.request.method == "GET") as detail:
                system_card.click()
            assert detail.value.ok
            assert detail.value.json()["id"] == system_task["id"]
            drawer = page.get_by_role("dialog", name=system_task["title"], exact=True)
            run_info = drawer.get_by_role("region", name="发布版工作流运行")
            expect(run_info).to_contain_text(system_run["id"])
            expect(run_info).to_contain_text("系统检查点（CHECKPOINT）")
            expect(run_info.get_by_role("button", name="前往此 Run 的执行中心")).to_be_visible()
            assert not writes
            assert {t["id"]: t for t in call("GET", base + "/tasks", token)} == facts
            assert call("GET", gate_path + "/execution-center", token)["workflow_run"] == before_gate["workflow_run"]
            assert call("GET", system_path + "/execution-center", token)["workflow_run"] == before_system["workflow_run"]
        finally:
            browser.close()
