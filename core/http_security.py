"""HTTP-level protection for every response (OWASP Secure Headers / ASVS 5.0 V3, V4, V13).

  • security headers: CSP, HSTS (https only), nosniff, frame-ancestors / X-Frame-Options, Referrer-Policy,
    Permissions-Policy, COOP, CORP on the API, no-store for anything personal;
  • CSRF: state-changing requests must come from our own pages. Browsers say where a request comes from
    (Sec-Fetch-Site, Origin); a cross-site POST/PUT/PATCH/DELETE is refused even though the SameSite=Lax
    cookies already stop most of them. Clients without these headers (curl, Meta's webhooks, the bank) pass:
    they don't carry a victim's cookies;
  • request body cap (413) so a huge upload can't exhaust memory.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core import audit
from core.config import settings

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
# Server-to-server callers: never a browser with our cookies, and they authenticate themselves
# (Meta signs webhooks with the app secret; the fake bank checks its credentials).
CSRF_EXEMPT_PREFIXES = ("/webhooks/", "/dev/ameria/api/")
DOCS_PATHS = ("/docs", "/redoc")
# Pages whose URL carries a one-time token: never leak it in a Referer header.
TOKEN_PAGES = ("/verify-email", "/reset-password")

_BASE_CSP = {
    "default-src": "'self'",
    "script-src": "'self'",
    # inline style="" attributes are used across the templates and the JS-rendered markup
    "style-src": "'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src": "'self' https://fonts.gstatic.com data:",
    # post covers come from our own proxy; demo / simulator avatars may be any https picture
    "img-src": "'self' data: blob: https:",
    "connect-src": "'self'",
    "media-src": "'self'",
    "object-src": "'none'",
    "base-uri": "'none'",
    "form-action": "'self'",
    "frame-ancestors": "'none'",
    "frame-src": "'none'",
    "worker-src": "'self'",
    "manifest-src": "'self'",
}
# Swagger UI / ReDoc (development only) load their bundle from jsDelivr and start it with an inline script.
_DOCS_CSP = _BASE_CSP | {
    "script-src": "'self' 'unsafe-inline' https://cdn.jsdelivr.net",
    "style-src": "'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com",
    "img-src": "'self' data: https:",
    "worker-src": "'self' blob:",
}


def _csp(directives: dict[str, str], https: bool) -> str:
    parts = [f"{k} {v}" for k, v in directives.items()]
    if https:
        parts.append("upgrade-insecure-requests")
    return "; ".join(parts)


PERMISSIONS_POLICY = ", ".join([f"{f}=()" for f in (
    "accelerometer", "autoplay", "camera", "display-capture", "geolocation", "gyroscope", "magnetometer",
    "microphone", "midi", "payment", "usb", "browsing-topics", "interest-cohort",
)] + ["publickey-credentials-create=(self)", "publickey-credentials-get=(self)"])  # passkeys: our pages only


def _is_https(request: Request) -> bool:
    return request.url.scheme == "https"


def _own_origins(request: Request) -> set[str]:
    origins = {f"{request.url.scheme}://{request.headers.get('host', '')}".lower()}
    if settings.public_origin:
        origins.add(settings.public_origin)
    return origins


def csrf_refusal(request: Request) -> str | None:
    """Why this request must be refused as cross-site, or None."""
    if request.method.upper() in SAFE_METHODS or request.url.path.startswith(CSRF_EXEMPT_PREFIXES):
        return None
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return None if site in ("same-origin", "none") else f"cross-site request ({site})"
    origin = request.headers.get("origin")
    if origin is None:
        return None  # not a browser (or a very old one); SameSite cookies still apply
    if origin.lower() not in _own_origins(request):
        return "cross-site request (origin)"
    return None


def apply_security_headers(request: Request, response: Response) -> None:
    path = request.url.path
    https = _is_https(request)
    h = response.headers
    is_docs = path.startswith(DOCS_PATHS)
    h.setdefault("Content-Security-Policy", _csp(_DOCS_CSP if is_docs else _BASE_CSP, https))
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer" if path.startswith(TOKEN_PAGES) else "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    h.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    if https:
        h.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    if path.startswith("/api/"):
        h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    if not path.startswith(("/static/", "/favicon")):
        # personal data (pages, API answers, tokens) is never stored by browsers or shared caches
        h.setdefault("Cache-Control", "no-store")
        if "no-store" in h.get("Cache-Control", ""):
            h.setdefault("Pragma", "no-cache")


async def security_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    reason = csrf_refusal(request)
    if reason is not None:
        audit.event("csrf_refused", path=request.url.path, reason=reason,
                    ip=request.client.host if request.client else None,
                    origin=request.headers.get("origin"))
        response: Response = JSONResponse({"detail": "forbidden: " + reason}, status_code=403)
    else:
        response = await call_next(request)
    apply_security_headers(request, response)
    return response


class _BodyTooLarge(Exception):
    pass


class BodySizeLimit:
    """Pure ASGI: refuses a declared Content-Length over the cap at once, and stops a chunked body that
    grows past it while being read."""

    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    too_big = int(value) > self.max_bytes
                except ValueError:
                    too_big = True
                if too_big:
                    await self._refuse(scope, receive, send)
                    return
        seen = 0
        started = refused = False

        async def limited_receive() -> Message:
            nonlocal seen, refused
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    # Answer 413 right here: FastAPI turns any error while reading the body into its own
                    # 400, so the exception alone would never reach the except below.
                    if not started and not refused:
                        refused = True
                        await self._refuse(scope, receive, send)
                    raise _BodyTooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if refused:
                return  # the 413 already went out; drop whatever the app answers after it
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLarge:
            if not started and not refused:
                await self._refuse(scope, receive, send)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse({"detail": "request body too large"}, status_code=413,
                                headers={"Connection": "close"})
        await response(scope, receive, send)
