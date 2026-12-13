from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


def register_web_routes(app, dist_dir):
    """Register after API routes so the SPA fallback matches last."""
    dist = Path(dist_dir).resolve()
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="web-assets")

    def index_file():
        index = dist / "index.html"
        if not index.is_file():
            raise HTTPException(503, "Web application assets are not built")
        return index

    @app.get("/", include_in_schema=False)
    def web_app():
        return FileResponse(index_file())

    @app.get("/{path:path}", include_in_schema=False)
    def web_app_spa(path: str):
        if path.partition("/")[0] in {"api", "v2", "static"}:
            raise HTTPException(404, "Not found")
        index = index_file()
        requested = (dist / path).resolve()
        if requested.is_relative_to(dist) and requested.is_file():
            return FileResponse(requested)
        return FileResponse(index)
