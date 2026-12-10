"""Web login: httpOnly cookies, silent access renewal, pages (/login, /register, /account)."""
from __future__ import annotations

import pyotp
import pytest

from app.auth_cookies import ACCESS_COOKIE, REFRESH_COOKIE
from tests.test_auth import PASSWORD, client, clock, jwt_keys, last_link  # noqa: F401  (fixtures)


def web_register(client, username="anna", email="anna@example.com"):
    """Registers on the page, then opens the link from the email (which logs in). Returns that response."""
    r = client.post("/auth/web/register", json={"username": username, "email": email, "password": PASSWORD})
    assert r.status_code == 201 and r.json()["email_verified"] is False
    assert not r.headers.get_list("set-cookie")  # not logged in before the link
    return client.get(f"/verify-email?token={last_link(email, '/verify-email')}")


def test_verification_link_logs_in_with_httponly_cookies(client):
    r = web_register(client)
    assert r.status_code == 200 and "Email-ը հաստատված է" in r.text
    set_cookie = " ".join(r.headers.get_list("set-cookie")).lower()
    assert ACCESS_COOKIE in set_cookie and REFRESH_COOKIE in set_cookie
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie
    assert "access_token" not in r.text  # tokens never in the body
    me = client.get("/auth/me")  # cookie only, no header
    assert me.status_code == 200 and me.json()["username"] == "anna"


def test_web_login_and_logout(client):
    web_register(client)
    client.cookies.clear()
    assert client.get("/auth/me").status_code == 401
    bad = client.post("/auth/web/login", json={"login": "anna", "password": "wrong-pass"})
    assert bad.status_code == 401
    r = client.post("/auth/web/login", json={"login": "ANNA@example.com", "password": PASSWORD})
    assert r.json() == {"ok": True, "requires_2fa": False, "temp_token": None}
    assert client.get("/auth/me").status_code == 200
    client.post("/auth/web/logout")
    assert client.get("/auth/me").status_code == 401


def test_expired_access_cookie_is_renewed_from_refresh(client):
    web_register(client)
    refresh = client.cookies.get(REFRESH_COOKIE)
    client.cookies.clear()
    # an expired/garbage access cookie + a valid refresh cookie, as a browser would send them
    r = client.get("/auth/me", headers={"Cookie": f"{ACCESS_COOKIE}=garbage; {REFRESH_COOKIE}={refresh}"})
    assert r.status_code == 200
    assert f"{ACCESS_COOKIE}=" in " ".join(r.headers.get_list("set-cookie"))


def test_logout_all_kills_refresh_cookie(client):
    web_register(client)
    refresh = client.cookies.get(REFRESH_COOKIE)
    client.post("/auth/web/logout-all")
    client.cookies.set(REFRESH_COOKIE, refresh)  # a stolen copy
    assert client.get("/auth/me").status_code == 401


def test_web_2fa_flow_and_password_change(client, clock):
    web_register(client)
    secret = client.post("/auth/2fa/setup").json()["secret"]
    assert client.post("/auth/2fa/confirm", json={"code": pyotp.TOTP(secret).at(clock())}).status_code == 200
    clock.tick()
    client.cookies.clear()

    r = client.post("/auth/web/login", json={"login": "anna", "password": PASSWORD}).json()
    assert r["ok"] is False and r["requires_2fa"] is True
    assert client.get("/auth/me").status_code == 401  # no cookies yet
    ok = client.post("/auth/web/login/2fa", json={"temp_token": r["temp_token"], "code": pyotp.TOTP(secret).at(clock())})
    assert ok.status_code == 200 and client.get("/auth/me").json()["totp_enabled"] is True
    clock.tick()

    # password change keeps this browser logged in (fresh cookies), needs the 2FA code
    r = client.post("/auth/web/password/change", json={"old_password": PASSWORD, "new_password": "new-pass-123"})
    assert r.status_code == 401
    r = client.post("/auth/web/password/change", json={"old_password": PASSWORD, "new_password": "new-pass-123",
                                                       "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200
    client.cookies.delete(ACCESS_COOKIE)
    assert client.get("/auth/me").status_code == 200  # renewed from the NEW refresh cookie
    clock.tick()

    r = client.post("/auth/web/2fa/disable", json={"password": "new-pass-123", "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200 and client.get("/auth/me").json()["totp_enabled"] is False


def test_pages(client):
    assert client.get("/login").status_code == 200
    assert client.get("/register").status_code == 200
    r = client.get("/account", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/account"
    assert 'href="/login"' in client.get("/").text

    web_register(client)
    page = client.get("/account")
    assert page.status_code == 200 and "anna" in page.text and "Խորհուրդ ենք տալիս" in page.text
    assert client.get("/login", follow_redirects=False).headers["location"] == "/home"
    assert client.get("/register", follow_redirects=False).headers["location"] == "/home"


@pytest.mark.parametrize("nxt, expected", [
    ("/finance", "/finance"), ("//evil.com", "/home"), ("https://evil.com", "/home"), ("/\\evil.com", "/home"),
])
def test_login_next_stays_on_site(client, nxt, expected):
    web_register(client)
    assert client.get(f"/login?next={nxt}", follow_redirects=False).headers["location"] == expected
