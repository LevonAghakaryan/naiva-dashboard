"""Competitors: collab posts marked and corrected by the user (SQLite, no network)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.dependencies import get_db
from app.integrations.instagram_discovery import DiscoveredAccount, DiscoveredPost
from app.main import app
from app.models import Competitor, CompetitorDailyStats, CompetitorPost, IgAccount, User
from app.repositories.analytics_repository import AnalyticsRepository
from app.repositories.competitor_repository import CompetitorRepository
from app.services import competitor_service
from app.services.competitor_service import CompetitorService
from core.config import settings
from tests.conftest import act_as


def _user(db, name):
    user = User(email=f"{name}@example.com", name=name, password_hash="x")
    db.add(user)
    db.flush()
    db.add(IgAccount(user_id=user.id, ig_user_id=f"demo_{name}", username=name, access_token="t"))
    comp = Competitor(user_id=user.id, username="rival")
    comp.daily_stats.append(CompetitorDailyStats(day=datetime.now().date(), followers=1000, media_count=2))
    when = datetime.now() - timedelta(hours=2)
    for mid, likes in (("m1", 56), ("m2", 10)):
        comp.posts.append(CompetitorPost(ig_media_id=mid, type="reels", likes=likes, comments=4, views=300, posted_at=when))
    db.add(comp)
    db.commit()
    return user, comp


@pytest.fixture
def env(db, monkeypatch):
    monkeypatch.setattr(settings, "instagram_sync", False)
    user, comp = _user(db, "me")
    app.dependency_overrides[get_db] = lambda: db
    act_as(app, db, user)
    yield TestClient(app), db, user, comp
    app.dependency_overrides.clear()


def _page(client):
    d = client.get("/api/competitors/page?days=7").json()
    return d["participants"][1]["metrics"], {p["id"]: p for p in d["posts"]}


def test_typed_numbers_are_shown_and_counted(env):
    client, _, _, comp = env
    post = comp.posts[0]
    r = client.put(f"/api/competitors/posts/{post.id}/collab", json={"is_collab": True, "likes": 500, "comments": 4})
    assert r.status_code == 204
    metrics, posts = _page(client)
    p = posts[post.id]
    assert (p["likes"], p["comments"], p["views"]) == (500, 4, 300) and p["is_collab"] and p["is_edited"]
    assert p["ig_likes"] == 56 and metrics["likes"] == 510 and metrics["comments"] == 8
    assert post.manual_comments is None  # same as Instagram's: keeps following the sync


def test_sync_keeps_typed_numbers(env, monkeypatch):
    client, db, user, comp = env
    post = comp.posts[0]
    client.put(f"/api/competitors/posts/{post.id}/collab", json={"is_collab": True, "likes": 500})
    found = DiscoveredAccount(ig_user_id="9", username="rival", name=None, biography=None, website=None,
                              profile_picture_url=None, followers=1000, follows=1, media_count=2, posts=[DiscoveredPost(
                                  ig_media_id="m1", type="reels", caption=None, permalink=None, media_url=None,
                                  thumbnail_url=None, likes=70, comments=9, views=400, posted_at=post.posted_at)])
    service = CompetitorService(CompetitorRepository(db), AnalyticsRepository(db), db.query(IgAccount).one())
    monkeypatch.setattr(service, "_discover", lambda username: found)
    assert service.sync_all() == {"rival": "ok"}
    p = _page(client)[1][post.id]
    assert (p["likes"], p["comments"], p["views"], p["ig_likes"]) == (500, 9, 400, 70) and p["is_collab"]


def test_reset_and_unmark(env):
    client, _, _, comp = env
    url = f"/api/competitors/posts/{comp.posts[0].id}/collab"
    client.put(url, json={"is_collab": True, "likes": 500})
    client.put(url, json={"is_collab": True})
    p = _page(client)[1][comp.posts[0].id]
    assert p["likes"] == 56 and p["is_collab"] and not p["is_edited"]
    client.put(url, json={"is_collab": False, "likes": 900})  # numbers belong only to collab posts
    p = _page(client)[1][comp.posts[0].id]
    assert p["likes"] == 56 and not p["is_collab"] and not p["is_edited"]


def test_collab_counts_for_the_named_collaborator_too(env):
    client, db, user, comp = env
    partner = Competitor(user_id=user.id, username="partner")
    partner.daily_stats.append(CompetitorDailyStats(day=datetime.now().date(), followers=2000, media_count=1))
    db.add(partner)
    db.commit()
    url = f"/api/competitors/posts/{comp.posts[0].id}/collab"
    who = ["@Partner", "https://www.instagram.com/me/", "partner", "rival", "not.tracked"]
    assert client.put(url, json={"is_collab": True, "likes": 500, "collab_with": who}).status_code == 204
    d = client.get("/api/competitors/page?days=7").json()
    people = {p["handle"]: p for p in d["participants"]}
    assert people["rival"]["metrics"]["likes"] == 510 and people["rival"]["post_count"] == 2
    for handle in ("partner", "me"):
        assert people[handle]["post_count"] == 1, handle
        assert (people[handle]["metrics"]["likes"], people[handle]["metrics"]["views"]) == (500, 300)
    post = next(p for p in d["posts"] if p["id"] == comp.posts[0].id)
    assert post["collab_with"] == ["partner", "me", "not.tracked"] and len(d["posts"]) == 2  # listed once

    client.put(url, json={"is_collab": False, "collab_with": ["partner"]})
    d = client.get("/api/competitors/page?days=7").json()
    assert {p["handle"]: p["post_count"] for p in d["participants"]} == {"me": 0, "rival": 2, "partner": 0}


def test_bad_collaborators_refused(env):
    client, _, _, comp = env
    url = f"/api/competitors/posts/{comp.posts[0].id}/collab"
    for bad in (["a b"], ["x" * 31], [""], [f"u{i}" for i in range(6)]):
        assert client.put(url, json={"is_collab": True, "collab_with": bad}).status_code == 422, bad


def test_bad_numbers_and_foreign_posts_refused(env):
    client, db, _, comp = env
    url = f"/api/competitors/posts/{comp.posts[0].id}/collab"
    for bad in (-1, 1.5, "12", 5_000_000_000, True):
        assert client.put(url, json={"is_collab": True, "likes": bad}).status_code == 422, bad
    _, other = _user(db, "other")
    r = client.put(f"/api/competitors/posts/{other.posts[0].id}/collab", json={"is_collab": True, "likes": 1})
    assert r.status_code == 404 and not other.posts[0].is_collab


def test_quick_page_after_saving_does_not_ask_instagram_again(env, monkeypatch):
    client, db, user, comp = env
    monkeypatch.setattr(settings, "instagram_sync", True)
    acc = db.query(IgAccount).filter_by(user_id=user.id).one()
    acc.ig_user_id = "178"
    db.commit()
    calls = []

    def discover(self, username):
        calls.append(username)
        return DiscoveredAccount(ig_user_id="178", username=username, name=None, biography=None, website=None,
                                 profile_picture_url=None, followers=100, follows=1, media_count=0, posts=[])

    monkeypatch.setattr(CompetitorService, "_discover", discover)
    monkeypatch.setattr(competitor_service, "_MY_PUBLIC_CACHE", {})
    monkeypatch.setattr(competitor_service, "MY_PUBLIC_TTL", -1)  # always expired
    client.get("/api/competitors/page?days=7")
    client.put(f"/api/competitors/posts/{comp.posts[0].id}/collab", json={"is_collab": True, "likes": 500})
    d = client.get("/api/competitors/page?days=7&quick=1").json()
    assert len(calls) == 1 and d["participants"][1]["metrics"]["likes"] == 510
    client.get("/api/competitors/page?days=7")
    assert len(calls) == 2
