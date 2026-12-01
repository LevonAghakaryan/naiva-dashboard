import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.routers import (
    analytics_api,
    bots_api,
    competitor_api,
    finance_api,
    home_api,
    inbox_api,
    instagram_api,
    instagram_live_api,
    pages,
)
from app.services.bots_service import BotsInvalid, BotsNotFound, ProRequired
from app.services.competitor_service import CompetitorInvalid, CompetitorNotFound
from app.services.finance_service import FinanceInvalid, FinanceNotFound
from app.services.inbox_service import InboxInvalid, InboxNotFound, WindowClosed
from core.config import BASE_DIR, settings

app = FastAPI(title=settings.app_name, debug=settings.debug)

# Which Instagram settings were loaded (never the values themselves).
logging.getLogger("uvicorn.error").info(
    "Instagram env: INSTAGRAM_ACCOUNT_ID=%s INSTAGRAM_ACCESS_TOKEN=%s GRAPH_API_VERSION=%s",
    bool(settings.instagram_account_id.strip()), bool(settings.instagram_access_token.strip()),
    settings.graph_api_version)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

app.include_router(analytics_api.router)
app.include_router(finance_api.router)
app.include_router(competitor_api.router)
app.include_router(home_api.router)
app.include_router(inbox_api.router)
app.include_router(bots_api.router)
app.include_router(instagram_api.router)
app.include_router(instagram_live_api.router)
app.include_router(pages.router)


@app.exception_handler(FinanceNotFound)
@app.exception_handler(CompetitorNotFound)
@app.exception_handler(InboxNotFound)
def _not_found(_: Request, exc: FinanceNotFound):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(FinanceInvalid)
@app.exception_handler(CompetitorInvalid)
@app.exception_handler(InboxInvalid)
def _invalid(_: Request, exc: FinanceInvalid):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(BotsNotFound)
def _bots_not_found(_: Request, exc: BotsNotFound):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(BotsInvalid)
def _bots_invalid(_: Request, exc: BotsInvalid):
    return JSONResponse(status_code=422, content={"detail": str(exc), "errors": exc.errors})


@app.exception_handler(ProRequired)
def _pro_required(_: Request, exc: ProRequired):
    return JSONResponse(status_code=403, content={"detail": str(exc), "code": "pro_required"})


@app.exception_handler(WindowClosed)
def _window_closed(_: Request, exc: WindowClosed):
    return JSONResponse(status_code=409, content={"detail": str(exc), "code": "window_closed"})


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok"}
