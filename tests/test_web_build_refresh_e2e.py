"""Ordinary reload across two real Vite builds at one HTTP origin."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
from uuid import uuid4

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run browser acceptance tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
import uvicorn

from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, ROOT, daep_server


def actual_builds(tmp_path):
    web = ROOT / "web2.0"
    source = tmp_path / "source"
    shutil.copytree(web, source, ignore=shutil.ignore_patterns("node_modules", "dist", ".git"))
    govern = source / "src" / "views" / "GovernanceView.vue"
    original = govern.read_text(encoding="utf-8")
    assert "<template>" in original
    public_asset = source / "public" / "assets" / "unhashed-abcdef12.css"
    public_asset.parent.mkdir(parents=True, exist_ok=True)
    public_asset.write_text("/* copied public file; not a Vite content hash */\n", encoding="utf-8")

    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=DAEP Test", "-c",
            "user.email=ci@example.invalid", *args], cwd=source, text=True).strip()

    git("init", "-q")
    outputs = {}
    for label in ("A", "B"):
        govern.write_text(original.replace("<template>", '<template>\n  <span hidden data-release-fixture="'
                                          + label + '"></span>', 1), encoding="utf-8")
        if label == "A":
            git("add", ".")
        else:
            git("add", "src/views/GovernanceView.vue")
        git("commit", "-qm", f"Isolated build fixture {label}")
        revision = git("rev-parse", "HEAD")
        modules = source / "node_modules"
        if not modules.exists():
            modules.symlink_to(web / "node_modules", target_is_directory=True)
        out = tmp_path / label
        subprocess.run(["npm", "run", "build", "--", "--outDir", str(out)], cwd=source,
                       env={**os.environ, "DAEP_WEB_BUILD_REVISION": revision}, check=True, timeout=120)
        manifest = json.loads((out / ".vite" / "manifest.json").read_text(encoding="utf-8"))
        entry = manifest["index.html"]["file"]
        lazy = manifest["src/views/GovernanceView.vue"]["file"]
        outputs[label] = (out, revision, entry, lazy)
    return outputs


def test_same_browser_ordinary_refresh_loads_new_release_and_old_chunk_prompts(tmp_path, daep_server):
    # daep_server initializes the same isolated PostgreSQL test DB used by the
    # two actual app instances below. The dispatcher swaps releases at one
    # stable HTTP origin; it does not intercept or fabricate asset responses.
    from app.core.config import Settings
    from app.main import create_app

    builds = actual_builds(tmp_path)
    a_dir, a_sha, a_entry, a_lazy = builds["A"]
    b_dir, b_sha, b_entry, b_lazy = builds["B"]
    assert a_sha != b_sha and a_entry != b_entry and a_lazy != b_lazy
    assert not (b_dir / a_lazy).exists()

    def release(directory, revision):
        return create_app(Settings(web_dist=directory, revision=revision))

    apps = {"A": release(a_dir, a_sha), "B": release(b_dir, b_sha),
            "mixed": release(b_dir, a_sha), "unstamped": release(b_dir, None)}
    live = {"release": "A"}

    async def serving(scope, receive, send):
        await apps[live["release"]](scope, receive, send)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(serving, lifespan="off", log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            url = f"http://127.0.0.1:{port}"

            def signature(page, web, backend, entry):
                marker = page.get_by_test_id("web-build-status")
                expect(marker).to_have_attribute("data-web-revision", web)
                expect(marker).to_have_attribute("data-backend-revision", backend)
                expect(marker).to_have_attribute("data-web-asset", Path(entry).name)

            def governance(page):
                page.get_by_role("button", name="项目", exact=True).click()
                page.locator(".more-link").click()
                page.get_by_role("button", name="治理与门禁").click()

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                context = browser.new_context()
                try:
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded")
                    signature(page, a_sha, a_sha, a_entry)
                    expect(page.get_by_test_id("web-build-mismatch")).to_have_count(0)
                    for path in ("/", "/index.html", "/inside/project"):
                        res = page.request.get(url + path)
                        assert res.ok and res.headers["cache-control"] == "no-cache"
                        assert f"/{a_entry}" in res.text()
                    res = page.request.get(url + "/" + a_entry)
                    assert res.ok and "immutable" in res.headers["cache-control"]
                    res = page.request.get(url + "/assets/unhashed-abcdef12.css")
                    assert res.ok and res.headers["cache-control"] == "no-cache"
                    for path in ("/assets/missing-AbC12345.js", "/missing.js", "/.vite/manifest.json"):
                        res = page.request.get(url + path)
                        assert res.status == 404 and not res.headers["content-type"].startswith("text/html")

                    page.locator("#login-username").fill(ADMIN_USERNAME)
                    page.locator("#login-password").fill(ADMIN_PASSWORD)
                    page.get_by_role("button", name="登录并进入平台").click()
                    expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible()
                    credential = page.evaluate("localStorage.getItem('daep.web.access_token')")
                    assert credential
                    new_project = page.request.post(url + "/api/v1/projects",
                        headers={"Authorization": "Bearer " + credential},
                        data={"name": f"Cache build runtime {uuid4().hex[:8]}"})
                    assert new_project.ok, new_project.text()
                    target = new_project.json()["id"]

                    old_tab = context.new_page()
                    old_tab.goto(url, wait_until="domcontentloaded")
                    old_tab.get_by_label("切换当前项目").select_option(target)
                    signature(old_tab, a_sha, a_sha, a_entry)
                    old_tab.evaluate("""() => {
                        window.__oldDaepDocument = true;
                        localStorage.setItem('daep.cache.browser-fixture', 'keep');
                    }""")
                    live["release"] = "B"

                    with old_tab.expect_response(lambda r: r.url == url + "/" + a_lazy) as missing:
                        governance(old_tab)
                    assert missing.value.status == 404
                    assert not missing.value.headers["content-type"].startswith("text/html")
                    expect(old_tab.get_by_test_id("web-asset-refresh-notice")).to_be_visible()
                    signature(old_tab, a_sha, b_sha, a_entry)
                    expect(old_tab.get_by_test_id("web-build-mismatch")).to_be_visible()
                    assert old_tab.evaluate("window.__oldDaepDocument") is True
                    assert old_tab.evaluate("localStorage.getItem('daep.web.access_token')") == credential
                    assert old_tab.evaluate("localStorage.getItem('daep.cache.browser-fixture')") == "keep"

                    # Same Chromium context and ordinary reload; cache is untouched.
                    page.reload(wait_until="domcontentloaded")
                    signature(page, b_sha, b_sha, b_entry)
                    expect(page.get_by_test_id("web-build-mismatch")).to_have_count(0)
                    assert page.evaluate("localStorage.getItem('daep.web.access_token')") == credential
                    page.get_by_label("切换当前项目").select_option(target)
                    governance(page)
                    expect(page.locator('[data-release-fixture="B"]')).to_have_count(1)
                    expect(page.get_by_test_id("web-asset-refresh-notice")).to_have_count(0)

                    live["release"] = "mixed"
                    page.reload(wait_until="domcontentloaded")
                    signature(page, b_sha, a_sha, b_entry)
                    expect(page.get_by_test_id("web-build-mismatch")).to_be_visible()
                    expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible()
                    live["release"] = "unstamped"
                    page.reload(wait_until="domcontentloaded")
                    signature(page, b_sha, "unknown", b_entry)
                    expect(page.get_by_test_id("web-build-mismatch")).to_have_count(0)
                    expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible()

                    # A slow version probe is independent of restoring the user.
                    held = []
                    page.route(url + "/health", lambda route: held.append(route))
                    page.reload(wait_until="domcontentloaded")
                    expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=6000)
                    signature(page, b_sha, "unknown", b_entry)
                    assert held
                    assert "authorization" not in held[0].request.headers
                    assert "cookie" not in held[0].request.headers
                    page.unroute_all(behavior="ignoreErrors")
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
