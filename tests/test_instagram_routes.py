"""OAuth routes: state (CSRF) check, cookie flags, redirects. Network and MySQL are faked."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import main
from app.dependencies import get_db
from app.integrations import instagram_graph
from app.models import IgAccount, User
from app.routers import instagram_api
from core.config import settings
from tests.conftest import IG_ID, Transport, act_as


def _user(db, email: str) -> User:
    u = User(email=email, name=email.split("@")[0], password_hash="x")
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def web(db, graph, monkeypatch):
    monkeypatch.setattr(instagram_graph, "urllib_transport", Transport(graph))
    started = []
    monkeypatch.setattr(instagram_api, "sync_in_background", lambda account_id: started.append(account_id))
    main.app.dependency_overrides[get_db] = lambda: db
    client = TestClient(main.app, base_url="http://localhost:8000", follow_redirects=False)
    client.started = started
    client.user = act_as(main.app, db, _user(db, "me@example.com"))
    yield client
    main.app.dependency_overrides.clear()


def _accounts(db) -> int:
    return db.scalar(select(func.count()).select_from(IgAccount))


def test_login_redirects_to_meta_with_httponly_state_cookie(web):
    r = web.get("/auth/instagram/login")
    assert r.status_code == 303 and r.headers["location"].startswith("https://www.facebook.com/v27.0/dialog/oauth")
    cookie = r.headers["set-cookie"]
    assert "ig_oauth_state=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    state = r.cookies["ig_oauth_state"]
    assert f"state={state}" in r.headers["location"]


def test_callback_without_matching_state_is_rejected(web, db, graph):
    web.get("/auth/instagram/login")
    r = web.get("/auth/instagram/callback", params={"code": "C", "state": "forged"})
    assert r.headers["location"] == "/analytics?ig=state"
    assert graph.calls == [] and _accounts(db) == 0  # the code was never used


def test_callback_without_cookie_is_rejected(web, db):
    web.cookies.clear()
    r = web.get("/auth/instagram/callback", params={"code": "C", "state": "x"})
    assert r.headers["location"] == "/analytics?ig=state" and _accounts(db) == 0


def test_callback_user_denied(web, db):
    state = web.get("/auth/instagram/login").cookies["ig_oauth_state"]
    r = web.get("/auth/instagram/callback", params={"error": "access_denied", "state": state})
    assert r.headers["location"] == "/analytics?ig=denied" and _accounts(db) == 0


def test_callback_success_connects_and_starts_sync(web, db):
    state = web.get("/auth/instagram/login").cookies["ig_oauth_state"]
    r = web.get("/auth/instagram/callback", params={"code": "C#_", "state": state})
    assert r.headers["location"] == "/analytics?ig=connected"
    assert _accounts(db) == 1 and len(web.started) == 1
    s = web.get("/api/instagram/status").json()
    assert s["connected"] and s["username"] == "real.creator" and s["configured"]
    assert "token" not in str(s).lower().replace("token_expires_at", "")


def test_routes_disabled_when_not_configured(web, monkeypatch):
    monkeypatch.setattr(settings, "meta_app_secret", "")
    assert web.get("/auth/instagram/login").status_code == 503


def test_sync_endpoint_needs_real_account(web):
    assert web.post("/api/instagram/sync").status_code == 409


def _connect(web):
    state = web.get("/auth/instagram/login").cookies["ig_oauth_state"]
    return web.get("/auth/instagram/callback", params={"code": "C", "state": state}).headers["location"]


def test_logged_out_goes_to_login(web):
    main.app.dependency_overrides.pop(instagram_api.get_optional_user)
    assert web.get("/auth/instagram/login").headers["location"] == "/login?next=/analytics"


def test_account_goes_to_the_logged_in_user(web, db):
    assert _connect(web) == "/analytics?ig=connected"
    assert db.scalar(select(IgAccount)).user_id == web.user.id


def test_reconnecting_the_same_account_refreshes_it(web, db):
    _connect(web)
    assert _connect(web) == "/analytics?ig=connected" and _accounts(db) == 1


def test_second_instagram_is_refused(web, db):
    db.add(IgAccount(user_id=web.user.id, ig_user_id="555", username="first.acc", access_token="x"))
    db.commit()
    assert _connect(web) == "/analytics?ig=limit" and _accounts(db) == 1


def test_account_of_a_placeholder_user_is_taken_over_with_its_data(web, db):
    from datetime import date

    from app.models import Competitor, Transaction
    from app.repositories.instagram_repository import InstagramRepository
    old = InstagramRepository(db).owner_for(IG_ID, "Old")
    db.add(IgAccount(user_id=old.id, ig_user_id=IG_ID, username="real.creator", access_token="x"))
    db.add(Competitor(user_id=old.id, username="rival"))
    db.add(Transaction(user_id=old.id, type="income", amount=500, occurred_at=date.today()))
    db.commit()
    old_id = old.id
    assert _connect(web) == "/analytics?ig=connected"
    db.expire_all()
    assert db.scalar(select(IgAccount)).user_id == web.user.id and _accounts(db) == 1
    assert db.scalar(select(Competitor)).user_id == web.user.id
    assert db.scalar(select(Transaction)).user_id == web.user.id
    assert db.get(User, old_id) is None


def test_instagram_of_another_user_is_refused(web, db):
    other = _user(db, "other@example.com")
    db.add(IgAccount(user_id=other.id, ig_user_id=IG_ID, username="real.creator", access_token="x"))
    db.commit()
    assert _connect(web) == "/analytics?ig=taken"
    assert db.scalar(select(IgAccount)).user_id == other.id
