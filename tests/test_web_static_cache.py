import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.system.web import register_web_routes


def test_spa_cache_headers_are_explicit_and_only_manifest_assets_are_immutable(tmp_path):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    manifest = dist / ".vite" / "manifest.json"
    assets.mkdir(parents=True)
    manifest.parent.mkdir()
    (dist / "index.html").write_text('<script type="module" src="/assets/app-aBcD1234.js"></script>', encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    for file in ("app-aBcD1234.js", "style-1234aBcD.css", "other-1234aBcD.css", "debug.js"):
        (assets / file).write_text("/* isolated asset */", encoding="utf-8")
    manifest.write_text(json.dumps({"index.html": {
        "file": "assets/app-aBcD1234.js",
        "css": ["assets/style-1234aBcD.css"],
        "assets": ["assets/debug.js"],
    }}), encoding="utf-8")
    application = FastAPI()
    register_web_routes(application, dist)
    client = TestClient(application)

    for path in ("/", "/index.html", "/project/example", "/favicon.svg"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
    for path in ("/assets/app-aBcD1234.js", "/assets/style-1234aBcD.css"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
        cached = client.get(path, headers={"If-None-Match": response.headers["etag"]})
        assert cached.status_code == 304
        assert "immutable" in cached.headers["cache-control"]
    for path in ("/assets/other-1234aBcD.css", "/assets/debug.js"):
        assert client.get(path).headers["cache-control"] == "no-cache"
    for path in ("/assets/missing-aBcD1234.js", "/missing.js", "/api/no-route", "/.vite/manifest.json"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
        assert not response.headers["content-type"].startswith("text/html")


def test_invalid_or_missing_build_manifest_does_not_grant_immutable_policy(tmp_path):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    manifest = dist / ".vite" / "manifest.json"
    assets.mkdir(parents=True)
    manifest.parent.mkdir()
    (assets / "app-aBcD1234.js").write_text("/* output copied without manifest */", encoding="utf-8")
    manifest.write_text("broken JSON", encoding="utf-8")
    for invalid in (True, False):
        if not invalid:
            manifest.unlink()
        application = FastAPI()
        register_web_routes(application, dist)
        client = TestClient(application)
        response = client.get("/assets/app-aBcD1234.js")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
        assert client.get("/").status_code == 503
