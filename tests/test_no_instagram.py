"""A logged-in user without Instagram: pages render with zeros + «Connect Instagram», writes are refused (409),
finance works, and nobody sees another user's data."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.dependencies import get_db, get_optional_user
from app.main import app
from app.models import IgAccount, User
from scripts.seed import seed
from tests.conftest import act_as


@pytest.fixture
def client(db):
    seed(db, date.today())  # someone else's account with data: must stay invisible
    newbie = User(email="new@example.com", name="Նոր", password_hash="x")
    db.add(newbie)
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    act_as(app, db, newbie)
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["/home", "/analytics", "/inbox", "/competitors"])
def test_pages_show_connect_banner(client, path):
    r = client.get(path)
    assert r.status_code == 200 and 'class="ig-banner"' in r.text and "/auth/instagram/login" in r.text


@pytest.mark.parametrize("path", ["/finance", "/account"])
def test_finance_and_account_have_no_banner(client, path):
    r = client.get(path)
    assert r.status_code == 200 and 'class="ig-banner"' not in r.text


def test_pages_need_login(client):
    app.dependency_overrides.pop(get_optional_user)
    assert client.get("/analytics").headers["location"] == "/login?next=/analytics"


def test_reads_return_zeros(client):
    assert client.get("/api/analytics/page").status_code == 200
    assert client.get("/api/home/page").status_code == 200
    assert client.get("/api/bots/rules").json()["items"] == []
    assert client.get("/api/bots/meta").json()["plan"] == "free"  # the «Բոտեր» tab opens
    assert client.get("/api/inbox/conversations").json()["items"] == []
    assert client.get("/api/competitors/page").status_code == 200


@pytest.mark.parametrize("path,body", [
    ("/api/bots/rules", {"name": "x"}),
    ("/api/competitors", {"username": "someone"}),
    ("/api/instagram/sync", None),
])
def test_writes_need_instagram(client, path, body):
    r = client.post(path, json=body)
    assert r.status_code == 409 and "Instagram" in r.json()["detail"]


def test_finance_works_without_instagram(client):
    r = client.post("/api/finance/transactions", json={
        "type": "income", "amount": 1000, "date": date.today().isoformat(), "title": "Գովազդ"})
    assert r.status_code == 201, r.text
    assert client.get("/api/finance/page").status_code == 200


def test_bots_tab_is_on_the_page(client):
    html = client.get("/inbox?tab=bots").text
    assert 'id="tab-bots"' in html and "js/bots.js" in html and "js/inbox-tabs.js" in html


def test_stand_in_account_is_never_saved(client, db):
    before = db.query(IgAccount).count()
    for path in ("/api/bots/meta", "/api/home/page", "/api/finance/page"):  # finance commits (default categories)
        assert client.get(path).status_code == 200
    db.commit()
    assert db.query(IgAccount).count() == before


def test_live_api_is_closed(client):
    assert client.get("/api/instagram/profile").status_code == 409
