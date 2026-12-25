"""UX13: browser-level theme/state regression using isolated real API and PostgreSQL."""
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for browser tests", allow_module_level=True)
from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server

BLUE = "rgb(0, 107, 214)"
DARK_BLUE = "rgb(0, 91, 191)"
GRAY = ("rgb(88, 88, 96)", "rgb(243, 244, 247)")
AMBER = ("rgb(146, 64, 14)", "rgb(254, 243, 199)")
GREEN = ("rgb(22, 101, 52)", "rgb(220, 252, 231)")
RED = ("rgb(190, 18, 60)", "rgb(255, 228, 230)")
def colors(locator):
    return tuple(locator.evaluate("e=>[getComputedStyle(e).color,getComputedStyle(e).backgroundColor]"))
def contrast(foreground, background):
    def lum(rgb):
        vals = list(map(int, rgb.removeprefix("rgb(").removesuffix(")").split(",")))
        linear = [x/255/12.92 if x/255<=0.04045 else ((x/255+0.055)/1.055)**2.4 for x in vals]
        return sum(a*b for a,b in zip(linear, (0.2126,0.7152,0.0722)))
    a,b=sorted([lum(foreground),lum(background)])
    return (b+0.05)/(a+0.05)

def test_workflow_station_visual_theme_and_acceptance_facts(daep_server):
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        page=browser.new_page(viewport={"width":1440,"height":900}, reduced_motion="reduce")
        page.set_default_timeout(15000)
        def call(method,path,data=None,bearer=None):
            response=page.request.fetch(daep_server+path,method=method,data=data,
                headers={"Authorization":"Bearer "+bearer} if bearer else {})
            assert response.ok,(method,path,response.status,response.text())
            return response.json()
        api="/api/v1"
        token=call("POST",api+"/auth/login",{"username":ADMIN_USERNAME,"password":ADMIN_PASSWORD})["access_token"]
        def admin(method,path,data=None): return call(method,api+path,data,token)
        uid=admin("GET","/me")["id"]
        sid=uuid.uuid4().hex[:8]
        pid=admin("POST","/projects",{"name":"Visual regression "+sid})["id"]
        base="/projects/"+pid
        rid=admin("POST","/requirements",{"project_id":pid,"title":"Visual fixture "+sid})["id"]
        version=admin("POST",base+"/workflow-versions",{"stages":[
            {"key":"GATHER","name":"汇集资料","order":1,"next_keys":["VERIFY"],"node_config":{"node_type":"SYSTEM"}},
            {"key":"VERIFY","name":"核验清单","order":2,"node_config":{"node_type":"SYSTEM"}}
        ]})
        system_title="运行轨迹 "+sid
        system_task=admin("POST","/tasks",{"title":system_title,"requirement_id":rid,
            "assignee_member_ids":[uid],"workflow_version_id":version["id"]})
        agent=admin("POST","/agents",{"name":"Visual Agent "+sid})
        agent_id=agent["agent"]["id"]
        admin("POST","/agents/"+agent_id+"/projects",{"project_id":pid,"role":"member"})
        agent_version=admin("POST",base+"/workflow-versions",{"stages":[
            {"key":"AGENT_WORK","name":"Agent 执行样例","order":1,"next_keys":["VERIFY"],"agent_id":agent_id,
             "reject_target_key":"AGENT_WORK","node_config":{"node_type":"AGENT","agent_profile_key":"engineering.default","max_retries":0}},
            {"key":"VERIFY","name":"核验阶段","order":2,"node_config":{"node_type":"SYSTEM"}}
        ]})
        worker=admin("POST",base+"/workflow-workers",{"name":"Visual test worker "+sid,"max_concurrency":1})
        titles={}
        for name in ("approve","reject","fail"):
            titles[name]="Visual "+name+" "+sid
            admin("POST","/tasks",{"title":titles[name],"requirement_id":rid,
                "assignee_member_ids":[uid],"workflow_version_id":agent_version["id"]})
        runs={x["task_title"]:x["id"] for x in admin("GET",base+"/workflow-runs")["items"]}
        def snapshot(name):
            target=os.getenv("DAEP_VISUAL_REGRESSION_SCREENSHOTS")
            if target:
                Path(target).mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(Path(target)/(name+".png")))
        try:
            page.add_init_script("localStorage.setItem('daep.web.access_token', "+json.dumps(token)+")")
            page.goto(daep_server,wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(pid)
            def button(name): return page.get_by_role("button",name=name,exact=True)
            button("项目").click()
            button("工作与看板").click()
            button("Workflow 执行中心").click()
            def select(title):
                entry=page.locator(".entry").filter(has_text=title)
                entry.click()
                expect(entry).to_have_attribute("aria-pressed","true")
                expect(page.locator(".chart").get_by_role("heading",name=title,exact=True)).to_be_visible()
            select(system_title)
            link=button("查看本 Run 交付依据")
            action=button("执行系统步骤")
            node=page.locator(".rail button[aria-pressed=true]")
            for width in (1440,910,390,375,360):
                page.set_viewport_size({"width":width,"height":900 if width>620 else 844})
                expect(link).to_be_enabled()
                link.scroll_into_view_if_needed()
                a,b,dot=link.evaluate("""el=>{let c=getComputedStyle(el),b=getComputedStyle(el.closest('.chart'));
                    return [c.color,b.backgroundColor,getComputedStyle(document.documentElement).getPropertyValue('--color-light-outline-variant').trim()]}""")
                assert a==DARK_BLUE and contrast(a,b)>=4.5,(width,a,b,contrast(a,b))
                assert dot.lower()=="#e5e5ea" and contrast(a,"rgb(229,229,234)")>=4.5,(width,a,dot)
                selected_filter=page.locator(".filters button[aria-pressed=true]")
                selected_colors=colors(selected_filter)
                assert selected_colors[0]==DARK_BLUE and contrast(*selected_colors)>=4.5
                assert colors(action)[1]==BLUE
                node.scroll_into_view_if_needed()
                node.click()
                expect(node).to_have_attribute("aria-pressed","true")
                # Keyboard-induced focus has the same blue outline as the platform.
                node.focus()
                page.keyboard.press("Tab")
                page.keyboard.press("Shift+Tab")
                expect(node).to_be_focused()
                assert node.evaluate("e=>getComputedStyle(e).outlineColor")==BLUE
                indicator=node.locator("b")
                assert colors(indicator)==AMBER
                snapshot("workflow-station-"+str(width))
                delivery_nav=page.get_by_role("navigation",name="交付工具")
                nav_geometry=delivery_nav.evaluate("""el=>{
                    const nav=el.getBoundingClientRect();
                    return {viewport:innerWidth,documentWidth:document.documentElement.scrollWidth,
                      nav:{left:nav.left,right:nav.right},buttons:[...el.querySelectorAll('button')].map(button=>{
                        const b=button.getBoundingClientRect();
                        return {name:button.textContent.trim(),left:b.left,right:b.right};
                      })};
                }""")
                assert nav_geometry["documentWidth"]<=width+1,nav_geometry
                assert len(nav_geometry["buttons"])==4,nav_geometry
                assert all(b["left"]>=max(0,nav_geometry["nav"]["left"])-1 and
                    b["right"]<=min(width,nav_geometry["nav"]["right"])+1
                    for b in nav_geometry["buttons"]),nav_geometry
                # All labels remain inside the real viewport, not merely visible
                # via page-level overflow/clipping. The next click uses the narrow nav.
            delivery_nav=page.get_by_role("navigation",name="交付工具")
            delivery_nav.get_by_role("button",name="任务看板",exact=True).click()
            expect(page.get_by_role("heading",name="工作与任务看板",exact=True)).to_be_visible()
            delivery_tab=delivery_nav.get_by_role("button",name="Workflow 执行中心",exact=True)
            delivery_tab.focus()
            delivery_tab.press("Enter")
            expect(delivery_tab).to_have_attribute("aria-current","page")
            expect(page.get_by_role("heading",name="执行中心",exact=True)).to_be_visible()
            select(system_title)
            assert page.evaluate("document.documentElement.scrollWidth")<=360+1
            page.set_viewport_size({"width":1440,"height":900})
            link.click()
            dialog=page.get_by_role("dialog")
            expect(dialog).to_be_visible()
            dialog.get_by_role("button",name="关闭窗口").click()
            def open_details():
                summary=page.get_by_text("执行证据、审计与编排详情",exact=True)
                if not summary.evaluate("e=>e.parentElement.open"): summary.click()
            def ledger(run):
                return admin("GET",base+"/workflow-runs/"+run+"/orchestration")["stage_acceptance"]
            def mark(label,tone):
                open_details()
                section=page.get_by_text("当前阶段验收汇总",exact=True).locator("xpath=../..")
                tag=section.get_by_role("status").filter(has_text=label)
                expect(tag).to_be_visible()
                assert colors(tag)==tone,(label,colors(tag))
                tag.scroll_into_view_if_needed()
                snapshot("stage-"+label.replace("/","-"))
            def refresh_and_select(title):
                page.locator(".station .reload").click()
                select(title)
            artifact={"artifact_key":"visual-test","artifact_type":"test_report","title":"Visual proof",
                      "uri":"https://example.invalid/visual-proof.json"}
            for scenario,title in titles.items():
                select(title)
                run=runs[title]
                button("提交 Agent 执行").click()
                open_details()
                if scenario=="approve":
                    item=ledger(run)["executions"][0]
                    assert item["status"]=="PLANNED" and item["worker_outcome"] is None
                    assert not item["accepted"] and item["artifact_counts"]=={"total":0,"approved":0,"pending":0,"rejected":0,"unknown":0}
                    mark("待执行/回报",AMBER)
                    for reason in ("WORKER_NOT_SUCCEEDED","NO_ARTIFACTS"):
                        expect(page.get_by_text(reason,exact=True)).to_have_css("color",AMBER[0])
                claim=call("POST","/internal/v1/workflow-agent-executions/claim",{"limit":1,"lease_seconds":90},worker["token"])
                assert len(claim["items"])==1 and claim["items"][0]["workflow_run_id"]==run
                execution=claim["items"][0]
                outcome="FAILED" if scenario=="fail" else "SUCCEEDED"
                result=call("POST","/internal/v1/workflow-agent-executions/"+execution["id"]+"/result",
                    {"lease_token":execution["lease_token"],"outcome":outcome,"summary":"Isolated visual regression protocol fixture",
                     "artifacts":[] if scenario=="fail" else [artifact]},worker["token"])
                assert result["worker_outcome"]==outcome
                if scenario=="fail":
                    assert ledger(run)["executions"][0]["worker_outcome"]=="FAILED"
                    refresh_and_select(title)
                    mark("执行失败",RED)
                    continue
                assert ledger(run)["executions"][0]["artifact_counts"]["pending"]==1
                refresh_and_select(title)
                mark("待人工验收",AMBER)
                item=admin("GET",base+"/workflow-agent-executions/"+execution["id"])
                a=item["artifacts"][0]
                review=admin("POST",base+"/workflow-agent-executions/"+execution["id"]+"/artifacts/"+a["id"]+"/review",
                    {"decision":"APPROVE" if scenario=="approve" else "REJECT","comment":"Isolated visual acceptance fixture"})
                assert review["review_status"]==("APPROVED" if scenario=="approve" else "REJECTED")
                refresh_and_select(title)
                open_details()
                # Published runtime may progress/rework, hence history rather than current ledger.
                expected="人工验收通过" if scenario=="approve" else "人工已驳回"
                verdict=page.locator("#workflow-execution-"+execution["id"]).get_by_text(expected,exact=False)
                expect(verdict).to_be_visible()
                assert colors(verdict)[0]==(GREEN[0] if scenario=="approve" else RED[0])
                verdict.scroll_into_view_if_needed()
                snapshot("review-"+scenario)
                # Confirm actual task delivery is not performed by this visual test.
                state=admin("GET",base+"/workflow-runs/"+run+"/execution-center")["workflow_run"]
                assert state["task_status"]!="DONE"
        finally:
            browser.close()

def test_collaboration_grant_color_uses_real_effective_status(daep_server):
    # Expiry is reached with a single fixture-only timestamp adjustment, because
    # the real API enforces a minimum one-day lifetime. Never target a deployed DB.
    db=os.environ["DATABASE_URL"]
    u=urlparse(db)
    assert u.hostname=="127.0.0.1" and u.path in ("/daep_test","/daep_browser_e2e"),"Only the isolated browser DB is allowed"
    assert urlparse(daep_server).hostname=="127.0.0.1"
    import psycopg
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        page=browser.new_page(viewport={"width":1440,"height":900})
        page.set_default_timeout(15000)
        api=daep_server+"/api/v1"
        def call(method,path,data=None,bearer=None):
            res=page.request.fetch(api+path,method=method,data=data,headers={"Authorization":"Bearer "+bearer} if bearer else {})
            assert res.ok,(method,path,res.status,res.text())
            return res.json()
        token=call("POST","/auth/login",{"username":ADMIN_USERNAME,"password":ADMIN_PASSWORD})["access_token"]
        def admin(method,path,data=None): return call(method,path,data,token)
        uid=admin("GET","/me")["id"]
        sid=uuid.uuid4().hex[:8]
        pid=admin("POST","/projects",{"name":"Grant visuals "+sid})["id"]
        rid=admin("POST","/requirements",{"project_id":pid,"title":"Grant fixture "+sid})["id"]
        agent=admin("POST","/agents",{"name":"Grant Agent "+sid})
        aid=agent["agent"]["id"]
        admin("POST","/agents/"+aid+"/projects",{"project_id":pid,"role":"member"})
        grants={}
        for expected in ("AUTHORIZED","ACCEPTED","EXPIRED"):
            title=expected+" "+sid
            tid=admin("POST","/tasks",{"title":title,"requirement_id":rid,"assignee_member_ids":[uid]})["id"]
            admin("GET","/tasks/"+tid+"/collaboration-session")
            grants[expected]=admin("POST","/tasks/"+tid+"/collaboration-grants",{"agent_id":aid,"scopes":["session.read"]})
            if expected=="ACCEPTED":
                call("POST","/collaboration-grants/"+grants[expected]["id"]+"/accept",{},agent["token"])
        try:
            page.add_init_script("localStorage.setItem('daep.web.access_token', "+json.dumps(token)+")")
            page.goto(daep_server,wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(pid)
            page.get_by_role("button",name="Agent",exact=True).click()
            expect(page.get_by_role("heading",name="我的 Agent",exact=True)).to_be_visible()
            now=datetime.now(timezone.utc)
            with psycopg.connect(db) as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE agent_collaboration_grants SET created_at=%s,expires_at=%s WHERE id=%s AND owner_member_id=%s AND status='AUTHORIZED'",
                        ((now-timedelta(days=2)).isoformat(),(now-timedelta(days=1)).isoformat(),grants["EXPIRED"]["id"],uid))
                    assert cur.rowcount==1
            with page.expect_response(lambda r:r.url==api+"/members/me/collaboration-grants" and r.request.method=="GET") as first:
                page.get_by_role("button",name="刷新当前视图数据").click()
            assert first.value.ok
            records={x["grant_id"]:x for x in first.value.json()["items"]}
            for status in grants:
                item=records[grants[status]["id"]]
                assert item["effective_status"]==status
                assert item["status"]==("AUTHORIZED" if status=="EXPIRED" else status)
            page.get_by_role("button",name="协作授权收件箱",exact=False).click()
            dialog=page.get_by_role("dialog",name="协作授权管理 (Collaboration Grants)")
            for label,tone in (("EXPIRED",GRAY),("AUTHORIZED",AMBER),("ACCEPTED",GREEN)):
                row=dialog.get_by_text("任务: "+label+" "+sid,exact=False).locator("xpath=..")
                tag=row.get_by_role("status").filter(has_text=label)
                expect(tag).to_be_visible()
                assert colors(tag)==tone,(label,colors(tag))
                assert contrast(*tone)>=4.5
            target=os.getenv("DAEP_VISUAL_REGRESSION_SCREENSHOTS")
            if target:
                Path(target).mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(Path(target)/"effective-grants.png"))
        finally:
            browser.close()
