"""The FastAPI app: wiring, startup and the home page."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import db
from app.api import inventory as inv
from app.core.dmc import reference
from app.pages import inventory as inventory_pages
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
app.include_router(inventory_pages.router)
app.include_router(settings_pages.router)


class Health(BaseModel):
    status: str
    dmc_shades: int


@app.get("/health")
def health() -> Health:
    return Health(status="ok", dmc_shades=len(reference()))


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html", {"shade_count": len(reference())})
