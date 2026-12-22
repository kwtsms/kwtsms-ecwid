"""FastAPI application entry point."""

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__  # single version source
from app.auth import require_session
from app.auth import router as auth_router
from app.config import get_settings
from app.database import init_db
from app.routers import gateway, logs, settings, templates, webhook
from app.routers.templates import seed_default_templates
from app.services.scheduler import start_scheduler, stop_scheduler
from app.utils.logger import get_logger

logger = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await init_db()
    await seed_default_templates()
    start_scheduler()
    await logger.info("Application started")
    yield
    # Shutdown
    stop_scheduler()
    await logger.info("Application stopped")


app = FastAPI(
    title="kwtSMS Ecwid Plugin",
    version=__version__,  # single version source (app.__version__)
    lifespan=lifespan,
)


class _RedactPayload(logging.Filter):
    """Keep the Ecwid login payload (a query parameter) out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"payload=[^&\s]+", "payload=***", a) if isinstance(a, str) else a for a in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactPayload())


# The page and the API share one origin, so there is no CORS middleware.
@app.middleware("http")
async def frame_policy(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = f"frame-ancestors {get_settings().ecwid_frame_ancestors}"
    return response


# Static files
static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

# Routers
app.include_router(webhook.router, prefix="/webhook")
app.include_router(auth_router, prefix="/auth")

# Everything under /api needs a session: add new API routers here, not on app.
api = APIRouter(prefix="/api", dependencies=[Depends(require_session)])
api.include_router(settings.router, prefix="/settings")
api.include_router(templates.router, prefix="/templates")
api.include_router(logs.router, prefix="/logs")
api.include_router(gateway.router, prefix="/gateway")
app.include_router(api)


@app.get("/health")
async def health_check():
    return {"status": "ok", "version": __version__}  # single version source


@app.get("/iframe")
async def iframe_page():
    index_path = static_dir / "iframe" / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return JSONResponse(status_code=404, content={"error": "Iframe page not found"})


@app.get("/privacy-policy")
async def privacy_policy():
    path = static_dir / "privacy-policy.html"
    if path.exists():
        return FileResponse(str(path))
    return JSONResponse(status_code=404, content={"error": "Not found"})
