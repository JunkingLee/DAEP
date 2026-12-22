import json
from pathlib import Path
import re

from fastapi import HTTPException
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.staticfiles import StaticFiles


_REVALIDATE = "no-cache"
_IMMUTABLE = "public, max-age=31536000, immutable"
_STATIC_SUFFIXES = {
    ".js", ".mjs", ".css", ".map", ".json", ".svg", ".png", ".jpg", ".jpeg", ".webp",
    ".avif", ".ico", ".gif", ".woff", ".woff2", ".ttf", ".otf", ".txt", ".webmanifest",
}
_HASHED_BUILD_FILE = re.compile(
    r"assets/([A-Za-z0-9_.-]+-[A-Za-z0-9_-]{8,}\.(?:js|mjs|css|woff2?|ttf|otf|svg|png|jpe?g|webp|avif|gif))"
)


def _immutable_assets(dist: Path) -> frozenset[str]:
    """Trust files recorded by this Vite build, not arbitrary hash-looking names."""
    try:
        manifest = json.loads((dist / ".vite" / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(manifest, dict):
        return frozenset()

    known: set[str] = set()
    for row in manifest.values():
        if not isinstance(row, dict):
            continue
        files = [row.get("file")]
        for key in ("css", "assets"):
            values = row.get(key)
            if isinstance(values, list):
                files.extend(values)
        for file in files:
            if isinstance(file, str):
                match = _HASHED_BUILD_FILE.fullmatch(file)
                if match:
                    known.add(match[1])
    return frozenset(known)


class DaepWebAssets(StaticFiles):
    def __init__(self, directory: Path, immutable: frozenset[str]) -> None:
        super().__init__(directory=directory)
        self.immutable = immutable

    async def get_response(self, path, scope):
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as error:
            if error.status_code == 404:
                raise HTTPException(404, "Not found", headers={"Cache-Control": "no-store"}) from error
            raise
        response.headers["Cache-Control"] = _IMMUTABLE if path in self.immutable else _REVALIDATE
        return response


def register_web_routes(app, dist_dir):
    """Register after API routes so the SPA fallback matches last."""
    dist = Path(dist_dir).resolve()
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", DaepWebAssets(assets, _immutable_assets(dist)), name="web-assets")

    def html():
        index = dist / "index.html"
        if not index.is_file():
            raise HTTPException(503, "Web application assets are not built", headers={"Cache-Control": "no-store"})
        return FileResponse(index, headers={"Cache-Control": _REVALIDATE})

    @app.get("/", include_in_schema=False)
    def web_app():
        return html()

    @app.get("/{path:path}", include_in_schema=False)
    def web_app_spa(path: str):
        parts = path.split("/")
        if parts[0] in {"api", "v2", "static", "assets"} or any(part.startswith(".") for part in parts):
            raise HTTPException(404, "Not found", headers={"Cache-Control": "no-store"})
        requested = (dist / path).resolve()
        if not requested.is_relative_to(dist):
            raise HTTPException(404, "Not found", headers={"Cache-Control": "no-store"})
        if requested.is_file():
            return FileResponse(requested, headers={"Cache-Control": _REVALIDATE})
        if requested.suffix.lower() in _STATIC_SUFFIXES:
            raise HTTPException(404, "Not found", headers={"Cache-Control": "no-store"})
        return html()
