"""Serves the built React SPA from the same origin (ADR-0006).

Real files under the dist directory are served as-is. Any other GET outside the
reserved `/api` and `/hooks` prefixes returns index.html so client-side routes work.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

RESERVED_PREFIXES = frozenset({"api", "hooks"})

PLACEHOLDER_HTML = """<!doctype html>
<html lang="en">
  <head><meta charset="utf-8"><title>AutoWorkflows</title></head>
  <body>
    <h1>AutoWorkflows</h1>
    <p>The frontend has not been built. Run <code>npm run build</code>
    in <code>frontend/</code>.</p>
  </body>
</html>
"""


def install_spa(app: FastAPI, dist_dir: Path) -> None:
    root = dist_dir.resolve()
    index = root / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> Response:
        if full_path.split("/", 1)[0] in RESERVED_PREFIXES:
            raise HTTPException(status_code=404)
        if not index.is_file():
            return HTMLResponse(PLACEHOLDER_HTML)
        candidate = (root / full_path).resolve() if full_path else index
        if candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index)
