"""«Sign in with Google»: state/nonce/PKCE, ID token checks, new / existing / linked users, 2FA. Google is faked."""
from __future__ import annotations

import base64
import json
import time
import urllib.parse

import jwt
import pyotp
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from app.auth_cookies import ACCESS_COOKIE, TWO_FA_COOKIE
from app.integrations import google_oauth
from app.models import User
from app.services.auth_service import NO_PASSWORD
from core.config import settings
from tests.test_auth import (  # noqa: F401  (fixtures)
    PASSWORD,
    bearer,
    client,
    clock,
    enable_2fa,
    jwt_keys,
    last_link,
    login,
    register,
    tokens,
)

CLIENT_ID = "test-client.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeGoogle:
    def __init__(self):
        self.claims = {"sub": "g-123", "email": "anna@gmail.com", "email_verified": True, "name": "Anna B"}
        self.key = KEY
        self.forms: list[dict] = []
        self.nonce: str | None = None  # None = echo the nonce the login started with

    def post_token(self, form):
        self.forms.append(form)
        now = int(time.time())
        payload = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "iat": now, "exp": now + 600,
                   "nonce": self.nonce if self.nonce is not None else self.started_nonce, **self.claims}
        return {"id_token": jwt.encode(payload, self.key, algorithm="RS256"), "access_token": "x"}


@pytest.fixture
def google(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "google_client_secret", "g-secret")
    monkeypatch.setattr(settings, "google_redirect_uri", "http://testserver/auth/google/callback")
    fake = FakeGoogle()
    monkeypatch.setattr(google_oauth, "_post_token", fake.post_token)
    monkeypatch.setattr(google_oauth, "_signing_key", lambda token: KEY.public_key())
    return fake


def start(client, google, next_url="/home"):
    r = client.get("/auth/google/login", params={"next": next_url}, follow_redirects=False)
    assert r.status_code == 303
    q = urllib.parse.parse_qs(urllib.parse.urlparse(r.headers["location"]).query)
    flow = json.loads(base64.urlsafe_b64decode(client.cookies.get("g_oauth")))
    assert q["state"][0] == flow["state"] and q["nonce"][0] == flow["nonce"]
    assert q["code_challenge"][0] == google_oauth.code_challenge(flow["verifier"]) and q["code_challenge_method"][0] == "S256"
    google.started_nonce = flow["nonce"]
    return q["state"][0]


def finish(client, google, **kw):
    state = start(client, google, kw.pop("next_url", "/home"))
    params = {"code": "auth-code", "state": state, **kw}
    return client.get("/auth/google/callback", params=params, follow_redirects=False)


def test_button_hidden_until_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "")
    assert "/auth/google/login" not in client.get("/login").text
    r = client.get("/auth/google/login", follow_redirects=False)
    assert r.headers["location"].startswith("/login?google=off")


def test_button_shown_when_configured(client, google):
    assert "/auth/google/login" in client.get("/login").text
    assert "/auth/google/login" in client.get("/register").text


def test_new_user_is_created_verified_and_logged_in(client, google, db):
    r = finish(client, google)
    assert r.status_code == 303 and r.headers["location"] == "/home"
    assert ACCESS_COOKIE in " ".join(r.headers.get_list("set-cookie"))
    me = client.get("/auth/me").json()
    assert me["email"] == "anna@gmail.com" and me["username"] == "anna"
    user = db.scalar(select(User).where(User.email == "anna@gmail.com"))
    assert user.google_sub == "g-123" and user.email_verified_at is not None and user.password_hash == NO_PASSWORD
    form = google.forms[0]
    assert form["code_verifier"] and form["redirect_uri"] == settings.google_redirect_uri


def test_second_login_finds_the_same_user(client, google, db):
    finish(client, google)
    client.cookies.clear()
    google.claims["email"] = "anna.new@gmail.com"  # address changed at Google: still the same "sub"
    finish(client, google)
    assert db.scalar(select(User).where(User.google_sub == "g-123")).email == "anna@gmail.com"
    assert len(db.scalars(select(User)).all()) == 1


def test_google_only_user_cannot_log_in_with_a_password(client, google):
    finish(client, google)
    client.cookies.clear()
    for pw in (NO_PASSWORD, "", "anything-123"):
        assert login(client, "anna", pw or "x").status_code == 401


def test_existing_verified_account_is_linked(client, google, db):
    register(client, email="anna@gmail.com")
    google.claims["sub"] = "g-777"
    assert finish(client, google).headers["location"] == "/home"
    user = db.scalar(select(User).where(User.email == "anna@gmail.com"))
    assert user.google_sub == "g-777"
    client.cookies.clear()
    assert login(client).status_code == 200  # the password still works


def test_unverified_squatter_loses_the_password(client, google, db):
    register(client, email="anna@gmail.com", verify=False)  # someone registered with Anna's address
    finish(client, google)
    user = db.scalar(select(User).where(User.email == "anna@gmail.com"))
    assert user.email_verified_at is not None and user.password_hash == NO_PASSWORD
    client.cookies.clear()
    assert login(client).status_code == 401


def test_username_clash_gets_a_suffix(client, google, db):
    register(client, username="anna", email="other@example.com")
    finish(client, google)
    user = db.scalar(select(User).where(User.google_sub == "g-123"))
    assert user.username.startswith("anna_") and user.username != "anna"


def test_unverified_google_email_is_refused(client, google, db):
    google.claims["email_verified"] = False
    assert finish(client, google).headers["location"].startswith("/login?google=unverified")
    assert db.scalar(select(User)) is None


@pytest.mark.parametrize("change,reason", [
    (lambda g: setattr(g, "nonce", "replayed"), "error"),
    (lambda g: setattr(g, "key", OTHER_KEY), "error"),  # not signed by Google
    (lambda g: g.claims.update(aud="someone-else"), "error"),
    (lambda g: g.claims.update(iss="https://evil.example"), "error"),
])
def test_bad_id_tokens_are_refused(client, google, db, change, reason):
    change(google)
    assert finish(client, google).headers["location"].startswith(f"/login?google={reason}")
    assert db.scalar(select(User)) is None


def test_forged_state_is_refused(client, google, db):
    start(client, google)
    r = client.get("/auth/google/callback", params={"code": "c", "state": "forged"}, follow_redirects=False)
    assert r.headers["location"].startswith("/login?google=state") and google.forms == []


def test_cancel_on_google(client, google):
    r = finish(client, google, error="access_denied")
    assert r.headers["location"].startswith("/login?google=denied") and google.forms == []


def test_next_url_is_kept_and_sanitized(client, google):
    assert finish(client, google, next_url="/analytics").headers["location"] == "/analytics"
    client.cookies.clear()
    assert finish(client, google, next_url="//evil.example").headers["location"] == "/home"


def test_2fa_is_still_asked(client, google, clock, db):
    secret, _ = enable_2fa(client, clock)  # anna@example.com with a password + 2FA
    db.scalar(select(User)).email = "anna@gmail.com"
    db.commit()
    client.cookies.clear()
    r = finish(client, google)
    assert r.headers["location"].startswith("/login?google=2fa")
    assert ACCESS_COOKIE not in " ".join(r.headers.get_list("set-cookie"))
    assert client.get("/auth/me").status_code == 401
    page = client.get("/login?google=2fa")
    assert "data-google-2fa" in page.text
    clock.tick()
    ok = client.post("/auth/web/login/2fa", json={"code": pyotp.TOTP(secret).at(clock())})
    assert ok.status_code == 200, ok.text
    assert client.get("/auth/me").json()["email"] == "anna@gmail.com"
    assert TWO_FA_COOKIE not in client.cookies


def test_google_only_user_can_set_a_password_via_reset(client, google):
    finish(client, google)
    client.cookies.clear()
    assert client.post("/auth/password/forgot", json={"email": "anna@gmail.com"}).status_code == 200
    token = last_link("anna@gmail.com", "/reset-password")
    assert client.post("/auth/password/reset", json={"token": token, "new_password": PASSWORD}).status_code == 200
    assert login(client).status_code == 200


def test_account_page_for_google_only_user(client, google):
    finish(client, google)
    page = client.get("/account").text
    assert "Google-ը կցված է" in page and "data-pw-form" not in page and "/forgot-password" in page
