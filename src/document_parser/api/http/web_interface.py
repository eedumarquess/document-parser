"""The web interface: static files served by the API itself, so the browser sees a single origin."""

import mimetypes
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

_DIRECTORY = Path(__file__).parent / "web"
_HEADERS = {
    # Nothing from outside, and no HTML or script that came from a document could run.
    "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self' blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    # The browser asks if the file changed: an update never mixes old and new modules.
    "cache-control": "no-cache",
}


class _WebFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers.update(_HEADERS)
        return response


def add_web_interface(app: FastAPI) -> None:
    """Only `/` and `/static`: a mount at the root would answer for the routes of the API."""
    # Windows takes the types from the registry, and browsers refuse a module that is not JavaScript.
    mimetypes.add_type("text/javascript", ".js")
    files = _WebFiles(directory=_DIRECTORY)
    app.mount("/static", files)

    @app.get("/", include_in_schema=False)
    async def index(request: Request) -> Response:
        return await files.get_response("index.html", request.scope)
