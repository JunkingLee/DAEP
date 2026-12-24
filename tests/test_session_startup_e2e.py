"""Chromium startup coverage against isolated DAEP; injected faults stay in the page."""
import json
import os
import re
from uuid import uuid4

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run browser acceptance tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright

from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


KEY = "daep.web.access_token"


def login_token(page, api, username=ADMIN_USERNAME, password=ADMIN_PASSWORD):
    res = page.request.post(api + "/auth/login", data={"username": username, "password": password})
    assert res.ok, res.text()
    return res.json()["access_token"]


def restore(page, token, script=""):
    page.add_init_script(f"localStorage.setItem({json.dumps(KEY)}, {json.dumps(token)});\n" + script)


def stored(page):
    return page.evaluate("(key) => localStorage.getItem(key)", KEY)


def post(page, api, token, path, body):
    res = page.request.post(api + path, headers={"Authorization": "Bearer " + token}, data=body)
    assert res.ok, res.text()
    return res.json()


def switcher(page):
    return page.get_by_role("combobox", name="切换当前项目")


def test_restore_profile_body_timeout_is_cancelled_and_retries_without_relogin(daep_server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            token = login_token(page, daep_server + "/api/v1")
            restore(page, token, """
              const native = window.fetch.bind(window);
              window.__holdProfileBody = true;
              window.fetch = async (input, init) => {
                const path = new URL(input, location.href).pathname;
                const res = await native(input, init);
                if (path !== '/api/v1/me' || !window.__holdProfileBody || !res.ok) return res;
                return new Proxy(res, {get(target, key) {
                  if (key === 'json') return () => {
                    document.documentElement.dataset.profileBodyStarted = 'true';
                    return new Promise((_, reject) => {
                      const abort = () => {
                        window.__profileBodyAborted = true;
                        reject(new DOMException('Aborted', 'AbortError'));
                      };
                      if (init.signal.aborted) abort();
                      else init.signal.addEventListener('abort', abort, {once: true});
                    });
                  };
                  return Reflect.get(target, key, target);
                }});
              };
            """)
            page.goto(daep_server, wait_until="domcontentloaded")
            expect(page.locator("html")).to_have_attribute("data-profile-body-started", "true", timeout=8000)
            expect(switcher(page)).to_have_count(0)
            retry = page.get_by_role("button", name="重新验证会话", exact=True)
            expect(retry).to_be_visible(timeout=13000)
            assert page.evaluate("window.__profileBodyAborted")
            assert stored(page) == token
            page.evaluate("window.__holdProfileBody = false")
            with page.expect_response(lambda r: r.url.endswith("/api/v1/me") and r.status == 200):
                retry.click()
            expect(switcher(page)).to_be_visible(timeout=10000)
            expect(retry).to_have_count(0)
        finally:
            browser.close()


@pytest.mark.parametrize("fault", ["unauthorized", "network", "unavailable"])
def test_restore_network_errors_are_not_credential_expiration(daep_server, fault):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            token = login_token(page, daep_server + "/api/v1")
            restore(page, token)
            def fail(route):
                if fault == "network":
                    route.abort("internetdisconnected")
                else:
                    route.fulfill(status=401 if fault == "unauthorized" else 503,
                                  json={"detail": "isolated-fault-details-not-for-display"})
            page.route(re.compile(r"/api/v1/me$"), fail)
            page.goto(daep_server, wait_until="domcontentloaded")
            if fault == "unauthorized":
                expect(page.locator("#login-username")).to_be_visible()
                assert stored(page) is None
            else:
                expect(page.get_by_role("button", name="重新验证会话", exact=True)).to_be_visible()
                expect(page.get_by_text("isolated-fault-details-not-for-display")).to_have_count(0)
                assert stored(page) == token
                page.get_by_role("button", name="改用其他账号", exact=True).click()
                expect(page.locator("#login-username")).to_be_visible()
                assert stored(page) is None
        finally:
            browser.close()


def test_hung_inbox_and_slow_project_do_not_block_shell_or_publish_old_project_data(daep_server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            api = daep_server + "/api/v1"
            token = login_token(page, api)
            suffix = uuid4().hex[:8]

            def project(tag):
                pid = post(page, api, token, "/projects", {"name": f"{tag} startup {suffix}"})["id"]
                rid = post(page, api, token, "/requirements",
                           {"project_id": pid, "title": f"{tag} startup requirement"})["id"]
                title = f"{tag} startup task {suffix}"
                post(page, api, token, "/tasks", {"requirement_id": rid, "title": title})
                return pid, title

            first, first_task = project("First")
            second, second_task = project("Second")
            restore(page, token, """
              const native = window.fetch.bind(window);
              const tasks = """ + json.dumps(f"/api/v1/projects/{first}/tasks") + """;
              window.__inboxCalls = 0;
              window.__allowInbox = false;
              const NativeSocket = window.WebSocket;
              window.WebSocket = class extends NativeSocket {
                constructor(...args) {
                  super(...args);
                  window.__startupSocket = this;
                }
              };
              window.fetch = async (input, init) => {
                const path = new URL(input, location.href).pathname;
                if (path === '/api/v1/me/notifications') window.__inboxCalls++;
                if (path === '/api/v1/me/notifications' && !window.__allowInbox) {
                  document.documentElement.dataset.inboxHeld = 'true';
                  return new Promise((_, reject) => {
                    const abort = () => {
                      window.__inboxAborted = true;
                      reject(new DOMException('Aborted', 'AbortError'));
                    };
                    if (init.signal.aborted) abort();
                    else init.signal.addEventListener('abort', abort, {once: true});
                  });
                }
                if (path === tasks && !window.__releaseTasks) {
                  const res = await native(input, {...init, signal: undefined});
                  return new Promise(resolve => {
                    window.__releaseTasks = () => resolve(res);
                    document.documentElement.dataset.projectTasksHeld = 'true';
                  });
                }
                return native(input, init);
              };
            """)
            page.goto(daep_server, wait_until="domcontentloaded")
            picker = switcher(page)
            expect(picker.locator(f'option[value="{first}"]')).to_have_count(1, timeout=8000)
            if picker.input_value() != first:
                picker.select_option(first)
            expect(page.locator("html")).to_have_attribute("data-project-tasks-held", "true", timeout=8000)
            expect(page.get_by_test_id("startup-projectWork")).to_be_visible()
            expect(page.locator("html")).to_have_attribute("data-inbox-held", "true", timeout=8000)
            page.evaluate("""() => {
                const socket = window.__startupSocket;
                for (let i = 0; i < 3; i++) socket.dispatchEvent(new MessageEvent('message', {
                    data: JSON.stringify({type: 'notification', message: {title: 'Isolated notification push'}}),
                }));
            }""")
            assert page.evaluate("window.__inboxCalls") == 1
            picker.select_option(second)
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            expect(page.get_by_text(second_task, exact=True)).to_be_visible(timeout=9000)
            page.evaluate("async () => { window.__releaseTasks(); await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }")
            expect(picker).to_have_value(second)
            expect(page.get_by_text(first_task, exact=True)).to_have_count(0)
            page.get_by_role("button", name="工作台", exact=True).click()
            inbox = page.get_by_test_id("startup-inbox")
            retry = inbox.get_by_role("button", name="重试", exact=True)
            expect(retry).to_be_visible(timeout=16000)
            assert page.evaluate("window.__inboxAborted")
            assert stored(page) == token
            page.evaluate("window.__allowInbox = true")
            with page.expect_response(lambda r: "/api/v1/me/notifications?" in r.url and r.status == 200):
                retry.click()
            expect(inbox).to_have_count(0)
            assert page.evaluate("window.__inboxCalls") >= 2
        finally:
            browser.close()


def test_previous_session_late_projects_do_not_populate_new_account(daep_server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            api = daep_server + "/api/v1"
            admin = login_token(page, api)
            password = f"Test-session-{uuid4().hex}"
            suffix = uuid4().hex[:8]

            def seed(tag):
                username = f"{tag}-{suffix}"
                member = post(page, api, admin, "/members",
                              {"name": username, "username": username, "password": password})
                pid = post(page, api, admin, "/projects", {"name": f"{tag} startup {suffix}"})["id"]
                post(page, api, admin, f"/projects/{pid}/members", {"member_id": member["id"], "role": "member"})
                return username, pid

            first, a = seed("startup-old")
            second, b = seed("startup-new")
            token = login_token(page, api, first, password)
            restore(page, token, """
              const native = window.fetch.bind(window);
              let hold = true;
              window.fetch = async (input, init) => {
                if (new URL(input, location.href).pathname !== '/api/v1/projects' || !hold) {
                  return native(input, init);
                }
                hold = false;
                const res = await native(input, {...init, signal: undefined});
                return new Promise(resolve => {
                  window.__releaseProjects = () => resolve(res);
                  document.documentElement.dataset.previousProjectsHeld = 'true';
                });
              };
            """)
            page.goto(daep_server, wait_until="domcontentloaded")
            expect(page.locator("html")).to_have_attribute("data-previous-projects-held", "true", timeout=8000)
            page.get_by_role("button", name=first, exact=True).click()
            page.get_by_role("button", name="退出登录", exact=True).click()
            expect(page.locator("#login-username")).to_be_visible()
            assert stored(page) is None
            page.locator("#login-username").fill(second)
            page.locator("#login-password").fill(password)
            page.get_by_role("button", name="登录并进入平台", exact=True).click()
            picker = switcher(page)
            b_option = picker.locator(f'option[value="{b}"]')
            expect(b_option).to_have_count(1, timeout=12000)
            page.evaluate("async () => { window.__releaseProjects(); await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }")
            expect(picker.locator(f'option[value="{a}"]')).to_have_count(0)
            expect(b_option).to_have_count(1)
            expect(page.get_by_role("button", name=second, exact=True)).to_be_visible()
            assert stored(page) and stored(page) != token
        finally:
            browser.close()


def test_initial_login_project_invalid_response_keeps_agent_page_usable_and_projects_can_retry(daep_server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            api = daep_server + "/api/v1"
            admin = login_token(page, api)
            pid = post(page, api, admin, "/projects", {"name": f"Startup-retry {uuid4().hex[:8]}"})["id"]
            failed = False

            def hold_first(route):
                nonlocal failed
                if not failed:
                    failed = True
                    route.fulfill(status=200, content_type="text/html", body="<html>Proxy placeholder</html>")
                else:
                    route.continue_()

            page.route(re.compile(r"/api/v1/projects$"), hold_first)
            page.goto(daep_server, wait_until="domcontentloaded")
            page.locator("#login-username").fill(ADMIN_USERNAME)
            page.locator("#login-password").fill(ADMIN_PASSWORD)
            page.get_by_role("button", name="登录并进入平台", exact=True).click()
            project_status = page.get_by_test_id("startup-projects")
            retry = project_status.get_by_role("button", name="重试", exact=True)
            expect(retry).to_be_visible(timeout=12000)
            expect(switcher(page)).to_be_disabled()
            expect(switcher(page).locator("option")).to_have_text("项目列表加载失败")
            assert stored(page)
            page.get_by_role("button", name="Agent", exact=True).click()
            expect(page.get_by_role("heading", name="我的 Agent", exact=True)).to_be_visible(timeout=10000)
            page.get_by_role("button", name="工作台", exact=True).click()
            retry.click()
            expect(switcher(page).locator(f'option[value="{pid}"]')).to_have_count(1, timeout=10000)
            expect(project_status).to_have_count(0)
        finally:
            browser.close()


def test_same_project_retry_keeps_new_data_when_old_partial_request_arrives(daep_server):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            api = daep_server + "/api/v1"
            token = login_token(page, api)
            suffix = uuid4().hex[:8]
            pid = post(page, api, token, "/projects", {"name": f"Retry-before-late {suffix}"})["id"]
            rid = post(page, api, token, "/requirements",
                       {"project_id": pid, "title": f"Retry requirement {suffix}"})["id"]
            old_title = f"Original task {suffix}"
            new_title = f"Recent task {suffix}"
            post(page, api, token, "/tasks", {"requirement_id": rid, "title": old_title})
            restore(page, token, """
              const native = window.fetch.bind(window);
              const tasks = """ + json.dumps(f"/api/v1/projects/{pid}/tasks") + """;
              let holding = true;
              window.fetch = async (input, init) => {
                if (new URL(input, location.href).pathname !== tasks || !holding) return native(input, init);
                holding = false;
                const res = await native(input, {...init, signal: undefined});
                window.__heldTasks = (await res.clone().json()).map(item => item.title);
                const tracked = new Proxy(res, {get(target, key) {
                  if (key === 'json') return async () => {
                    const data = await target.json();
                    document.documentElement.dataset.lateTaskBodyRead = 'true';
                    return data;
                  };
                  return Reflect.get(target, key, target);
                }});
                return new Promise(resolve => {
                  window.__releaseOriginal = () => resolve(tracked);
                  document.documentElement.dataset.oldTaskResponseHeld = 'true';
                });
              };
            """)
            first = True

            def fail_first_members(route):
                nonlocal first
                if first:
                    first = False
                    route.fulfill(status=503, json={"detail": "isolated first members failure"})
                else:
                    route.continue_()

            page.route(re.compile(rf"/api/v1/projects/{pid}/members$"), fail_first_members)
            page.goto(daep_server, wait_until="domcontentloaded")
            picker = switcher(page)
            expect(picker.locator(f'option[value="{pid}"]')).to_have_count(1, timeout=10000)
            if picker.input_value() != pid:
                picker.select_option(pid)
            expect(page.locator("html")).to_have_attribute("data-old-task-response-held", "true", timeout=8000)
            assert page.evaluate("window.__heldTasks") == [old_title]
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            gate = page.get_by_test_id("startup-projectWork")
            retry = gate.get_by_role("button", name="重试", exact=True)
            expect(retry).to_be_visible(timeout=10000)
            post(page, api, token, "/tasks", {"requirement_id": rid, "title": new_title})
            retry.click()
            expect(page.get_by_text(new_title, exact=True)).to_be_visible()
            page.evaluate("window.__releaseOriginal()")
            expect(page.locator("html")).to_have_attribute("data-late-task-body-read", "true", timeout=8000)
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            expect(page.get_by_text(old_title, exact=True)).to_be_visible()
            expect(page.get_by_text(new_title, exact=True)).to_be_visible()
        finally:
            browser.close()


def test_self_registration_is_opt_in_and_returns_to_sign_in(daep_server):
    """Real sign-in page and Chromium, controlled public API responses; no real accounts created."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            config = {"enabled": False}
            status = [409]
            captured = []
            login_requests = []
            page.on("request", lambda req: login_requests.append(req.method) if req.url.endswith("/auth/login") else None)
            def register(route):
                req = route.request
                assert req.method == "POST" and "authorization" not in req.headers
                captured.append(req.post_data_json)
                code = status[0]
                route.fulfill(status=code, json={"registered": True, "username": "ab"} if code == 201
                              else {"detail": "SENSITIVE_SERVER_DIAGNOSTIC"})
            page.route("**/api/v1/auth/register", register)
            cfg = "**/api/v1/auth/registration-config"
            page.route(cfg, lambda route: route.fulfill(status=200, json=config))
            with page.expect_response(lambda r: r.url.endswith("/registration-config")):
                page.goto(daep_server)
            entry = page.get_by_role("button", name="注册账号", exact=True)
            expect(entry).to_have_count(0)
            expect(page.get_by_role("button", name="登录并进入平台")).to_be_enabled()
            config["enabled"] = True
            page.reload()
            entry.click()
            expect(page.get_by_label("姓名")).to_be_focused()
            name = "员" * 120
            page.get_by_label("姓名").fill("  " + name + "  ")
            page.get_by_label("新账号", exact=True).fill(" AB ")
            password = " mixed-test-password "
            page.get_by_label("新密码", exact=True).fill("short")
            create = page.get_by_role("button", name="创建账号")
            create.click()
            expect(page.get_by_role("alert")).to_contain_text("密码长度")
            assert not captured
            page.get_by_label("新密码", exact=True).fill(password)
            page.get_by_label("姓名").fill(name + "员")
            create.click()
            expect(page.get_by_role("alert")).to_contain_text("密码长度")
            assert not captured
            page.get_by_label("姓名").fill("  " + name + "  ")
            page.get_by_label("新账号", exact=True).fill("A")
            create.click()
            expect(page.get_by_role("alert")).to_contain_text("密码长度")
            assert not captured
            page.get_by_label("新账号", exact=True).fill(" AB ")
            create.click()
            expect(page.get_by_role("alert")).to_contain_text("无法使用此账号")
            expect(page.get_by_text("SENSITIVE_SERVER_DIAGNOSTIC")).to_have_count(0)
            status[0] = 201
            create.click()
            expect(page.get_by_role("status").filter(has_text="注册成功")).to_be_visible()
            expect(page.get_by_label("账号", exact=True)).to_have_value("ab")
            expect(page.get_by_label("密码", exact=True)).to_have_value("")
            assert captured == [{"name": name, "username": "ab", "password": password}] * 2
            assert stored(page) is None and not login_requests
            entry.click()
            page.get_by_label("姓名").fill("内网员工")
            page.get_by_label("新账号", exact=True).fill("ab")
            page.get_by_label("新密码", exact=True).fill(password)
            status[0] = 403
            create.click()
            expect(page.get_by_role("status").filter(has_text="未开放注册")).to_be_visible()
            expect(entry).to_have_count(0)
            expect(page.get_by_role("button", name="登录并进入平台")).to_be_enabled()
        finally:
            browser.close()


def test_real_intranet_registration_then_password_login():
    """Real Chromium -> Uvicorn -> PostgreSQL, no mocked endpoint.

    The loopback peer and explicit source header model an overwriting trusted
    ingress in this isolated lab. This is not an enterprise-network ACL test.
    """
    import socket
    import subprocess
    import sys
    import time
    import urllib.error
    import urllib.request
    from pathlib import Path

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update({
        # Match the existing session fixture credentials; its DB is shared in
        # CI but this process and browser contexts are independent.
        "DAEP_ADMIN_TOKEN": "browser-e2e-admin-token-" + "x" * 40,
        "DAEP_WORKER_TOKEN": "browser-e2e-worker-token-" + "y" * 40,
        "DAEP_BOOTSTRAP_ADMIN_PASSWORD": ADMIN_PASSWORD,
        "DAEP_SELF_REGISTRATION_ENABLED": "true",
        "DAEP_SELF_REGISTRATION_TENANT": "tenant-default",
        "DAEP_SELF_REGISTRATION_MODE": "proxy",
        "DAEP_SELF_REGISTRATION_CLIENT_CIDRS": "10.91.46.0/24",
        "DAEP_SELF_REGISTRATION_TRUSTED_PROXIES": "127.0.0.1",
    })
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=Path(__file__).resolve().parents[1], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"isolated registration Uvicorn exited: {process.returncode}")
            try:
                with urllib.request.urlopen(server + "/readyz", timeout=2) as response:
                    if response.status == 200:
                        break
            except (urllib.error.URLError, TimeoutError, OSError):
                time.sleep(0.3)
        else:
            raise RuntimeError("isolated registration server never became ready")

        user = "browser-reg-" + uuid4().hex[:12]
        password = "local-browser-fixture-passphrase"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                denied = browser.new_page()
                with denied.expect_response(lambda r: r.url.endswith("/api/v1/auth/registration-config")) as resp:
                    denied.goto(server, wait_until="domcontentloaded")
                assert resp.value.json() == {"enabled": False}
                expect(denied.get_by_role("button", name="注册账号", exact=True)).to_have_count(0)
                rejected = denied.request.post(server + "/api/v1/auth/register", data={
                    "name": "Blocked", "username": user, "password": password})
                assert rejected.status == 403
                denied.close()

                # The browser's request header models what a trusted proxy
                # would overwrite at its dedicated intranet ingress.
                context = browser.new_context(extra_http_headers={"X-DAEP-Client-IP": "10.91.46.21"})
                page = context.new_page()
                with page.expect_response(lambda r: r.url.endswith("/api/v1/auth/registration-config")) as resp:
                    page.goto(server, wait_until="domcontentloaded")
                assert resp.value.json() == {"enabled": True}
                page.get_by_role("button", name="注册账号", exact=True).click()
                page.get_by_label("姓名", exact=True).fill("真实浏览器注册")
                page.get_by_label("新账号", exact=True).fill(user.upper())
                page.get_by_label("新密码", exact=True).fill(password)
                with page.expect_response(lambda r: r.url.endswith("/api/v1/auth/register")
                                          and r.request.method == "POST") as done:
                    page.get_by_role("button", name="创建账号", exact=True).click()
                assert done.value.status == 201, done.value.text()
                assert done.value.json() == {"registered": True, "username": user}
                expect(page.get_by_text("注册成功。请使用新账号和密码登录。", exact=True)).to_be_visible()
                expect(page.locator("#login-username")).to_be_visible()
                assert stored(page) is None  # successful registration is not login
                expect(page.locator("#login-username")).to_have_value(user)
                page.locator("#login-password").fill(password)
                with page.expect_response(lambda r: r.url.endswith("/api/v1/auth/login")
                                          and r.request.method == "POST") as login:
                    page.get_by_role("button", name="登录并进入平台", exact=True).click()
                assert login.value.status == 200, login.value.text()
                expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)
                token = stored(page)
                assert token
                auth = {"Authorization": "Bearer " + token}
                profile = page.request.get(server + "/api/v1/me", headers=auth)
                assert profile.status == 200 and profile.json()["role"] == "member"
                projects = page.request.get(server + "/api/v1/projects", headers=auth)
                assert projects.status == 200 and projects.json() == []
                forbidden = page.request.post(server + "/api/v1/members", headers=auth, data={"name": "Forbidden"})
                assert forbidden.status == 403
                context.close()
            finally:
                browser.close()
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
