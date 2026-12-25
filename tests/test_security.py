"""Security hardening (2026-12): headers, CSRF, body cap, redirects, passwords, JWT claims, limiters, SSRF."""
from __future__ import annotations

from datetime import timedelta

import jwt
import pyotp
import pytest

from app.models import BackupCode, User
from app.services.media_service import allowed_image_url
from core import security
from core.config import Settings, settings
from core.rate_limit import FailureLimiter
from core.urls import safe_next
from tests.test_auth import (  # noqa: F401 (fixtures)
    PASSWORD,
    bearer,
    client,
    clock,
    enable_2fa,
    jwt_keys,
    login,
    register,
    tokens,
)

ORIGIN = "http://testserver"


# ---------- headers
def test_security_headers_on_pages_and_api(client):
    r = client.get("/login")
    h = r.headers
    csp = h["content-security-policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp and "base-uri 'none'" in csp
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "strict-origin-when-cross-origin"
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert "camera=()" in h["permissions-policy"]
    assert "no-store" in h["cache-control"]
    assert "strict-transport-security" not in h  # http: HSTS only over https

    api = client.get("/api/health")
    assert api.headers["cross-origin-resource-policy"] == "same-origin"
    assert client.get("/reset-password?token=abc").headers["referrer-policy"] == "no-referrer"


def test_hsts_over_https(client):
    r = client.get("https://testserver/login")
    assert r.headers["strict-transport-security"].startswith("max-age=63072000")
    assert "upgrade-insecure-requests" in r.headers["content-security-policy"]


def test_static_files_are_cacheable(client):
    r = client.get("/static/js/format.js")
    assert r.status_code == 200 and "no-store" not in r.headers.get("cache-control", "")


# ---------- CSRF
def test_cross_site_post_is_refused(client):
    register(client)
    body = {"login": "anna", "password": PASSWORD}
    assert client.post("/auth/web/login", json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/auth/web/login", json=body, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert client.post("/auth/web/login", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/auth/web/login", json=body, headers={"Origin": "null"}).status_code == 403
    # our own pages, and non-browser clients without these headers, pass
    assert client.post("/auth/web/login", json=body, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert client.post("/auth/web/login", json=body, headers={"Origin": ORIGIN}).status_code == 200
    assert client.post("/auth/web/login", json=body).status_code == 200


def test_cross_site_get_still_works(client):
    assert client.get("/login", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


def test_webhooks_are_not_csrf_checked(client):
    # Meta's server: no browser headers; a wrong signature is refused by the endpoint itself (403 from there)
    r = client.post("/webhooks/instagram", content=b"{}", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403 and "forbidden: cross-site" not in r.text


# ---------- body cap
def test_body_too_large(client, monkeypatch):
    big = b"x" * (settings.max_body_bytes + 1)
    r = client.post("/auth/web/login", content=big, headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_webhook_body_too_large(client):
    r = client.post("/webhooks/instagram", content=b"x" * (1024 * 1024 + 10))
    assert r.status_code == 413


def test_webhook_challenge_must_be_numeric(client, monkeypatch):
    monkeypatch.setattr(settings, "meta_webhook_verify_token", "verify-me")
    q = {"hub.mode": "subscribe", "hub.verify_token": "verify-me"}
    assert client.get("/webhooks/instagram", params=q | {"hub.challenge": "123"}).text == "123"
    assert client.get("/webhooks/instagram", params=q | {"hub.challenge": "<script>"}).status_code == 403


# ---------- redirects
@pytest.mark.parametrize("url", [
    "//evil.com", "/\\evil.com", "/\t/evil.com", "/\n/evil.com", "https://evil.com", "javascript:alert(1)",
    "evil.com", "", None, "/ok\x7f", "/" + "a" * 3000,
])
def test_safe_next_refuses_other_sites(url):
    assert safe_next(url) == "/home"


@pytest.mark.parametrize("url", ["/home", "/inbox?tab=bots&c=5", "/finance#x"])
def test_safe_next_keeps_own_paths(url):
    assert safe_next(url) == url


def test_login_page_never_redirects_off_site(client):
    register(client)
    tokens(client)  # API login: no cookies
    r = client.post("/auth/web/login", json={"login": "anna", "password": PASSWORD})
    assert r.status_code == 200
    r = client.get("/login", params={"next": "/\t/evil.com"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/home"


# ---------- passwords
@pytest.mark.parametrize("password", ["password123", "qwerty123", "aaaaaaaaaa", "anna1234", "Anna12"])
def test_weak_passwords_are_refused(client, password):
    r = client.post("/auth/register", json={"username": "anna", "email": "anna@example.com", "password": password})
    assert r.status_code == 422


def test_long_passphrase_is_fine(client):
    phrase = "մեր տան կատուն սիրում է ձմեռը " * 2  # > 72 bytes: bcrypt would have cut it
    assert register(client, password=phrase).status_code == 201
    assert login(client, password=phrase).status_code == 200
    assert login(client, password=phrase[:-1]).status_code == 401


def test_bcrypt_hash_is_upgraded_on_login(client, db):
    register(client)
    user = db.query(User).filter_by(username="anna").one()
    user.password_hash = security.legacy_bcrypt_hash(PASSWORD)
    db.commit()
    assert login(client).status_code == 200
    db.refresh(user)
    assert user.password_hash.startswith("$argon2id$")
    assert login(client).status_code == 200


def test_argon2_cost_meets_owasp():
    assert security.ARGON2_MEMORY_KIB >= 19 * 1024 or security.ARGON2_TIME_COST == 1  # tests lower it
    import importlib
    fresh = importlib.reload(security)
    try:
        assert fresh.ARGON2_MEMORY_KIB >= 19 * 1024 and fresh.ARGON2_TIME_COST >= 2
    finally:
        importlib.reload(security)


def test_not_a_hash_never_matches():
    for stored in ("", "!google-only", "!no-login-yet", "garbage"):
        assert security.verify_password("anything", stored) is False


# ---------- JWT
def test_jwt_has_issuer_audience_and_id(client, db):
    register(client)
    access = tokens(client)["access_token"]
    claims = jwt.decode(access, options={"verify_signature": False})
    assert claims["iss"] == settings.jwt_issuer and claims["aud"] == settings.jwt_audience and claims["jti"]


def test_jwt_for_another_audience_is_refused(client, db, monkeypatch):
    register(client)
    user = db.query(User).filter_by(username="anna").one()
    monkeypatch.setattr(settings, "jwt_audience", "another-app")
    foreign = security.create_access_token(user)
    monkeypatch.setattr(settings, "jwt_audience", "creatorly-web")
    assert client.get("/auth/me", headers=bearer(foreign)).status_code == 401


def test_symmetric_algorithm_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "auth_algorithm", "HS256")
    with pytest.raises(RuntimeError):
        security.encode_jwt({"sub": "1", "type": "access"}, timedelta(minutes=1))


def test_logout_all_kills_access_tokens_at_once(client):
    register(client)
    access = tokens(client)["access_token"]
    assert client.get("/auth/me", headers=bearer(access)).status_code == 200
    assert client.post("/auth/logout-all", headers=bearer(access)).status_code == 200
    assert client.get("/auth/me", headers=bearer(access)).status_code == 401


# ---------- limiters
def test_same_ip_same_login_is_blocked(client):
    register(client)
    for _ in range(5):
        assert login(client, password="wrong-password").status_code == 401
    assert login(client).status_code == 429


def test_login_lockout_is_per_ip(db, monkeypatch, jwt_keys):
    monkeypatch.setattr(settings, "auth_private_key_path", jwt_keys[0])
    monkeypatch.setattr(settings, "auth_public_key_path", jwt_keys[1])
    from app.repositories.auth_repository import AuthRepository
    from app.services.auth_service import AuthError, AuthService, TooManyAttempts
    monkeypatch.setattr(settings, "require_email_verification", False)
    service = AuthService(AuthRepository(db), mailer=lambda m: None)
    service.register("anna", "anna@example.com", PASSWORD, "10.0.0.1")
    for _ in range(5):
        with pytest.raises(AuthError):
            service.login("anna", "wrong-password", "6.6.6.6")
    with pytest.raises(TooManyAttempts):
        service.login("anna", PASSWORD, "6.6.6.6")
    assert service.login("anna", PASSWORD, "10.0.0.1")["access_token"]  # the owner still gets in


def test_registration_spam_is_limited(db, monkeypatch):
    from app.repositories.auth_repository import AuthRepository
    from app.services.auth_service import AuthService, TooManyAttempts
    monkeypatch.setattr(settings, "require_email_verification", False)
    service = AuthService(AuthRepository(db), mailer=lambda m: None)
    for i in range(settings.registrations_per_ip_hour):
        service.register(f"user_{i}", f"u{i}@example.com", PASSWORD, "7.7.7.7")
    with pytest.raises(TooManyAttempts):
        service.register("one_more", "more@example.com", PASSWORD, "7.7.7.7")


def test_change_password_cant_brute_force(client):
    register(client)
    h = bearer(tokens(client)["access_token"])
    for _ in range(5):
        r = client.post("/auth/password/change", headers=h,
                        json={"old_password": "wrong-password", "new_password": "a-new-good-pass"})
        assert r.status_code == 401
    r = client.post("/auth/password/change", headers=h, json={"old_password": PASSWORD, "new_password": "a-new-good-pass"})
    assert r.status_code == 429


def test_limiter_memory_is_bounded():
    lim = FailureLimiter(3, 60, max_keys=100)
    for i in range(1000):
        lim.fail(f"k{i}")
    assert len(lim._hits) <= 100
    assert not lim.blocked("never-seen") and "never-seen" not in lim._hits


# ---------- backup codes
def test_backup_codes_are_keyed_hashes_and_old_ones_still_work(client, clock, db):
    secret, codes = enable_2fa(client, clock)
    user = db.query(User).filter_by(username="anna").one()
    rows = db.query(BackupCode).filter_by(user_id=user.id).all()
    assert all(r.code_hash != security.legacy_backup_hash(c) for r, c in zip(rows, codes))
    # a row stored the old way (plain SHA-256) still logs in
    rows[0].code_hash = security.legacy_backup_hash("ABCD-EFGH")
    db.commit()
    temp = login(client).json()["temp_token"]
    assert client.post("/auth/login/2fa", json={"temp_token": temp, "code": "ABCD-EFGH"}).status_code == 200


def test_2fa_temp_token_dies_with_logout_all(client, clock, db):
    secret, _ = enable_2fa(client, clock)
    temp = login(client).json()["temp_token"]
    user = db.query(User).filter_by(username="anna").one()
    user.token_version += 1
    db.commit()
    r = client.post("/auth/login/2fa", json={"temp_token": temp, "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 401


# ---------- SSRF (media proxy)
@pytest.mark.parametrize("url,ok", [
    ("https://scontent-fra5-1.cdninstagram.com/v/t51/abc.jpg?x=1", True),
    ("https://scontent.xx.fbcdn.net/v/abc.jpg", True),
    ("http://scontent.cdninstagram.com/abc.jpg", False),
    ("https://127.0.0.1/abc.jpg", False),
    ("https://169.254.169.254/latest/meta-data", False),
    ("https://evil.com/cdninstagram.com.jpg", False),
    ("https://cdninstagram.com.evil.com/a.jpg", False),
    ("https://user@scontent.cdninstagram.com/a.jpg", False),
    ("https://scontent.cdninstagram.com:8443/a.jpg", False),
    ("file:///etc/passwd", False),
    (None, False),
])
def test_media_proxy_only_fetches_meta_cdn(url, ok):
    assert allowed_image_url(url) is ok


# ---------- production guard
def test_production_refuses_unsafe_settings():
    s = Settings(_env_file=None, environment="production", debug=True, ameria_fake=True,
                 public_base_url="http://x", encryption_key="", email_backend="console")
    problems = "\n".join(s.production_problems())
    for needle in ("DEBUG", "AMERIA_FAKE", "https", "ENCRYPTION_KEY", "EMAIL_BACKEND", "root"):
        assert needle in problems
    assert s.cookie_secure is True


def test_production_ok_settings():
    s = Settings(_env_file=None, environment="production", debug=False, ameria_fake=False,
                 public_base_url="https://creatorly.am", encryption_key="a", totp_encryption_key="b",
                 email_backend="resend", db_user="creatorly")
    assert s.production_problems() == []
    assert s.allowed_host_list == ["creatorly.am"]


def test_fake_bank_is_off_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "ameria_fake", True)
    monkeypatch.setattr(settings, "environment", "production")
    assert client.get("/dev/ameria/Payments/Pay", params={"id": "x"}).status_code == 404


# ---------- review fixes
def test_chunked_body_too_large_is_413(client):
    def chunks():
        for _ in range(settings.max_body_bytes // 65536 + 2):
            yield b"x" * 65536
    r = client.post("/auth/web/login", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_reset_password_lifts_the_strict_lock(db, monkeypatch, jwt_keys):
    monkeypatch.setattr(settings, "auth_private_key_path", jwt_keys[0])
    monkeypatch.setattr(settings, "auth_public_key_path", jwt_keys[1])
    from app.repositories.auth_repository import AuthRepository
    from app.services import auth_service as svc
    monkeypatch.setattr(settings, "require_email_verification", False)
    service = svc.AuthService(AuthRepository(db), mailer=lambda m: None)
    service.register("anna", "anna@example.com", PASSWORD, "10.0.0.1")
    for _ in range(5):
        with pytest.raises(svc.AuthError):
            service.login("anna", "wrong-password", "10.0.0.1")
    with pytest.raises(svc.TooManyAttempts):
        service.login("anna", PASSWORD, "10.0.0.1")
    user = db.query(User).filter_by(username="anna").one()
    monkeypatch.setattr(service, "_use_link", lambda token, purpose: user)
    service.reset_password("x" * 20, "a-brand-new-passphrase")
    assert service.login("anna", "a-brand-new-passphrase", "10.0.0.1")["access_token"]


def test_passwordless_account_takes_a_real_check(monkeypatch):
    burned = []
    monkeypatch.setattr(security, "burn_password_check", lambda pw: burned.append(pw))
    assert security.verify_password("anything", "!google-only") is False
    assert burned == ["anything"]


def test_renewed_cookie_never_overrides_the_routes_own(client, monkeypatch):
    """Access cookie expired → the refresh cookie renews it in the same request as a password change:
    the fresh cookie of the route must win over the renewed (now revoked) one."""
    from app import main
    from starlette.responses import Response
    resp = Response()
    resp.set_cookie(main.ACCESS_COOKIE, "fresh")
    assert any(v.startswith(f"{main.ACCESS_COOKIE}=") for v in resp.headers.getlist("set-cookie"))

    register(client)
    assert client.post("/auth/web/login", json={"login": "anna", "password": PASSWORD}).status_code == 200
    client.cookies.delete(main.ACCESS_COOKIE)  # as if it had expired; the refresh cookie remains
    r = client.post("/auth/web/password/change",
                    json={"old_password": PASSWORD, "new_password": "a-brand-new-passphrase"})
    assert r.status_code == 200
    access = [v for v in r.headers.get_list("set-cookie") if v.startswith(f"{main.ACCESS_COOKIE}=")]
    assert len(access) == 1
    assert client.get("/auth/me").status_code == 200
