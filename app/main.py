import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.auth_cookies import ACCESS_COOKIE, REFRESH_COOKIE, set_access_cookie, set_refresh_cookie
from app.routers import (
    analytics_api,
    auth_api,
    billing_api,
    bots_api,
    fake_ameria,
    google_auth,
    competitor_api,
    finance_api,
    home_api,
    inbox_api,
    instagram_api,
    instagram_live_api,
    media_api,
    pages,
    passkey_api,
    webhooks_api,
)
from app.services.auth_service import AuthError
from app.services import billing_worker
from app.services.billing_service import (
    BillingInvalid,
    BillingNotFound,
    BillingProviderFailed,
    BillingUnavailable,
)
from app.services.bots_service import AiUnavailable, BotsInvalid, BotsNotFound, ProRequired
from app.services.competitor_service import CompetitorInvalid, CompetitorNotFound
from app.services.finance_service import FinanceInvalid, FinanceNotFound
from app.services import webhook_service
from app.services.inbox_service import InboxInvalid, InboxNotFound, InboxSendFailed, WindowClosed
from core.config import BASE_DIR, settings
from core.http_security import BodySizeLimit, security_middleware

log = logging.getLogger("uvicorn.error")

if settings.is_production and (problems := settings.production_problems()):
    # Refuse to start rather than run live with a fake bank, debug pages or cookies over http.
    raise RuntimeError("ENVIRONMENT=production, but unsafe settings:\n  - " + "\n  - ".join(problems))

@asynccontextmanager
async def lifespan(_: FastAPI):
    # Webhooks and queued DMs are processed by one background thread (settings.bots_worker).
    if settings.bots_worker:
        webhook_service.start_worker()
    if settings.billing_worker and settings.billing_configured:
        billing_worker.start_worker(settings.billing_worker_interval)
    yield
    webhook_service.stop_worker()
    billing_worker.stop_worker()


# The interactive API docs list every endpoint: development only.
_docs = {} if not settings.is_production else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title=settings.app_name, debug=settings.debug and not settings.is_production, lifespan=lifespan,
              **_docs)

# Which Instagram settings were loaded (never the values themselves).
log.info(  # nosemgrep: python-logger-credential-disclosure (only True/False, never the values)
    "Instagram env: INSTAGRAM_ACCOUNT_ID=%s INSTAGRAM_ACCESS_TOKEN=%s GRAPH_API_VERSION=%s",
    bool(settings.instagram_account_id.strip()), bool(settings.instagram_access_token.strip()),
    settings.graph_api_version)
if settings.ameria_fake:
    log.warning(
        "AMERIA_FAKE=true: payments go to the fake bank at %s (no real money). Never on the live server.",
        settings.ameria_url)

@app.middleware("http")
async def _renew_access_cookie(request: Request, call_next):
    """A dependency renewed an expired access token from the refresh cookie → store it."""
    response = await call_next(request)
    token = getattr(request.state, "renewed_access_token", None)
    refresh = getattr(request.state, "renewed_refresh_token", None)
    # The route may have set (password change, 2FA off) or cleared (logout) the cookies itself:
    # a second Set-Cookie would override it with the old, now-revoked token.
    cookies = response.headers.getlist("set-cookie")
    if token and not any(v.startswith(f"{ACCESS_COOKIE}=") for v in cookies):
        set_access_cookie(response, token)
    if refresh and not any(v.startswith(f"{REFRESH_COOKIE}=") for v in cookies):
        set_refresh_cookie(response, refresh)
    return response


# Outermost first: body cap → Host check → security headers + CSRF (added last = runs first).
app.middleware("http")(security_middleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)
app.add_middleware(BodySizeLimit, max_bytes=settings.max_body_bytes)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

app.include_router(auth_api.router)
app.include_router(auth_api.web_router)
app.include_router(google_auth.router)
app.include_router(passkey_api.router)
app.include_router(analytics_api.router)
app.include_router(finance_api.router)
app.include_router(competitor_api.router)
app.include_router(home_api.router)
app.include_router(inbox_api.router)
app.include_router(bots_api.router)
app.include_router(media_api.router)
app.include_router(instagram_api.router)
app.include_router(instagram_live_api.router)
app.include_router(webhooks_api.router)
app.include_router(billing_api.router)
app.include_router(fake_ameria.router)
app.include_router(pages.router)


@app.exception_handler(AuthError)
def _auth_error(_: Request, exc: AuthError):
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
    return JSONResponse(status_code=exc.status, content={"detail": str(exc)}, headers=headers)


@app.exception_handler(BillingNotFound)
@app.exception_handler(FinanceNotFound)
@app.exception_handler(CompetitorNotFound)
@app.exception_handler(InboxNotFound)
def _not_found(_: Request, exc: FinanceNotFound):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(BillingInvalid)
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


@app.exception_handler(AiUnavailable)
def _ai_unavailable(_: Request, exc: AiUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc), "code": "ai_unavailable"})


@app.exception_handler(InboxSendFailed)
def _send_failed(_: Request, exc: InboxSendFailed):
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(WindowClosed)
def _window_closed(_: Request, exc: WindowClosed):
    return JSONResponse(status_code=409, content={"detail": str(exc), "code": "window_closed"})


@app.exception_handler(BillingUnavailable)
def _billing_unavailable(_: Request, exc: BillingUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc), "code": "billing_unavailable"})


@app.exception_handler(BillingProviderFailed)
def _billing_provider_failed(_: Request, exc: BillingProviderFailed):
    return JSONResponse(status_code=502, content={"detail": str(exc), "code": "bank_failed"})


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok"}
