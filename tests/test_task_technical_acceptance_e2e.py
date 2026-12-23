"""Task technical acceptance through the real browser and API."""
import json
import os
import uuid

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for browser tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_task_scope_and_technical_artifact_review_without_requirement_signoff(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            api_url = daep_server + "/api/v1"

            def call(method, endpoint, token=None, body=None, status=200):
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                result = page.request.fetch(api_url + endpoint, method=method, headers=headers, data=body)
                assert result.status == status, (endpoint, result.text())
                return result.json()

            admin = call("POST", "/auth/login", body={
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })["access_token"]
            suffix = uuid.uuid4().hex[:8]
            pid = call("POST", "/projects", admin, {"name": f"Manual rework {suffix}"})["id"]
            base = f"/projects/{pid}"
            dev = call("POST", "/members", admin, {"name": "Assigned rework developer"})
            observer = call("POST", "/members", admin, {"name": "Project observer"})
            for member in (dev, observer):
                call("POST", base + "/members", admin, {"member_id": member["id"], "role": "member"})
            requirement = call("POST", "/requirements", admin, {"project_id": pid, "title": f"Evidence {suffix}", "acceptance_criteria": [f"AC-{i:02d}｜固定时间窗 {i}。验证：核对首帧和时间戳。" for i in range(1, 17)]})
            version = call("POST", base + "/workflow-versions", admin, {"stages": [
                {"key": "READY", "name": "Review package", "order": 1,
                 "node_config": {"node_type": "SYSTEM"}},
            ]})
            title = f"Manual rework task {suffix}"
            task = call("POST", "/tasks", admin, {"title": title, "requirement_id": requirement["id"],
                "workflow_version_id": version["id"], "assignee_member_ids": [dev["id"]]})
            task_url = f"/tasks/{task['id']}"
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(admin) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(pid)
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            page.get_by_role("heading", name=title, exact=True).click()
            drawer = page.get_by_role("dialog", name=title)
            panel = drawer.get_by_test_id("task-technical-scope")
            expect(panel).to_contain_text("未分配 AC")
            for i in range(1, 17):
                panel.get_by_role("checkbox", name=f"AC-{i:02d}", exact=False).check()
            expect(panel.get_by_text("验证方法：核对首帧和时间戳。", exact=True)).to_have_count(16)
            panel.get_by_label("AC 分配理由").fill("该任务负责固定时间窗播放")
            with page.expect_response(lambda r: r.url == api_url + task_url + "/technical-acceptance-scope"
                                      and r.request.method == "PUT") as scope_save:
                panel.get_by_role("button", name="保存 AC 分配").click()
            assert scope_save.value.ok, scope_save.value.text()
            expect(panel).to_contain_text("已分配")
            scope = call("GET", task_url, admin)["technical_acceptance"]
            artifact = call("POST", task_url + "/artifacts", dev["token"], {
                "artifact_type": "test_report", "uri": "https://example.invalid/technical",
                "metadata": {"test_summary": {"total": 1, "passed": 1, "failed": 0}},
                "technical_acceptance": {"scope_sha256": scope["scope_sha256"], "run_id": scope["run_id"], "checks": [
                    {"criterion_id": f"AC-{i:02d}", "outcome": "PASS", "note": "首帧与时间戳已核对",
                     "evidence": [{"reference": f"https://example.invalid/evidence-{i}-{j}",
                                   "sha256": f"{i*100+j:064x}"} for j in range(2 if i <= 13 else 1)]}
                    for i in range(1, 17)
                ]},
            })["artifact_version_id"]
            drawer.get_by_role("button", name="关闭窗口").click()
            page.get_by_role("heading", name=title, exact=True).click()
            audit = call("GET", task_url + "/work-timeline", admin)["items"]
            assert any(row.get("event_type") == "task.technical_acceptance.scoped" for row in audit)
            event = drawer.locator('[data-event-code="task.technical_acceptance.scoped"]')
            expect(event).to_have_text("设置任务技术验收范围")
            expect(event).to_have_attribute("title", "task.technical_acceptance.scoped")
            drawer.get_by_role("button", name="交付物与质量", exact=False).click()
            page.set_viewport_size({"width": 390, "height": 844})
            page.context.grant_permissions(["clipboard-read", "clipboard-write"])
            expect(drawer.get_by_role("button", name="查看技术证据 · 16/16 PASS")).to_be_visible()
            expect(drawer.get_by_test_id("artifact-technical-evidence")).to_have_count(0)
            review_entry = drawer.get_by_role("button", name="审核技术证据", exact=True)
            review_entry.click()
            evidence_panel = drawer.get_by_test_id("artifact-technical-evidence")
            expect(evidence_panel).to_contain_text("首帧与时间戳已核对")
            expect(evidence_panel.locator("details")).to_have_count(29)
            evidence_panel.locator("summary").first.click()
            expect(evidence_panel.get_by_text(f"{100:064x}", exact=True)).to_be_visible()
            evidence_panel.get_by_role("button", name="复制证据 SHA").first.click()
            expect(page.get_by_text("摘要已复制", exact=True)).to_be_visible()
            assert page.evaluate("navigator.clipboard.readText()") == f"{100:064x}"
            confirm = drawer.get_by_role("button", name="确认技术审核通过")
            expect(confirm).to_be_disabled()
            drawer.get_by_role("checkbox", name="已核对当前制品", exact=False).check()
            expect(confirm).to_be_disabled()
            drawer.get_by_label("技术审核结论").fill("证据对应当前 Run 和交付制品")
            review_entry.click()
            expect(drawer.get_by_label("技术审核结论")).to_have_value("证据对应当前 Run 和交付制品")
            expect(drawer.get_by_role("checkbox", name="已核对当前制品", exact=False)).to_be_checked()
            reviews = []
            review_url = api_url + f"/artifact-versions/{artifact}/review"
            page.on("request", lambda r: reviews.append(r) if r.method == "POST" and r.url == review_url else None)
            with page.expect_response(lambda r: r.url == review_url
                                      and r.request.method == "POST") as review:
                confirm.click()
            assert review.value.ok, review.value.text()
            assert len(reviews) == 1
            assert reviews[0].post_data_json["technical_acceptance"]["confirmed_criterion_ids"] == [f"AC-{i:02d}" for i in range(1, 17)]
            report = call("GET", f"/requirements/{requirement['id']}/acceptance-report", admin)
            assert report["status"] != "ACCEPTED"
        finally:
            browser.close()
