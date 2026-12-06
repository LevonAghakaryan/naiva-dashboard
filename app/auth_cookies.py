"""Web pages keep the JWTs in httpOnly cookies (JS can't read them, so XSS can't steal them).

SameSite=Lax: the browser sends them on top-level navigation from other sites (links) but not on
cross-site POST/fetch, which blocks CSRF on our state-changing POST endpoints.
"""
from fastapi import Response

from core.config import settings

ACCESS_COOKIE = "cr_access"
REFRESH_COOKIE = "cr_refresh"


def set_access_cookie(response: Response, token: str) -> None:
    response.set_cookie(ACCESS_COOKIE, token, max_age=settings.access_token_expire_minutes * 60,
                        httponly=True, samesite="lax", secure=settings.auth_cookie_secure, path="/")


def set_auth_cookies(response: Response, tokens: dict) -> None:
    set_access_cookie(response, tokens["access_token"])
    response.set_cookie(REFRESH_COOKIE, tokens["refresh_token"], max_age=settings.refresh_token_expire_days * 86400,
                        httponly=True, samesite="lax", secure=settings.auth_cookie_secure, path="/")


def clear_auth_cookies(response: Response) -> None:
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        response.delete_cookie(name, path="/", httponly=True, samesite="lax", secure=settings.auth_cookie_secure)
