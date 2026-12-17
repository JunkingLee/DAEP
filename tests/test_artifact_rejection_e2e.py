"""Verify identified Artifact Version rejection, review audit and refresh in a real browser."""
import json
import os
import uuid

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for browser tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_artifact_rejection_confirms_exact_version_and_preserves_audit(daep_server):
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
            reviewer = call("GET", "/me", admin)
            suffix = uuid.uuid4().hex[:8]
            pid = call("POST", "/projects", admin, {"name": f"Artifact rejection {suffix}"})["id"]
            owner = call("POST", "/members", admin, {"name": "Artifact Agent owner"})
            base = f"/projects/{pid}"
            call("POST", base + "/members", admin, {"member_id": owner["id"], "role": "member"})
            req = call("POST", "/requirements", admin, {"project_id": pid, "title": "Evidence review"})
            title = f"Artifact version review {suffix}"
            task = call("POST", "/tasks", admin, {"requirement_id": req["id"], "title": title,
                "assignee_member_ids": [owner["id"]]})
            tid = task["id"]
            agent = call("POST", "/agents", owner["token"], {"name": f"Delivery agent {suffix}"})
            aid = agent["agent"]["id"]
            call("POST", f"/agents/{aid}/projects", admin, {
                "project_id": pid, "role": "member", "work_function": "developer",
            })
            grant = call("POST", f"/tasks/{tid}/agent-grants", owner["token"], {
                "agent_id": aid, "requested_scope": ["task.read", "task.artifact.submit"],
            })
            call("POST", f"/agent-grants/{grant['id']}/accept", agent["token"])

            def submit(label):
                return call("POST", f"/tasks/{tid}/artifacts", agent["token"], {
                    "artifact_type": "test_report", "uri": f"https://example.invalid/{label}.json",
                    "metadata": {"test_summary": {"total": 2, "passed": 2, "failed": 0}},
                })

            first, second = submit("first-result"), submit("second-result")
            first_id, second_id = first["artifact_version_id"], second["artifact_version_id"]
            assert first_id != second_id
            review_url = api_url + f"/artifact-versions/{first_id}/review"
            writes = []
            page.on("request", lambda request: writes.append(request)
                    if request.method == "POST" and "/artifact-versions/" in request.url
                    and request.url.endswith("/review") else None)
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(admin) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")

            def open_artifacts():
                page.get_by_label("切换当前项目").select_option(pid)
                page.get_by_role("button", name="项目", exact=True).click()
                page.get_by_role("button", name="工作与看板").click()
                expect(page.get_by_role("heading", name="工作与任务看板")).to_be_visible()
                page.get_by_role("heading", name=title, exact=True).click()
                drawer = page.get_by_role("dialog", name=title)
                drawer.get_by_role("button", name="交付物与质量", exact=False).click()
                return drawer

            drawer = open_artifacts()
            first_row = drawer.get_by_role("row").filter(has_text="first-result.json")
            first_row.get_by_role("button", name="驳回", exact=True).click()
            form = drawer.get_by_role("form", name="确认驳回交付版本")
            expect(form.get_by_role("heading", name="确认驳回交付版本 v1")).to_be_visible()
            expect(form.get_by_text(f"版本 ID：{first_id}", exact=True)).to_be_visible()
            expect(form.get_by_text("交付物：https://example.invalid/first-result.json", exact=True)).to_be_visible()
            reason_field = form.get_by_role("textbox", name="驳回原因（必填）")
            confirm = form.get_by_role("button", name="确认驳回", exact=True)
            expect(confirm).to_be_disabled()
            reason_field.fill("   ")
            expect(confirm).to_be_disabled()
            reason_field.fill("This cancellation must not be submitted")
            form.get_by_role("button", name="取消驳回").click()
            expect(form).to_be_hidden()
            assert writes == []
            before = call("GET", f"/tasks/{tid}/artifact-versions", admin)
            assert all(item["review_status"] == "PENDING" for item in before["items"])

            first_row.get_by_role("button", name="驳回", exact=True).click()
            expect(reason_field).to_have_value("")
            reason = "请补充失败样例及可复核的原始日志"
            reason_field.fill(f"  {reason}  ")
            with page.expect_response(lambda response: response.url == review_url
                                      and response.request.method == "POST") as rejected:
                confirm.click()
            assert rejected.value.ok, rejected.value.text()
            expect(form).to_be_hidden()
            expect(first_row.get_by_text(reason, exact=False)).to_be_visible()
            assert len(writes) == 1
            assert writes[0].post_data_json == {"decision": "REJECT", "comment": reason}

            page.reload(wait_until="domcontentloaded")
            drawer = open_artifacts()
            first_row = drawer.get_by_role("row").filter(has_text="first-result.json")
            expect(first_row.get_by_text("REJECTED", exact=True)).to_be_visible()
            expect(first_row.get_by_text(reason, exact=False)).to_be_visible()
            expect(first_row.get_by_text("审核人：", exact=False)).to_contain_text(reviewer["name"])
            expect(first_row.get_by_text("审核时间：", exact=False)).not_to_contain_text("审核时间：—")
            expect(first_row.get_by_role("button", name="驳回", exact=True)).to_have_count(0)
            expect(drawer.get_by_role("row").filter(has_text="second-result.json")
                   .get_by_text("PENDING", exact=True)).to_be_visible()
            audits = call("GET", base + "/audit", admin)["items"]
            matches = [evt for evt in audits if evt["event_type"] == "artifact.version.reviewed"
                       and evt["payload"].get("artifact_version_id") == first_id]
            assert len(matches) == 1 and matches[0]["actor_member_id"] == reviewer["id"]
            assert matches[0]["payload"]["comment"] == reason
            assert matches[0]["payload"]["decision"] == "REJECT"
            assert matches[0]["created_at"]
            versions = call("GET", f"/tasks/{tid}/artifact-versions", agent["token"])["items"]
            assert next(item for item in versions if item["id"] == first_id)["review_comment"] == reason
            assert next(item for item in versions if item["id"] == second_id)["review_status"] == "PENDING"
        finally:
            browser.close()
