"""Auth: registration, login (username/email), JWT access/refresh, TOTP 2FA, roles, rate limit."""
from __future__ import annotations

import re
import time

import pyotp
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends
from fastapi.testclient import TestClient

from app.dependencies import get_db, require_role
from app.integrations import email_sender
from app.main import app
from app.models import User
from app.services.auth_service import login_limiter, mail_ip_limiter, mail_limiter
from core import security
from core.config import settings

PASSWORD = "s3cret-pass"


@pytest.fixture(scope="session")
def jwt_keys(tmp_path_factory):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    d = tmp_path_factory.mktemp("certs")
    (d / "private.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (d / "public.pem").write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    return d / "private.pem", d / "public.pem"


class Clock:
    """Controls TOTP time: every test step can move to the next 30 s window."""

    def __init__(self):
        self.t = time.time()

    def __call__(self):
        return self.t

    def tick(self, seconds=30):
        self.t += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(security, "_clock", c)
    return c


@pytest.fixture
def client(db, monkeypatch, jwt_keys, clock):
    monkeypatch.setattr(settings, "auth_private_key_path", jwt_keys[0])
    monkeypatch.setattr(settings, "auth_public_key_path", jwt_keys[1])
    monkeypatch.setattr(settings, "totp_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(security, "BCRYPT_ROUNDS", 4)
    monkeypatch.setattr(settings, "email_backend", "memory")
    monkeypatch.setattr(settings, "require_email_verification", True)
    monkeypatch.setattr(settings, "public_base_url", "http://testserver")
    email_sender.outbox.clear()
    for limiter in (login_limiter, mail_limiter, mail_ip_limiter):
        limiter.reset()
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()
    for limiter in (login_limiter, mail_limiter, mail_ip_limiter):
        limiter.reset()
    email_sender.outbox.clear()


def last_link(to: str, path: str) -> str:
    """The token of the newest email to `to` whose link goes to `path` (/verify-email, /reset-password)."""
    for mail in reversed(email_sender.outbox):
        m = re.search(rf"{re.escape(path)}\?token=([\w-]+)", mail.text)
        if mail.to == to.lower() and m:
            return m.group(1)
    raise AssertionError(f"no {path} email to {to}")


def register(client, username="anna", email="Anna@Example.com", password=PASSWORD, verify=True):
    """Registers; by default also clicks the verification link (most tests just need a usable user)."""
    r = client.post("/auth/register", json={"username": username, "email": email, "password": password})
    if verify and r.status_code == 201:
        assert client.post("/auth/email/verify", json={"token": last_link(email, "/verify-email")}).status_code == 200
    return r


def login(client, login_value="anna", password=PASSWORD):
    return client.post("/auth/login", data={"username": login_value, "password": password})


def tokens(client, **kw):
    r = login(client, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def enable_2fa(client, clock):
    """Registers anna, turns 2FA on. Returns (secret, backup_codes)."""
    register(client)
    access = tokens(client)["access_token"]
    setup = client.post("/auth/2fa/setup", headers=bearer(access)).json()
    r = client.post("/auth/2fa/confirm", json={"code": pyotp.TOTP(setup["secret"]).at(clock())},
                    headers=bearer(access))
    assert r.status_code == 200, r.text
    clock.tick()
    return setup["secret"], r.json()["backup_codes"]


# 1
def test_register(client, db):
    r = register(client)
    assert r.status_code == 201
    body = r.json()
    assert body == {"id": body["id"], "username": "anna", "email": "anna@example.com", "email_verified": False}
    user = db.get(User, body["id"])
    assert user.password_hash != PASSWORD and user.password_hash.startswith("$argon2id$")

    assert register(client, email="other@example.com").status_code == 409
    dup = register(client, username="anna2", email="ANNA@example.COM")
    assert dup.status_code == 409 and dup.json()["detail"] == "username or email already taken"
    assert register(client, username="an@na", email="x@example.com").status_code == 422
    assert register(client, username="bob", email="bob@example.com", password="短" * 25).status_code == 422  # 75 bytes


# 2
def test_login_with_username_or_email(client):
    register(client)
    for value in ("anna", "anna@example.com", "ANNA@Example.COM"):
        body = tokens(client, login_value=value)
        assert body["token_type"] == "bearer" and body["access_token"] and body["refresh_token"]


# 3
def test_wrong_password_and_unknown_user_look_the_same(client):
    register(client)
    wrong = login(client, password="wrong-password")
    unknown = login(client, login_value="nobody")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "invalid login or password"}


# 4
def test_me_needs_access_token(client):
    register(client)
    t = tokens(client)
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers=bearer(t["refresh_token"])).status_code == 401
    r = client.get("/auth/me", headers=bearer(t["access_token"]))
    assert r.status_code == 200
    assert r.json() == {"id": r.json()["id"], "username": "anna", "email": "anna@example.com",
                        "role": "user", "totp_enabled": False}


# 5
def test_refresh_and_logout_all(client):
    register(client)
    t = tokens(client)
    r = client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 200
    assert client.get("/auth/me", headers=bearer(r.json()["access_token"])).status_code == 200
    assert client.post("/auth/refresh", json={"refresh_token": t["access_token"]}).status_code == 401

    assert client.post("/auth/logout-all", headers=bearer(t["access_token"])).status_code == 200
    assert client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


def test_password_change_logs_out_everywhere(client):
    register(client)
    t = tokens(client)
    r = client.post("/auth/password/change", headers=bearer(t["access_token"]),
                    json={"old_password": "nope-nope", "new_password": "new-pass-123"})
    assert r.status_code == 401
    r = client.post("/auth/password/change", headers=bearer(t["access_token"]),
                    json={"old_password": PASSWORD, "new_password": "new-pass-123"})
    assert r.status_code == 200
    assert client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401
    assert login(client).status_code == 401
    assert login(client, password="new-pass-123").status_code == 200


# 6
def test_2fa_setup_and_confirm(client, clock, db):
    register(client)
    access = tokens(client)["access_token"]
    setup = client.post("/auth/2fa/setup", headers=bearer(access)).json()
    assert set(setup) == {"qr_png_base64", "secret", "otpauth_url"}
    assert setup["otpauth_url"].startswith("otpauth://totp/") and "issuer=" in setup["otpauth_url"]
    user = db.query(User).filter_by(username="anna").one()
    assert user.totp_secret and setup["secret"] not in user.totp_secret  # stored encrypted
    assert not user.totp_enabled

    bad = client.post("/auth/2fa/confirm", json={"code": "000000"}, headers=bearer(access))
    assert bad.status_code == 401
    r = client.post("/auth/2fa/confirm", json={"code": pyotp.TOTP(setup["secret"]).at(clock())},
                    headers=bearer(access))
    assert r.status_code == 200
    assert r.json()["totp_enabled"] is True and len(set(r.json()["backup_codes"])) == 10
    assert client.get("/auth/me", headers=bearer(access)).json()["totp_enabled"] is True
    assert client.post("/auth/2fa/setup", headers=bearer(access)).status_code == 400


# 7, 8
def test_login_with_2fa(client, clock):
    secret, _ = enable_2fa(client, clock)
    r = login(client)
    assert r.status_code == 200
    body = r.json()
    assert body["requires_2fa"] is True and "access_token" not in body
    temp = body["temp_token"]
    assert client.get("/auth/me", headers=bearer(temp)).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": temp}).status_code == 401

    wrong = client.post("/auth/login/2fa", json={"temp_token": temp, "code": "123456"})
    assert wrong.status_code == 401 and wrong.json()["detail"] == "invalid code"

    code = pyotp.TOTP(secret).at(clock())
    ok = client.post("/auth/login/2fa", json={"temp_token": temp, "code": code})
    assert ok.status_code == 200
    assert client.get("/auth/me", headers=bearer(ok.json()["access_token"])).status_code == 200

    again = client.post("/auth/login/2fa", json={"temp_token": temp, "code": code})  # replay
    assert again.status_code == 401

    # an access token is not a temp token
    r = client.post("/auth/login/2fa", json={"temp_token": ok.json()["access_token"], "code": code})
    assert r.status_code == 401 and r.json()["detail"] == "expired, login again"


# 9
def test_backup_code_works_once(client, clock):
    _, codes = enable_2fa(client, clock)
    temp = login(client).json()["temp_token"]
    assert client.post("/auth/login/2fa", json={"temp_token": temp, "code": codes[0]}).status_code == 200
    assert client.post("/auth/login/2fa", json={"temp_token": temp, "code": codes[0]}).status_code == 401
    lower = codes[1].lower().replace("-", "")  # typed without dash, lowercase
    assert client.post("/auth/login/2fa", json={"temp_token": temp, "code": lower}).status_code == 200


# 10
def test_expired_temp_token(client, clock, monkeypatch):
    secret, _ = enable_2fa(client, clock)
    monkeypatch.setattr(settings, "two_fa_token_expire_minutes", -1)
    temp = login(client).json()["temp_token"]
    r = client.post("/auth/login/2fa", json={"temp_token": temp, "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 401 and r.json()["detail"] == "expired, login again"


# 11
def test_disable_2fa_needs_password_and_code(client, clock):
    secret, _ = enable_2fa(client, clock)
    temp = login(client).json()["temp_token"]
    t = client.post("/auth/login/2fa", json={"temp_token": temp, "code": pyotp.TOTP(secret).at(clock())}).json()
    clock.tick()
    h = bearer(t["access_token"])

    r = client.post("/auth/2fa/disable", headers=h, json={"password": "wrong-pass", "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 401
    clock.tick()
    r = client.post("/auth/2fa/disable", headers=h, json={"password": PASSWORD, "code": "000000"})
    assert r.status_code == 401
    assert client.get("/auth/me", headers=h).json()["totp_enabled"] is True

    r = client.post("/auth/2fa/disable", headers=h, json={"password": PASSWORD, "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200
    # every older token stops working at once (token_version); a new login no longer asks the code
    assert client.get("/auth/me", headers=h).status_code == 401
    fresh = tokens(client)
    assert client.get("/auth/me", headers=bearer(fresh["access_token"])).json()["totp_enabled"] is False
    assert client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401  # logged out
    assert "access_token" in login(client).json()  # no 2FA step any more


# 12
def test_require_role(client, db):
    route = "/__test/admin-only"
    if not any(getattr(r, "path", None) == route for r in app.router.routes):
        @app.get(route, include_in_schema=False)
        def admin_only(user: User = Depends(require_role("admin"))):
            return {"ok": True}

    register(client)
    access = tokens(client)["access_token"]
    assert client.get(route).status_code == 401
    assert client.get(route, headers=bearer(access)).status_code == 403

    db.query(User).filter_by(username="anna").one().role = "admin"  # role read from the DB, same token
    db.commit()
    assert client.get(route, headers=bearer(access)).status_code == 200


def test_inactive_user(client, db):
    register(client)
    access = tokens(client)["access_token"]
    db.query(User).filter_by(username="anna").one().is_active = False
    db.commit()
    assert client.get("/auth/me", headers=bearer(access)).status_code == 403
    assert login(client).status_code == 403


# 13
def test_rate_limit(client):
    register(client)
    for _ in range(5):
        assert login(client, password="wrong-password").status_code == 401
    assert login(client, password="wrong-password").status_code == 429
    assert login(client).status_code == 429  # even the right password, until the window passes


def test_rate_limit_2fa(client, clock):
    enable_2fa(client, clock)
    temp = login(client).json()["temp_token"]
    for _ in range(5):
        assert client.post("/auth/login/2fa", json={"temp_token": temp, "code": "111111"}).status_code == 401
    assert client.post("/auth/login/2fa", json={"temp_token": temp, "code": "111111"}).status_code == 429


def test_no_secrets_in_responses(client, clock, db):
    r = register(client)
    assert "password" not in r.text
    assert client.get("/auth/me", headers=bearer("not-a-jwt")).status_code == 401
    user = db.query(User).filter_by(username="anna").one()
    t = security.create_access_token(user)
    body = client.get("/auth/me", headers=bearer(t)).text
    assert user.password_hash not in body and "totp_secret" not in body
