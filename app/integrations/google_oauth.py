"""«Sign in with Google» (OpenID Connect, authorization code flow + PKCE).

  authorize_url(state, nonce, verifier) → accounts.google.com consent page
  claims(code, verifier, nonce)          → the verified ID token's claims (sub, email, email_verified, name)

The code is exchanged server-to-server over TLS, and the ID token's signature, audience, issuer,
expiry and nonce are still checked (Google's public keys, cached by PyJWKClient).
"""
from __future__ import annotations

import base64
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

import jwt

from core.config import settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


class GoogleError(Exception):
    pass


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize_url(state: str, nonce: str, verifier: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": settings.google_client_id.strip(),
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge(verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",  # always let the person pick which Google account
    })


def _post_token(form: dict) -> dict:
    """POST to Google's token endpoint (replaced in tests)."""
    req = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(form).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:  # nosec B310 — fixed https URL (TOKEN_URL)
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("error_description") or e.reason
        except (ValueError, OSError):
            detail = e.reason
        raise GoogleError(f"token exchange failed: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise GoogleError(f"token exchange failed: {e}") from None


@lru_cache
def _jwks() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(JWKS_URL, cache_keys=True, lifespan=3600)


def _signing_key(id_token: str):
    """Google's public key for this token (replaced in tests)."""
    try:
        return _jwks().get_signing_key_from_jwt(id_token).key
    except jwt.PyJWKClientError as e:
        raise GoogleError(f"can't load Google keys: {e}") from None


def claims(code: str, verifier: str, nonce: str) -> dict:
    data = _post_token({
        "code": code,
        "client_id": settings.google_client_id.strip(),
        "client_secret": settings.google_client_secret.strip(),
        "redirect_uri": settings.google_redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    })
    id_token = data.get("id_token")
    if not id_token:
        raise GoogleError("Google returned no ID token")
    try:
        payload = jwt.decode(id_token, _signing_key(id_token), algorithms=["RS256"],
                             audience=settings.google_client_id.strip(), issuer=ISSUERS,
                             options={"require": ["sub", "exp", "iat", "aud", "iss"]}, leeway=60)
    except jwt.PyJWTError as e:
        raise GoogleError(f"invalid ID token: {e}") from None
    if payload.get("nonce") != nonce:
        raise GoogleError("nonce mismatch")
    return payload
