"""«Sign in with Google» for the web pages.

  GET /auth/google/login?next=/home → accounts.google.com (state, nonce, PKCE verifier in an httpOnly cookie)
  GET /auth/google/callback         → verify, find/create/link the user, set the login cookies
                                      (2FA users: a short-lived cookie with the temp token → /login asks the code)
Errors come back as /login?google=<reason>; the login page shows the text.
"""
from __future__ import annotations

import base64
import json
import logging
import secrets

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.auth_cookies import set_2fa_cookie, set_auth_cookies
from app.dependencies import get_auth_service
from app.integrations import google_oauth
from app.integrations.google_oauth import GoogleError
from app.services.auth_service import GOOGLE_UNVERIFIED, AuthConflict, AuthError, AuthService
from core.config import settings
from core.urls import quote_next, safe_next

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth/google", tags=["auth"], include_in_schema=False)

FLOW_COOKIE = "g_oauth"
FLOW_MAX_AGE = 600  # seconds to finish Google's screen
COOKIE_PATH = "/auth/google"


_safe_next = safe_next  # only same-site paths (core/urls.py)


def _pack(flow: dict) -> str:
    """Cookie-safe (no quotes or commas): base64url of the JSON."""
    return base64.urlsafe_b64encode(json.dumps(flow).encode()).decode()


def _unpack(value: str | None) -> dict:
    try:
        data = json.loads(base64.urlsafe_b64decode((value or "").encode()))
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _to_login(reason: str, next_url: str = "/home") -> RedirectResponse:
    resp = RedirectResponse(f"/login?google={reason}&next={quote_next(_safe_next(next_url))}", status_code=303)
    resp.delete_cookie(FLOW_COOKIE, path=COOKIE_PATH)
    return resp


@router.get("/login")
def google_login(next: str | None = None):
    if not settings.google_configured:
        return _to_login("off")
    flow = {"state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32),
            "verifier": secrets.token_urlsafe(64), "next": _safe_next(next)}
    resp = RedirectResponse(google_oauth.authorize_url(flow["state"], flow["nonce"], flow["verifier"]), status_code=303)
    resp.set_cookie(FLOW_COOKIE, _pack(flow), max_age=FLOW_MAX_AGE, httponly=True, samesite="lax",
                    secure=settings.cookie_secure or settings.google_redirect_uri.startswith("https://"), path=COOKIE_PATH)
    return resp


@router.get("/callback")
def google_callback(request: Request, service: AuthService = Depends(get_auth_service)):
    flow = _unpack(request.cookies.get(FLOW_COOKIE))
    q = request.query_params
    next_url = _safe_next(flow.get("next"))
    if not flow.get("state") or not secrets.compare_digest(str(flow["state"]), q.get("state") or ""):
        return _to_login("state", next_url)  # CSRF / expired: never use this code
    if q.get("error"):
        return _to_login("denied", next_url)  # «Cancel» on Google's screen
    if not q.get("code"):
        return _to_login("error", next_url)
    try:
        claims = google_oauth.claims(q["code"], flow["verifier"], flow["nonce"])
        result = service.google_login(claims)
    except GoogleError as e:
        log.warning("google login failed: %s", e)
        return _to_login("error", next_url)
    except AuthConflict:
        return _to_login("conflict", next_url)
    except AuthError as e:
        return _to_login("unverified" if str(e) == GOOGLE_UNVERIFIED else "disabled", next_url)
    if result.get("requires_2fa"):
        resp = _to_login("2fa", next_url)
        set_2fa_cookie(resp, result["temp_token"])
        return resp
    resp = RedirectResponse(next_url, status_code=303)
    resp.delete_cookie(FLOW_COOKIE, path=COOKIE_PATH)
    set_auth_cookies(resp, result)
    return resp
