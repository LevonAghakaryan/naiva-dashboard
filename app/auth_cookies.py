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
                        httponly=True, samesite="lax", secure=settings.cookie_secure, path="/")


def set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(REFRESH_COOKIE, token, max_age=settings.refresh_token_expire_days * 86400,
                        httponly=True, samesite="lax", secure=settings.cookie_secure, path="/")


def set_auth_cookies(response: Response, tokens: dict) -> None:
    set_access_cookie(response, tokens["access_token"])
    set_refresh_cookie(response, tokens["refresh_token"])


TWO_FA_COOKIE = "cr_2fa"  # «Sign in with Google» + 2FA: the temp token waits here while /login asks the code
TWO_FA_PATH = "/auth/web/login/2fa"


def set_2fa_cookie(response: Response, temp_token: str) -> None:
    response.set_cookie(TWO_FA_COOKIE, temp_token, max_age=300, httponly=True, samesite="lax",
                        secure=settings.cookie_secure, path=TWO_FA_PATH)


def clear_2fa_cookie(response: Response) -> None:
    response.delete_cookie(TWO_FA_COOKIE, path=TWO_FA_PATH, httponly=True, samesite="lax",
                           secure=settings.cookie_secure)


def clear_auth_cookies(response: Response) -> None:
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        response.delete_cookie(name, path="/", httponly=True, samesite="lax", secure=settings.cookie_secure)
