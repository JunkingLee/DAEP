"""Real-browser requirement data-shape and acceptance-display regression tests.

The suite creates realistic requirement data through the API, then verifies the
same data through the Web 2.0 Work & Kanban UI and acceptance-report modal.
"""
from __future__ import annotations

import os
import re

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
