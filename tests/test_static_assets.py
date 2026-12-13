from pathlib import Path
import re
from fastapi.testclient import TestClient
from app.main import app
ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)

def test_app_factory_isolates_services_routes_and_origins(tmp_path):
    from app.core.config import Settings
    from app.main import create_app

    origin = "https://example.test"
    (tmp_path / "index.html").write_text("isolated frontend")
    settings = Settings(web_dist=tmp_path, cors_origins=(origin,))
    route_count = len(app.routes)
    isolated = create_app(settings)
    assert isolated.state.services.actor is not app.state.services.actor
    assert isolated.state.services.workflow is not app.state.services.workflow
    assert len(app.routes) == route_count
    response = TestClient(isolated).get("/", headers={"Origin": origin})
    assert response.text == "isolated frontend"
    assert response.headers["access-control-allow-origin"] == origin


def test_web2_is_the_only_frontend_and_old_web_tree_is_removed():
    assert (ROOT / "web2.0" / "src" / "main.ts").is_file()
    assert not (ROOT / "web").exists()
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY web2.0" in dockerfile and "COPY web " not in dockerfile

def test_vite_build_uses_root_base_and_api_proxy():
    vite = (ROOT / "web2.0" / "vite.config.ts").read_text(encoding="utf-8")
    assert "base: '/'" in vite and "'/api'" in vite and "'/static'" not in vite
    html = (ROOT / "web2.0" / "index.html").read_text(encoding="utf-8")
    assert 'src="/src/main.ts"' in html

def test_root_serves_web2_build_or_reports_missing_build():
    response = client.get("/")
    if (ROOT / "web2.0" / "dist" / "index.html").is_file():
        assert response.status_code == 200 and "DAEP" in response.text
    else:
        assert response.status_code == 503
        assert response.json()["detail"] == "Web application assets are not built"

def test_web2_assets_are_mounted_at_root_without_v2_prefix(tmp_path):
    from fastapi import FastAPI
    from app.api.system.web import register_web_routes

    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("test asset")
    (tmp_path / "index.html").write_text("test index")
    (tmp_path / "favicon.ico").write_bytes(b"icon")
    web = FastAPI()
    register_web_routes(web, tmp_path)
    browser = TestClient(web)
    assert browser.get("/assets/app.js").text == "test asset"
    assert browser.get("/assets/missing.js").status_code == 404
    assert browser.get("/v2/assets/app.js").status_code == 404
    assert browser.get("/favicon.ico").content == b"icon"
    assert browser.get("/projects/example").text == "test index"
    assert browser.get("/api/unknown").status_code == 404

def test_old_dashboard_and_v2_entrypoints_are_not_served():
    assert client.get("/v2/").status_code == 404
    assert client.get("/static/agents.js").status_code == 404

def test_static_frontend_fallback_does_not_intercept_api_routes():
    assert client.get("/health").json().get("status") == "ok"
    assert client.get("/readyz").status_code == 200
    assert client.get("/api/v2/projects").status_code == 404
    assert client.get("/api/not-a-real-endpoint").status_code == 404

def test_frontend_api_contract_remains_on_api_v1():
    store = (ROOT / "web2.0" / "src" / "store" / "appStore.ts").read_text(encoding="utf-8")
    assert "/api/v1/" in store
    api_sources = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "app" / "api").rglob("*.py"))
    assert "@app.get('/api/v1" in api_sources and "@app.post('/api/v1" in api_sources

def test_readme_svg_assets_are_well_formed_xml():
    import xml.etree.ElementTree as ET
    svg_files = sorted((ROOT / "docs" / "images").glob("*.svg"))
    assert svg_files
    for svg_file in svg_files:
        assert ET.parse(svg_file).getroot().tag == "{http://www.w3.org/2000/svg}svg"

def test_readme_svg_references_resolve_to_existing_assets():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for target in re.findall(r"docs/images/([A-Za-z0-9_.-]+\.svg)", readme):
        assert (ROOT / "docs" / "images" / target).is_file(), target
