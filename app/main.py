"""The FastAPI app: wiring, startup and the home page."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import db
from app.api import blank as blank_api
from app.api import charts as charts_api
from app.api import convert as convert_api
from app.api import inventory as inv
from app.api import patterns as patterns_api
from app.api import progress as progress_api
from app.api import reconvert as reconvert_api
from app.core.dmc import reference
from app.pages import blank as blank_pages
from app.pages import convert as convert_pages
from app.pages import inventory as inventory_pages
from app.pages import patterns as pattern_pages
from app.pages import reconvert as reconvert_pages
from app.pages import settings as settings_pages
from app.templating import APP_DIR, templates


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    conn = db.connect()
    try:
        db.migrate(conn)
    finally:
        conn.close()
    reference()  # load the DMC table once at startup
    yield


app = FastAPI(title="CrossStitched", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(inv.router)
app.include_router(convert_api.router)
app.include_router(patterns_api.router)
app.include_router(reconvert_api.router)
app.include_router(progress_api.router)
app.include_router(charts_api.router)
app.include_router(blank_api.router)
app.include_router(inventory_pages.router)
app.include_router(settings_pages.router)
app.include_router(convert_pages.router)
app.include_router(pattern_pages.router)
app.include_router(reconvert_pages.router)
app.include_router(blank_pages.router)

ERROR_TITLES = {404: "Not found", 413: "Too large", 422: "Something needs fixing"}


@app.exception_handler(HTTPException)
async def friendly_errors(request: Request, exc: HTTPException) -> Response:
    """Pages get a readable page; the JSON API keeps its JSON errors."""
    if request.url.path.startswith("/api/") or "text/html" not in request.headers.get("accept", ""):
        return await http_exception_handler(request, exc)
    context = {
        "title": ERROR_TITLES.get(exc.status_code, "Something went wrong"),
        "message": exc.detail,
    }
    return templates.TemplateResponse(request, "error.html", context, status_code=exc.status_code)


class Health(BaseModel):
    status: str
    dmc_shades: int


@app.get("/health")
def health() -> Health:
    return Health(status="ok", dmc_shades=len(reference()))
