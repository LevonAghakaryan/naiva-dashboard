"""Email: verification after registration, «send again», forgot / reset password, limits, pages."""
from __future__ import annotations

from datetime import datetime, timedelta


from app.integrations import email_sender
from app.models import EmailToken, User
from core.config import settings
from tests.test_auth import (  # noqa: F401  (fixtures)
    PASSWORD,
    client,
    clock,
    enable_2fa,
    jwt_keys,
    last_link,
    login,
    register,
)


def mails_to(addr: str) -> list:
    return [m for m in email_sender.outbox if m.to == addr]


def test_register_sends_link_and_login_waits(client, db):
    r = register(client, verify=False)
    assert r.status_code == 201 and r.json()["email_verified"] is False
    [mail] = mails_to("anna@example.com")
    assert "http://testserver/verify-email?token=" in mail.text and "Հաստատել email-ը" in mail.html

    # right password, not verified → 403 (wrong password still the usual 401: no hint for strangers)
    assert login(client).status_code == 403 and login(client).json()["detail"] == "email not verified"
    assert login(client, password="wrong-password").status_code == 401
    web = client.post("/auth/web/login", json={"login": "anna", "password": PASSWORD})
    assert web.status_code == 403 and web.json() == {"detail": "email not verified", "email": "anna@example.com"}

    token = last_link("anna@example.com", "/verify-email")
    assert client.post("/auth/email/verify", json={"token": token}).status_code == 200
    assert db.query(User).filter_by(username="anna").one().email_verified_at is not None
    assert login(client).status_code == 200
    # one-time
    assert client.post("/auth/email/verify", json={"token": token}).status_code == 400


def test_only_hash_of_token_is_stored(client, db):
    register(client, verify=False)
    token = last_link("anna@example.com", "/verify-email")
    row = db.query(EmailToken).one()
    assert row.token_hash != token and len(row.token_hash) == 64


def test_resend_replaces_old_link_and_hides_who_is_registered(client):
    register(client, verify=False)
    old = last_link("anna@example.com", "/verify-email")
    assert client.post("/auth/email/resend", json={"email": "ANNA@example.com"}).json() == {"ok": True}
    new = last_link("anna@example.com", "/verify-email")
    assert new != old
    assert client.post("/auth/email/verify", json={"token": old}).status_code == 400
    assert client.post("/auth/email/verify", json={"token": new}).status_code == 200

    # unknown or already verified address: same answer, no email
    before = len(email_sender.outbox)
    assert client.post("/auth/email/resend", json={"email": "nobody@example.com"}).json() == {"ok": True}
    assert client.post("/auth/email/resend", json={"email": "anna@example.com"}).json() == {"ok": True}
    assert len(email_sender.outbox) == before


def test_expired_link(client, db):
    register(client, verify=False)
    token = last_link("anna@example.com", "/verify-email")
    db.query(EmailToken).one().expires_at = datetime.now() - timedelta(minutes=1)
    db.commit()
    assert client.post("/auth/email/verify", json={"token": token}).status_code == 400


def test_email_limits(client):
    register(client, verify=False)  # 1st email to anna
    for _ in range(settings.email_max_per_window - 1):
        client.post("/auth/email/resend", json={"email": "anna@example.com"})
    n = len(mails_to("anna@example.com"))
    assert n == settings.email_max_per_window
    # over the per-address limit: still "ok", just no more emails
    assert client.post("/auth/email/resend", json={"email": "anna@example.com"}).status_code == 200
    assert len(mails_to("anna@example.com")) == n
    # one IP asking for many addresses → 429
    codes = {client.post("/auth/password/forgot", json={"email": f"x{i}@example.com"}).status_code for i in range(12)}
    assert 429 in codes


def test_forgot_and_reset_password(client, db):
    register(client)
    old_refresh = login(client).json()["refresh_token"]
    assert client.post("/auth/password/forgot", json={"email": "nobody@example.com"}).json() == {"ok": True}
    assert client.post("/auth/password/forgot", json={"email": "Anna@example.com"}).json() == {"ok": True}
    [mail] = [m for m in mails_to("anna@example.com") if "/reset-password" in m.text]
    assert "Ընտրել նոր գաղտնաբառ" in mail.html
    token = last_link("anna@example.com", "/reset-password")

    assert client.post("/auth/password/reset", json={"token": token, "new_password": "short"}).status_code == 422
    assert client.post("/auth/password/reset", json={"token": token, "new_password": "brand-new-pass"}).status_code == 200
    assert client.post("/auth/password/reset", json={"token": token, "new_password": "another-pass1"}).status_code == 400
    assert login(client).status_code == 401
    assert login(client, password="brand-new-pass").status_code == 200
    # every device logged out
    assert client.post("/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401
    # a verify link can't reset a password and vice versa
    client.post("/auth/password/forgot", json={"email": "anna@example.com"})
    reset = last_link("anna@example.com", "/reset-password")
    assert client.post("/auth/email/verify", json={"token": reset}).status_code == 400


def test_reset_also_verifies_email(client, db):
    register(client, verify=False)
    client.post("/auth/password/forgot", json={"email": "anna@example.com"})
    token = last_link("anna@example.com", "/reset-password")
    assert client.post("/auth/password/reset", json={"token": token, "new_password": "brand-new-pass"}).status_code == 200
    assert login(client, password="brand-new-pass").status_code == 200


def test_reset_keeps_2fa(client, clock):
    secret, _ = enable_2fa(client, clock)
    client.post("/auth/password/forgot", json={"email": "anna@example.com"})
    token = last_link("anna@example.com", "/reset-password")
    assert client.post("/auth/password/reset", json={"token": token, "new_password": "brand-new-pass"}).status_code == 200
    assert login(client, password="brand-new-pass").json()["requires_2fa"] is True


def test_verification_can_be_switched_off(client, monkeypatch):
    monkeypatch.setattr(settings, "require_email_verification", False)
    r = client.post("/auth/web/register", json={"username": "bob", "email": "bob@example.com", "password": PASSWORD})
    assert r.json()["email_verified"] is True and not email_sender.outbox
    assert client.get("/auth/me").status_code == 200  # logged in right away


def test_pages(client, db):
    assert client.get("/forgot-password").status_code == 200
    login_page = client.get("/login").text
    assert 'href="/forgot-password"' in login_page and 'id="step-unverified"' in login_page
    page = client.get("/reset-password?token=abc")
    assert page.status_code == 200 and 'data-token="abc"' in page.text and "no-referrer" in page.text
    bad = client.get("/verify-email?token=nope")
    assert bad.status_code == 200 and "Հղումը չի աշխատում" in bad.text and not bad.headers.get_list("set-cookie")

    # a 2FA user's link verifies but doesn't log in (they still need the code)
    register(client, verify=False)
    db.query(User).filter_by(username="anna").one().totp_enabled = True
    db.commit()
    ok = client.get(f"/verify-email?token={last_link('anna@example.com', '/verify-email')}")
    assert ok.status_code == 200 and "Email-ը հաստատված է" in ok.text and 'href="/login"' in ok.text
    assert not ok.headers.get_list("set-cookie")
