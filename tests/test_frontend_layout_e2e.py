"""Real browser regression for long content, compact task views and mobile feedback."""
import json, os, uuid
from pathlib import Path
import pytest
if os.getenv('DAEP_RUN_BROWSER_E2E') != '1':
    pytest.skip('set DAEP_RUN_BROWSER_E2E=1 for browser tests', allow_module_level=True)
from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server

WIDTHS = (1440, 910, 390)
MEASURE = '''(el, container) => {
  const parent = el.closest(container), rect = parent.getBoundingClientRect();
  const range = document.createRange(); range.selectNodeContents(el);
  const box = el.getBoundingClientRect();
  const text = Array.from(range.getClientRects()).filter(r => r.width);
  return {outside: text.some(r=>r.left<Math.max(rect.left,box.left,0)-1 || r.right>Math.min(rect.right,box.right,innerWidth)+1), textWidth:el.scrollWidth, boxWidth:el.clientWidth, documentWidth:document.documentElement.scrollWidth, viewport:innerWidth};
}'''

def test_long_content_and_mobile_feedback(daep_server):
    defects = []
    snapshots = os.getenv('DAEP_LAYOUT_SCREENSHOTS')
    def record(name, width, values, fail):
        print('LAYOUT', name, width, json.dumps(values, ensure_ascii=False))
        if fail: defects.append((name, width, values))
    def check(page, loc, container, name, width, check_document=False):
        expect(loc).to_be_visible()
        loc.scroll_into_view_if_needed()
        v = loc.evaluate(MEASURE, container)
        record(name,width,v,v['outside'] or v['textWidth'] > v['boxWidth']+1 or (check_document and v['documentWidth']>width+1))
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        page=browser.new_page(viewport={'width':1440,'height':900})
        page.set_default_timeout(15000)
        api=daep_server+'/api/v1'
        def call(method,path,body=None,token=None):
            result=page.request.fetch(api+path,method=method,data=body,headers={'Authorization':'Bearer '+token} if token else {})
            assert result.ok,(method,path,result.status,result.text()); return result.json()
        token=call('POST','/auth/login',{'username':ADMIN_USERNAME,'password':ADMIN_PASSWORD})['access_token']
        actor=call('GET','/me',token=token)['id']
        sid=uuid.uuid4().hex[:8]
        pid=call('POST','/projects',{'name':'Layout '+sid},token)['id']
        member=call('POST','/members',{'name':'DisplayName'+'D'*80,'username':'layout'+sid+'u'*75},token)
        call('POST','/projects/'+pid+'/members',{'member_id':member['id'],'role':'member'},token)
        long_req='Requirement'+sid+'R'*145; long_desc='Description'+'Z'*185
        rid=call('POST','/requirements',{'project_id':pid,'title':long_req,'description':long_desc},token)['id']
        prereq=call('POST','/tasks',{'requirement_id':rid,'title':'Prerequisite'+sid+'P'*120,'assignee_member_ids':[actor]},token)
        long_task='Task'+sid+'T'*155
        task=call('POST','/tasks',{'requirement_id':rid,'title':long_task,'description':long_desc,'assignee_member_ids':[member['id']],'dependencies':[prereq['id']]},token)
        page.add_init_script("localStorage.setItem('daep.web.access_token', "+json.dumps(token)+")")
        page.goto(daep_server,wait_until='domcontentloaded')
        page.get_by_label('切换当前项目').select_option(pid)
        page.get_by_role('button',name='项目',exact=True).click()
        page.get_by_role('button',name='工作与看板',exact=True).click()
        heading=page.get_by_role('heading',name=long_task,exact=True)
        for width in WIDTHS:
            page.set_viewport_size({'width':width,'height':900 if width!=390 else 844})
            check(page,heading,'article','kanban title',width,True)
            if snapshots: page.screenshot(path=str(Path(snapshots)/f'kanban-{width}.png'))
        page.set_viewport_size({'width':1440,'height':900})
        heading.click()
        drawer=page.get_by_role('dialog',name=long_task,exact=True)
        full_title=drawer.get_by_role('heading',name=long_task,exact=True)
        for width in WIDTHS:
            page.set_viewport_size({'width':width,'height':900 if width!=390 else 844})
            check(page,full_title,'header','drawer title',width)
            description_section=drawer.get_by_role('heading',name='任务描述',exact=True).locator('xpath=..')
            check(page,description_section.get_by_text(long_desc,exact=True),'section','drawer description',width)
            owner = drawer.get_by_text('负责人: DisplayName'+'D'*80,exact=True)
            check(page,owner,'.rounded-lg','drawer owner',width)
            block = drawer.get_by_role('button',name='标记阻塞',exact=True)
            block.scroll_into_view_if_needed()
            bounds = block.evaluate('''el=>{const r=new Range();r.selectNodeContents(el);const b=el.getBoundingClientRect(),p=el.parentElement.getBoundingClientRect();const rs=[...r.getClientRects()].filter(x=>x.width);return {lines:rs.length, fits:rs.every(x=>x.left>=Math.max(b.left,p.left)-1&&x.right<=Math.min(b.right,p.right)+1&&x.bottom<=b.bottom+1)}}''')
            record('drawer mark blocked button',width,bounds,bounds['lines']!=1 or not bounds['fits'])
            stage = drawer.get_by_role('button',name='流转阶段',exact=True)
            stage.scroll_into_view_if_needed()
            stage_bounds = stage.evaluate('''el=>{const r=new Range();r.selectNodeContents(el);const b=el.getBoundingClientRect(),p=el.parentElement.getBoundingClientRect();const rs=[...r.getClientRects()].filter(x=>x.width);return {lines:rs.length, fits:rs.every(x=>x.left>=Math.max(b.left,p.left)-1&&x.right<=Math.min(b.right,p.right)+1&&x.bottom<=b.bottom+1)}}''')
            record('drawer transition stage button',width,stage_bounds,stage_bounds['lines']!=1 or not stage_bounds['fits'])
            if snapshots: page.screenshot(path=str(Path(snapshots)/f'drawer-{width}.png'))
        drawer.get_by_role('button',name='关闭窗口').click()
        page.set_viewport_size({'width':1440,'height':900})
        heading.locator('xpath=ancestor::article').press('Enter')
        expect(page.get_by_role('dialog',name=long_task,exact=True)).to_be_visible()
        page.get_by_role('dialog',name=long_task,exact=True).get_by_role('button',name='关闭窗口').click()
        page.get_by_role('button',name='需求列表与验收',exact=False).click()
        req=page.get_by_role('heading',name=long_req,exact=True)
        desc=page.get_by_text(long_desc,exact=True)
        for width in WIDTHS:
            page.set_viewport_size({'width':width,'height':900 if width!=390 else 844})
            check(page,req,'.divide-y','requirement title',width,True)
            check(page,desc,'.divide-y','requirement description',width,True)
        page.set_viewport_size({'width':390,'height':844})
        # Real websocket notice from the real API, rather than arbitrary DOM injection.
        notice='Notice'+sid+'N'*175
        call('POST','/messages',{'recipient_member_id':actor,'project_id':pid,'title':notice,'content':'Synthetic regression notice'},token)
        toast=page.locator('.shell [role=status].fixed').filter(has_text=notice)
        expect(toast).to_be_visible(timeout=20000)
        v=toast.evaluate('''el=>{const b=el.getBoundingClientRect(),n=document.querySelector('.primary-nav').getBoundingClientRect();return{left:b.left,right:b.right,bottom:b.bottom,navTop:n.top,scroll:el.scrollWidth,width:el.clientWidth,viewport:innerWidth}}''')
        record('mobile long toast',390,v,v['left']<-1 or v['right']>391 or v['bottom']>v['navTop']+1 or v['scroll']>v['width']+1)
        if snapshots: page.screenshot(path=str(Path(snapshots)/'toast-390.png'))
        toast.get_by_role('button',name='关闭消息提示').click()
        expect(toast).to_have_count(0)
        all_projects = page.get_by_role('button', name='全部项目', exact=True)
        expect(all_projects).to_be_visible()
        assert all_projects.evaluate('''el=>{const r=new Range(); r.selectNodeContents(el); return [...r.getClientRects()].filter(x=>x.width).length}''') == 1
        all_projects.click()
        expect(page.get_by_role('heading', name='我的项目 (Project Portfolio)', exact=True)).to_be_visible()
        browser.close()
    assert not defects, defects

def test_dependencies_missing_projection_is_not_reported_as_satisfied(daep_server):
    """An ordinary same-project edge is real API data. Incomplete projection is explicitly simulated."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.set_default_timeout(15000)
            api = daep_server + '/api/v1'
            def call(method, path, body=None, token=None):
                result = page.request.fetch(api + path, method=method, data=body,
                    headers={'Authorization': 'Bearer ' + token} if token else {})
                assert result.ok, (method, path, result.status, result.text())
                return result.json()
            token = call('POST', '/auth/login', {'username': ADMIN_USERNAME, 'password': ADMIN_PASSWORD})['access_token']
            sid = uuid.uuid4().hex[:8]
            pid = call('POST', '/projects', {'name': 'Dependency projection ' + sid}, token)['id']
            rid = call('POST', '/requirements', {'project_id': pid, 'title': 'Dependency regression'}, token)['id']
            upstream = call('POST', '/tasks', {'requirement_id': rid, 'title': 'Upstream' + sid}, token)
            downstream = call('POST', '/tasks', {'requirement_id': rid, 'title': 'Downstream' + sid, 'dependencies': [upstream['id']]}, token)
            endpoint = '/projects/' + pid + '/tasks'
            before = {task['id']: task for task in call('GET', endpoint, token=token)}
            assert before[downstream['id']]['dependencies'] == [upstream['id']]
            assert before[upstream['id']]['status'] != 'DONE'
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server, wait_until='domcontentloaded')
            page.get_by_label('切换当前项目').select_option(pid)
            page.get_by_role('button', name='项目', exact=True).click()
            page.get_by_role('button', name='工作与看板', exact=True).click()
            page.get_by_role('button', name='依赖关系', exact=True).click()
            row = page.get_by_role('row').filter(has_text=downstream['title'])
            expect(row.get_by_text('阻塞中（未完成）', exact=True)).to_be_visible()
            # Deliberately drop only the referenced upstream task from a real API response.
            # This proves the browser fallback, not that the server ordinarily returns partial data.
            routed = []
            pattern = '**/api/v1/projects/' + pid + '/tasks'
            def simulate_incomplete_projection(route):
                response = route.fetch()
                rows = response.json()
                assert response.ok and any(task['id'] == upstream['id'] for task in rows)
                routed.append(True)
                route.fulfill(response=response, json=[task for task in rows if task['id'] != upstream['id']])
            page.route(pattern, simulate_incomplete_projection)
            refresh = page.get_by_role('button', name='刷新当前视图数据')
            refresh.click()
            expect(row.get_by_text('未核实依赖', exact=True)).to_be_visible()
            expect(row.get_by_text('已满足', exact=True)).to_have_count(0)
            expect(row.get_by_text('阻塞中（未完成）', exact=True)).to_have_count(0)
            assert routed
            expect(page.locator('svg[aria-label="任务依赖图"] rect').first).to_have_attribute('stroke', '#94A3B8')
            page.locator('svg[aria-label="任务依赖图"] rect').first.click()
            expect(page.get_by_role('dialog')).to_have_count(0)
            page.unroute(pattern, simulate_incomplete_projection)
            refresh.click()
            expect(row.get_by_text('阻塞中（未完成）', exact=True)).to_be_visible()
            after = {task['id']: task for task in call('GET', endpoint, token=token)}
            assert after[downstream['id']]['dependencies'] == before[downstream['id']]['dependencies']
            assert after[upstream['id']]['status'] == before[upstream['id']]['status']
        finally:
            browser.close()


def test_dense_tables_keep_scroll_and_controls_inside_the_page(daep_server):
    """Real API records, not DOM-injected tables. Intentional table-local horizontal scroll is allowed."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.set_default_timeout(15000)
            api = daep_server + '/api/v1'
            def call(method, path, body=None, token=None):
                resp = page.request.fetch(api + path, method=method, data=body,
                    headers={'Authorization': 'Bearer ' + token} if token else {})
                assert resp.ok, (method, path, resp.status, resp.text())
                return resp.json()
            token = call('POST', '/auth/login', {'username': ADMIN_USERNAME, 'password': ADMIN_PASSWORD})['access_token']
            user = call('GET', '/me', token=token)
            sid = uuid.uuid4().hex[:8]
            pid = call('POST', '/projects', {'name': 'Dense tables ' + sid}, token)['id']
            member_name = 'LongMember' + sid + 'M' * 72
            username = 'dense' + sid + 'u' * 75
            call('POST', '/members', {'name': member_name, 'username': username}, token)
            rid = call('POST', '/requirements', {'project_id': pid, 'title': 'Dense table requirement'}, token)['id']
            pre_title, task_title = 'Prerequisite' + sid + 'P' * 140, 'Dependent' + sid + 'T' * 140
            pre = call('POST', '/tasks', {'requirement_id': rid, 'title': pre_title}, token)
            call('POST', '/tasks', {'requirement_id': rid, 'title': task_title, 'dependencies': [pre['id']]}, token)
            notice = 'DeliveryNotice' + sid + 'N' * 165
            call('POST', '/messages', {'recipient_member_id': user['id'], 'project_id': pid, 'title': notice,
                                       'content': 'Synthetic table layout regression'}, token)
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server, wait_until='domcontentloaded')
            page.get_by_label('切换当前项目').select_option(pid)
            defects = []
            def measure(row, target, field_values, name, width, action=False):
                expect(row).to_be_visible()
                for value in field_values:
                    cell = row.get_by_role('cell', name=value, exact=True)
                    expect(cell).to_have_text(value)
                    field = cell.evaluate("""e=>{const c=e.getBoundingClientRect(),r=new Range();r.selectNodeContents(e);
                         return {outside:[...r.getClientRects()].filter(x=>x.width).some(x=>x.left<c.left-1||x.right>c.right+1),
                         scroll:e.scrollWidth,client:e.clientWidth}}""")
                    if field['outside'] or field['scroll']>field['client']+1:
                        defects.append((name,width,'cell-content',field))
                target.scroll_into_view_if_needed()
                v = target.evaluate("""(el, action)=>{
                    const wrapper = el.closest('table').parentElement, w=wrapper.getBoundingClientRect(), b=el.getBoundingClientRect();
                    const r=new Range();r.selectNodeContents(el);const rects=[...r.getClientRects()].filter(x=>x.width);
                    return {wrapperLeft:w.left,wrapperRight:w.right,wrapperWidth:wrapper.clientWidth,tableScrollWidth:wrapper.scrollWidth,
                        scrollLeft:wrapper.scrollLeft,documentWidth:document.documentElement.scrollWidth,viewport:innerWidth,
                        lines:rects.length,textInViewport:rects.every(x=>x.left>=Math.max(0,w.left,b.left)-1&&x.right<=Math.min(innerWidth,w.right,b.right)+1&&x.bottom<=b.bottom+1)};
                }""", action)
                print('DENSE_TABLE', name,width,json.dumps(v,ensure_ascii=False))
                if v['documentWidth']>width+1 or v['wrapperLeft']<-1 or v['wrapperRight']>width+1 or not v['textInViewport'] or (action and v['lines']!=1):
                    defects.append((name,width,'container/action',v))
            page.get_by_role('button',name=user['name'],exact=True).click()
            page.get_by_role('button',name='用户与租户',exact=True).click()
            user_row = page.get_by_role('row').filter(has_text=username)
            user_region = page.get_by_role('region',name='平台成员表格')
            expect(user_region).to_have_attribute('tabindex','0')
            for width in WIDTHS:
                page.set_viewport_size({'width':width,'height':900 if width!=390 else 844})
                detail = user_row.get_by_role('button',name='详情与管理',exact=True)
                measure(user_row, detail, (member_name, username), 'platform users', width, True)
                if width==390:
                    user_region.evaluate('el=>el.scrollLeft=0')
                    user_region.focus()
                    expect(user_region).to_be_focused()
                    user_region.press('ArrowRight')
                    for _ in range(20):
                        if user_region.evaluate('el=>el.scrollLeft')>0: break
                        page.wait_for_timeout(50)
                    assert user_region.evaluate('el=>el.scrollLeft')>0
                detail.click()
                dialog=page.get_by_role('dialog',name=member_name,exact=True)
                expect(dialog).to_be_visible()
                dialog.get_by_role('button',name='关闭窗口').click()
            page.set_viewport_size({'width':1440,'height':900})
            page.get_by_role('button',name='项目',exact=True).click()
            page.get_by_role('button',name='工作与看板',exact=True).click()
            page.get_by_role('button',name='依赖关系',exact=True).click()
            dep_row = page.get_by_role('row').filter(has_text=task_title)
            dep_region = page.get_by_role('region',name='阻塞依赖明细表格')
            expect(dep_region).to_have_attribute('tabindex','0')
            for width in WIDTHS:
                page.set_viewport_size({'width':width,'height':900 if width!=390 else 844})
                detail=dep_row.get_by_role('button',name='查看任务',exact=True)
                measure(dep_row,detail,(task_title,pre_title),'dependencies',width,True)
                if width==390:
                    dep_region.evaluate('el=>el.scrollLeft=0')
                    dep_region.focus()
                    expect(dep_region).to_be_focused()
                    dep_region.press('ArrowRight')
                    for _ in range(20):
                        if dep_region.evaluate('el=>el.scrollLeft')>0: break
                        page.wait_for_timeout(50)
                    assert dep_region.evaluate('el=>el.scrollLeft')>0
                detail.click()
                dialog=page.get_by_role('dialog',name=task_title,exact=True)
                expect(dialog).to_be_visible()
                dialog.get_by_role('button',name='关闭窗口').click()
            page.set_viewport_size({'width':1440,'height':900})
            page.get_by_role('button',name='收件箱',exact=True).click()
            expect(page.get_by_role('heading',name='收件箱',exact=True)).to_be_visible()
            page.locator('.mail-tabs').get_by_text('投递',exact=True).click()
            notification_row=page.get_by_role('row').filter(has_text=notice)
            for width in WIDTHS:
                page.set_viewport_size({'width':width,'height':900 if width!=390 else 844})
                measure(notification_row,notification_row.get_by_role('cell').last,(notice,),'notifications',width)
            assert not defects, defects
        finally:
            browser.close()
