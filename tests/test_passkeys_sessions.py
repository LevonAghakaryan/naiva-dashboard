"""Passkeys (WebAuthn, with a software authenticator), refresh token rotation, server-side logout,
the Redis limiter and the security log."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import struct

import cbor2
import fakeredis
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from app.models import Passkey, RefreshToken, User
from core.config import settings
from core.rate_limit import RedisFailureLimiter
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
RP_ID = "testserver"


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class SoftAuthenticator:
    """A passkey on a fake device: ES256 key, user verification always done."""

    def __init__(self, rp_id=RP_ID, origin=ORIGIN):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(16)
        self.count = 0
        self.rp_id, self.origin = rp_id, origin

    def _cose(self) -> bytes:
        n = self.key.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})

    def _client_data(self, kind: str, challenge: str) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}).encode()

    def create(self, options: dict) -> dict:
        auth_data = (hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x45]) + struct.pack(">I", self.count)
                     + b"\0" * 16 + struct.pack(">H", len(self.cred_id)) + self.cred_id + self._cose())
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        cd = self._client_data("webauthn.create", options["challenge"])
        return {"id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64(cd), "attestationObject": b64(att), "transports": ["internal"]}}

    def get(self, options: dict, count_step: int = 1) -> dict:
        self.count += count_step
        auth_data = hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x05]) + struct.pack(">I", self.count)
        cd = self._client_data("webauthn.get", options["challenge"])
        sig = self.key.sign(auth_data + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64(cd), "authenticatorData": b64(auth_data),
                             "signature": b64(sig), "userHandle": b64(b"x")}}


def web_login(client):
    r = client.post("/auth/web/login", json={"login": "anna", "password": PASSWORD})
    assert r.status_code == 200, r.text


def add_passkey(client, device: SoftAuthenticator, password=PASSWORD) -> dict:
    opts = client.post("/auth/passkeys/register/options", json={"password": password})
    assert opts.status_code == 200, opts.text
    r = client.post("/auth/passkeys/register/verify", json={"credential": device.create(opts.json()), "name": "iPhone"})
    assert r.status_code == 200, r.text
    return r.json()


def passkey_login(client, device: SoftAuthenticator, **kw):
    opts = client.post("/auth/web/passkey/options").json()
    assert opts["rpId"] == RP_ID and opts["userVerification"] == "required"
    return client.post("/auth/web/passkey/verify", json={"credential": device.get(opts, **kw)})


# ---------- passkeys
def test_passkey_register_and_login(client, db):
    register(client)
    web_login(client)
    device = SoftAuthenticator()
    pk = add_passkey(client, device)
    assert pk["name"] == "iPhone"
    assert [p["id"] for p in client.get("/auth/passkeys").json()] == [pk["id"]]

    client.post("/auth/web/logout")
    client.cookies.clear()
    r = passkey_login(client, device)
    assert r.status_code == 200, r.text
    assert client.get("/auth/me").json()["username"] == "anna"  # logged in by the cookies
    assert db.query(Passkey).one().sign_count == device.count


def test_passkey_skips_2fa(client, clock):
    import pyotp  # noqa: PLC0415
    secret, _ = enable_2fa(client, clock)
    temp = client.post("/auth/web/login", json={"login": "anna", "password": PASSWORD}).json()["temp_token"]
    r = client.post("/auth/web/login/2fa", json={"temp_token": temp, "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200, r.text
    device = SoftAuthenticator()
    add_passkey(client, device)
    client.post("/auth/web/logout")
    client.cookies.clear()
    assert passkey_login(client, device).status_code == 200  # the device did the second factor
    assert client.get("/auth/me").json()["totp_enabled"] is True


def test_adding_a_passkey_needs_the_password(client):
    register(client)
    web_login(client)
    r = client.post("/auth/passkeys/register/options", json={"password": "wrong-password"})
    assert r.status_code == 401
    r = client.post("/auth/passkeys/register/options", json={})
    assert r.status_code == 401


def test_passkey_from_another_site_is_refused(client):
    register(client)
    web_login(client)
    phishing = SoftAuthenticator(origin="https://creatorly-login.evil")
    opts = client.post("/auth/passkeys/register/options", json={"password": PASSWORD}).json()
    r = client.post("/auth/passkeys/register/verify", json={"credential": phishing.create(opts)})
    assert r.status_code == 400


def test_passkey_challenge_is_one_use(client):
    register(client)
    web_login(client)
    device = SoftAuthenticator()
    add_passkey(client, device)
    opts = client.post("/auth/web/passkey/options").json()
    answer = device.get(opts)
    assert client.post("/auth/web/passkey/verify", json={"credential": answer}).status_code == 200
    replay = client.post("/auth/web/passkey/verify", json={"credential": answer})
    assert replay.status_code in (400, 401)


def test_unknown_passkey_and_bad_signature(client):
    register(client)
    web_login(client)
    device = SoftAuthenticator()
    add_passkey(client, device)
    stranger = SoftAuthenticator()
    assert passkey_login(client, stranger).status_code == 401
    # right id, wrong key (a forged answer)
    forged = SoftAuthenticator()
    forged.cred_id = device.cred_id
    assert passkey_login(client, forged).status_code == 401


def test_cloned_passkey_counter_is_refused(client):
    register(client)
    web_login(client)
    device = SoftAuthenticator()
    add_passkey(client, device)
    assert passkey_login(client, device, count_step=5).status_code == 200
    device.count = 1  # a copy of the key with an older counter
    assert passkey_login(client, device, count_step=0).status_code == 401


def test_delete_passkey(client):
    register(client)
    web_login(client)
    device = SoftAuthenticator()
    pk = add_passkey(client, device)
    assert client.delete(f"/auth/passkeys/{pk['id']}").status_code == 204
    assert client.get("/auth/passkeys").json() == []
    client.cookies.clear()
    assert passkey_login(client, device).status_code == 401


# ---------- refresh token rotation
def test_refresh_rotates_and_detects_reuse(client, db, monkeypatch):
    from app.services import auth_service  # noqa: PLC0415
    register(client)
    first = tokens(client)["refresh_token"]
    r = client.post("/auth/refresh", json={"refresh_token": first})
    assert r.status_code == 200
    second = r.json()["refresh_token"]
    assert second and second != first

    # within the grace period the spent one still gives an access token (parallel requests), no new refresh
    again = client.post("/auth/refresh", json={"refresh_token": first}).json()
    assert again["access_token"] and again.get("refresh_token") is None

    # after the grace period: a spent token = stolen → the whole session dies, the newer token too
    monkeypatch.setattr(auth_service, "REFRESH_REUSE_GRACE", auth_service.timedelta(seconds=-1))
    assert client.post("/auth/refresh", json={"refresh_token": first}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": second}).status_code == 401
    assert db.query(RefreshToken).filter(RefreshToken.revoked_at.is_(None)).count() == 0


def test_other_sessions_survive_reuse_of_one(client, db, monkeypatch):
    from app.services import auth_service  # noqa: PLC0415
    register(client)
    phone = tokens(client)["refresh_token"]
    laptop = tokens(client)["refresh_token"]
    client.post("/auth/refresh", json={"refresh_token": phone})
    monkeypatch.setattr(auth_service, "REFRESH_REUSE_GRACE", auth_service.timedelta(seconds=-1))
    client.post("/auth/refresh", json={"refresh_token": phone})  # reuse → only the phone's session ends
    assert client.post("/auth/refresh", json={"refresh_token": laptop}).status_code == 200


def test_api_logout_revokes_on_the_server(client):
    register(client)
    t = tokens(client)
    assert client.post("/auth/logout", json={"refresh_token": t["refresh_token"]}).status_code == 200
    assert client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


def test_web_logout_kills_a_copied_refresh_cookie(client):
    register(client)
    web_login(client)
    stolen = client.cookies.get("cr_refresh")
    assert client.post("/auth/web/logout").status_code == 200
    assert client.post("/auth/refresh", json={"refresh_token": stolen}).status_code == 401


def test_cookie_refresh_rotates_the_refresh_cookie(client):
    register(client)
    web_login(client)
    old_refresh = client.cookies.get("cr_refresh")
    client.cookies.delete("cr_access")  # access expired
    r = client.get("/auth/me")
    assert r.status_code == 200
    assert client.cookies.get("cr_refresh") != old_refresh  # the browser got the next one


def test_logout_all_revokes_every_session(client, db):
    register(client)
    t1, t2 = tokens(client), tokens(client)
    client.post("/auth/logout-all", headers=bearer(t1["access_token"]))
    for t in (t1, t2):
        assert client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


def test_only_the_jti_hash_is_stored(client, db):
    register(client)
    t = tokens(client)
    import jwt  # noqa: PLC0415
    jti = jwt.decode(t["refresh_token"], options={"verify_signature": False})["jti"]
    row = db.query(RefreshToken).one()
    assert row.jti_hash == hashlib.sha256(jti.encode()).hexdigest() and jti not in row.jti_hash


# ---------- Redis limiter
def test_redis_limiter_shares_counts():
    r = fakeredis.FakeRedis()
    worker1 = RedisFailureLimiter("login", 3, 60, client=r)
    worker2 = RedisFailureLimiter("login", 3, 60, client=r)
    for _ in range(3):
        worker1.fail("pair:anna|1.2.3.4")
    assert worker2.blocked("pair:anna|1.2.3.4")
    assert not worker2.blocked("pair:anna|5.6.7.8")
    worker2.clear_prefix("pair:anna|")
    assert not worker1.blocked("pair:anna|1.2.3.4")


def test_redis_down_falls_back_to_memory():
    class Down:
        def pipeline(self):
            raise ConnectionError("down")

        def delete(self, *a):
            raise ConnectionError("down")

    lim = RedisFailureLimiter("login", 2, 60, client=Down())
    lim.fail("k")
    lim.fail("k")
    assert lim.blocked("k")  # still limited, from process memory


# ---------- security log
def test_security_log_has_events_but_no_secrets(client, caplog):
    caplog.set_level(logging.INFO, logger="creatorly.security")
    register(client)
    login(client, password="wrong-password-123")
    tokens(client)
    text = caplog.text
    assert '"event": "login_failed"' in text and '"event": "login"' in text
    assert "wrong-password-123" not in text and PASSWORD not in text


def test_csrf_refusal_is_logged(client, caplog):
    caplog.set_level(logging.WARNING, logger="creatorly.security")
    client.post("/auth/web/logout", headers={"Origin": "https://evil.example"})
    assert "csrf_refused" in caplog.text


def test_has_password(db):
    assert User(password_hash="$argon2id$v=19$m=8,t=1,p=1$x$y").has_password
    assert not User(password_hash="!google-only").has_password


def test_permissions_policy_allows_passkeys_on_our_pages(client):
    pp = client.get("/login").headers["permissions-policy"]
    assert "publickey-credentials-get=(self)" in pp and "publickey-credentials-create=(self)" in pp
    assert "camera=()" in pp


def test_login_page_has_passkey_button(client):
    assert "data-passkey-login" in client.get("/login").text


def test_account_page_shows_passkeys_and_password_form(client):
    register(client)
    web_login(client)
    html = client.get("/account").text
    assert 'id="pk"' in html and "data-pk-add" in html
    assert "data-pw-form" in html  # Argon2 users still see «change password» (has_password)


def test_google_only_user_without_2fa_cant_plant_a_passkey(client, db):
    register(client)
    web_login(client)
    user = db.query(User).filter_by(username="anna").one()
    user.password_hash = "!google-only"
    db.commit()
    r = client.post("/auth/passkeys/register/options", json={})
    assert r.status_code == 400 and "2FA" in r.json()["detail"]
