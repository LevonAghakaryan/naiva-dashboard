"""Everyone sees only their own data. Two bloggers with data everywhere: A asks for B's ids, looks for B in
every list and page, and gets nothing.

A new endpoint with an id in its path must be added to `id_calls` (test_every_id_path_is_tried fails until it is).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import models as m
from app.auth_cookies import ACCESS_COOKIE
from app.dependencies import get_db
from app.main import app
from app.services import media_service
from core import security
from core.config import settings
from core.database import Base
from tests.test_auth import jwt_keys  # noqa: F401  (fixture)

B_TEXT, B_NUMBER = "SECRETB", 987654  # every row of B contains one of them

READS = [
    "/api/analytics/page", "/api/analytics/posts", "/api/analytics/audience", "/api/analytics/active-hours",
    "/api/finance/page", "/api/finance/year", "/api/competitors/page", "/api/home/page",
    "/api/inbox/conversations", "/api/inbox/conversations?q=secret", "/api/inbox/conversations?filter=collab",
    "/api/inbox/summary", "/api/bots/meta", "/api/bots/rules", "/api/bots/media", "/api/bots/stats",
    "/api/bots/ai-settings", "/api/billing/page", "/api/instagram/status", "/auth/me",
]
PAGES = ["/home", "/analytics", "/finance", "/inbox", "/competitors", "/billing", "/account"]
# The .env token's live data: only for the owner of that Instagram (see test_live_api_is_owner_only).
LIVE = ["/api/instagram/profile", "/api/instagram/media", "/api/instagram/media/{media_id}",
        "/api/instagram/media/{media_id}/comments", "/api/instagram/insights"]


def has_b(text: str) -> bool:
    return B_TEXT.lower() in text.lower() or str(B_NUMBER) in text


def make_blogger(db, text: str, n: int) -> dict[str, int]:
    now = datetime.now().replace(microsecond=0)
    today, yesterday, low = date.today(), now - timedelta(days=1), text.lower()

    def add(obj):
        db.add(obj)
        db.flush()
        return obj

    user = add(m.User(username=f"user{low}", email=f"{low}@example.com", password_hash="!x", name=f"{text} name",
                      plan="pro", email_verified_at=now))
    acc = m.IgAccount(user_id=user.id, ig_user_id=f"1784{n}", username=f"{low}_ig", access_token="",
                      followers_count=n, media_count=1)
    acc.set_access_token("token")
    add(acc)
    post = add(m.Post(ig_account_id=acc.id, ig_media_id=f"90{n}", type="post", posted_at=yesterday,
                      caption=f"{text} caption", permalink=f"https://example.com/{text}",
                      thumbnail_url=f"https://x.cdninstagram.com/{text}.jpg"))
    add(m.PostStats(post_id=post.id, likes=n, views=n))
    add(m.AccountDailyStats(ig_account_id=acc.id, day=yesterday.date(), followers=n, reach=n, views=n))
    add(m.AudienceStats(ig_account_id=acc.id, day=today, breakdown="city", label=f"{text} city", value=n))
    contact = add(m.Contact(ig_account_id=acc.id, ig_scoped_id=f"55{n}", name=f"{text} contact",
                            username=f"{low}_contact", profile_pic_url=f"https://x.cdninstagram.com/{text}_c.jpg"))
    rule = add(m.BotRule(ig_account_id=acc.id, name=f"{text} rule", trigger_type="dm_keyword", match_mode="keywords",
                         keywords=[f"{text} word"], config={}, status="paused"))
    # the 24h window is closed, so sending is refused (409) before Instagram is called
    conv = add(m.Conversation(ig_account_id=acc.id, contact_id=contact.id, last_message_at=now,
                              window_expires_at=yesterday, unread_count=1, category="collab",
                              source_rule_id=rule.id, source_media_id=post.id, source_comment_text=f"{text} comment"))
    add(m.Message(conversation_id=conv.id, direction="in", sender="contact", message_type="text",
                  body=f"{text} secret message", sent_at=now))
    add(m.AiSettings(ig_account_id=acc.id, about=f"{text} about"))
    category = add(m.Category(user_id=user.id, name=f"{text} category", type="income"))
    deal = add(m.Deal(user_id=user.id, brand_name=f"{text} brand", contact_id=contact.id))
    tx = add(m.Transaction(user_id=user.id, type="income", amount=n, occurred_at=today, status="pending",
                           description=f"{text} tx", deal_id=deal.id, category_id=category.id))
    comp = add(m.Competitor(user_id=user.id, username=f"{low}_comp", name=f"{text} comp"))
    add(m.CompetitorDailyStats(competitor_id=comp.id, day=today, followers=n, media_count=1))
    comp_post = add(m.CompetitorPost(competitor_id=comp.id, ig_media_id=f"77{n}", type="post", posted_at=yesterday,
                                     caption=f"{text} post", likes=n, comments=1))
    sub = add(m.Subscription(user_id=user.id, plan_code="pro", status="active", current_period_start=now,
                             current_period_end=now + timedelta(days=20), card_mask=f"{n}****"))
    payment = add(m.Payment(user_id=user.id, user_email=user.email, subscription_id=sub.id, plan_code="pro",
                            kind="initial", amount=n, provider="x", status="paid", card_mask=f"{n}****"))
    return {"user": user.id, "post": post.id, "contact": contact.id, "rule": rule.id, "conv": conv.id,
            "category": category.id, "tx": tx.id, "comp": comp.id, "comp_post": comp_post.id, "payment": payment.id}


def tx_body(**extra) -> dict:
    return {"type": "income", "amount": 5, "date": date.today().isoformat(), **extra}


def id_calls(ids: dict[str, int]) -> list[tuple[str, str, dict[str, int], dict | None, int]]:
    """(method, path, path ids, body, what the owner gets). Deletes last: the owner runs them too."""
    conv, rule, tx = {"conv_id": ids["conv"]}, {"rule_id": ids["rule"]}, {"tx_id": ids["tx"]}
    contact = {"contact_id": ids["contact"]}
    return [
        ("GET", "/api/finance/contacts/{contact_id}", contact, None, 200),
        ("PUT", "/api/finance/transactions/{tx_id}", tx, tx_body(), 200),
        ("POST", "/api/finance/transactions/{tx_id}/confirm", tx, None, 200),
        ("GET", "/api/inbox/conversations/{conv_id}/messages", conv, None, 200),
        ("POST", "/api/inbox/conversations/{conv_id}/messages", conv, {"text": "hi"}, 409),
        ("PATCH", "/api/inbox/conversations/{conv_id}", conv, {"is_important": True}, 200),
        ("POST", "/api/inbox/conversations/{conv_id}/read", conv, None, 204),
        ("GET", "/api/inbox/conversations/{conv_id}/ai-suggestions", conv, None, 200),
        ("POST", "/api/inbox/conversations/{conv_id}/deal", conv, None, 200),
        ("GET", "/api/bots/rules/{rule_id}", rule, None, 200),
        ("PUT", "/api/bots/rules/{rule_id}", rule, {"name": "x", "match_mode": "any", "config": {}}, 200),
        ("POST", "/api/bots/rules/{rule_id}/activate", rule, None, 200),
        ("POST", "/api/bots/rules/{rule_id}/pause", rule, None, 200),
        ("POST", "/api/bots/rules/{rule_id}/duplicate", rule, None, 201),
        ("GET", "/api/media/contacts/{contact_id}/avatar", contact, None, 200),
        ("GET", "/api/media/{post_id}/thumb", {"post_id": ids["post"]}, None, 200),
        ("PUT", "/api/competitors/posts/{post_id}/collab", {"post_id": ids["comp_post"]},
         {"is_collab": True, "likes": 1}, 204),
        ("DELETE", "/api/finance/transactions/{tx_id}", tx, None, 204),
        ("DELETE", "/api/finance/categories/{category_id}", {"category_id": ids["category"]}, None, 204),
        ("DELETE", "/api/competitors/{competitor_id}", {"competitor_id": ids["comp"]}, None, 204),
        ("DELETE", "/api/bots/rules/{rule_id}", rule, None, 204),
        ("POST", "/api/billing/payments/{payment_id}/refund", {"payment_id": ids["payment"]}, None, 403),  # admin
    ]


class World:
    def __init__(self, db):
        self.db = db
        db.add(m.Plan(code="pro", name="Pro", price_amd=6000))
        self.a = make_blogger(db, "OWNAAA", 111111)
        self.b = make_blogger(db, B_TEXT, B_NUMBER)
        newbie = m.User(username="newbie", email="new@example.com", password_hash="!x", name="New",
                        email_verified_at=datetime.now())
        db.add(newbie)
        db.commit()
        self.newbie = {"user": newbie.id}  # no Instagram

    def client(self, who: dict[str, int] | None) -> TestClient:
        client = TestClient(app, base_url=settings.public_base_url, follow_redirects=False)
        if who:
            token = security.create_access_token(self.db.get(m.User, who["user"]))
            client.headers["Cookie"] = f"{ACCESS_COOKIE}={token}"
        return client

    def rows_of_b(self) -> dict[str, list]:
        with self.db.get_bind().connect() as cx:
            return {t.name: [r for r in (tuple(map(str, x)) for x in cx.execute(select(t))) if has_b(" ".join(r))]
                    for t in Base.metadata.sorted_tables}


@pytest.fixture
def world(db, monkeypatch, tmp_path, jwt_keys):  # noqa: F811
    monkeypatch.setattr(settings, "auth_private_key_path", jwt_keys[0])
    monkeypatch.setattr(settings, "auth_public_key_path", jwt_keys[1])
    monkeypatch.setattr(settings, "instagram_sync", False)
    # pictures: no network, and never the project's data/thumbs
    monkeypatch.setattr(media_service.MediaService.__init__, "__defaults__", (tmp_path,))
    monkeypatch.setattr(media_service, "_download", lambda url: url.encode() if url else None)
    session = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)

    def own_session():  # like the live app: every request has its own
        with session() as s:
            yield s

    app.dependency_overrides[get_db] = own_session
    yield World(db)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("who", ["a", "newbie"])
def test_ids_of_another_user_are_refused(world, who):
    client, before = world.client(getattr(world, who)), world.rows_of_b()
    refused = (403, 404) if who == "a" else (403, 404, 409)  # 409: connect Instagram first
    for method, path, ids, body, _ in id_calls(world.b):
        r = client.request(method, path.format(**ids), json=body)
        nothing = path.endswith("/ai-suggestions") and r.json() == {"items": []}  # AI is off: empty for everyone
        assert (r.status_code in refused or nothing) and not has_b(r.text), (method, path, r.status_code, r.text)
    assert world.rows_of_b() == before


def test_owner_reaches_the_same_ids(world):
    """Otherwise the refusals above could come from a broken request."""
    client = world.client(world.b)
    for method, path, ids, body, expected in id_calls(world.b):
        r = client.request(method, path.format(**ids), json=body)
        assert r.status_code == expected, (method, path, r.status_code, r.text)


def test_foreign_ids_inside_own_requests_are_refused(world):
    client, before = world.client(world.a), world.rows_of_b()
    rule = client.post("/api/bots/rules", json={"trigger_type": "comment"}).json()["id"]
    for method, path, body in [
        ("POST", "/api/finance/transactions", tx_body(contact_id=world.b["contact"])),
        ("POST", "/api/finance/transactions", tx_body(category_id=world.b["category"])),
        ("PUT", f"/api/finance/transactions/{world.a['tx']}", tx_body(contact_id=world.b["contact"])),
        ("PUT", f"/api/bots/rules/{rule}", {"name": "x", "match_mode": "any", "config": {},
                                            "media_mode": "specific", "media_id": world.b["post"]}),
    ]:
        r = client.request(method, path, json=body)
        # a text detail = our own refusal; a list would mean the body itself was malformed
        assert r.status_code in (404, 422) and isinstance(r.json()["detail"], str), (method, path, r.text)
        assert not has_b(r.text)
    assert world.rows_of_b() == before


@pytest.mark.parametrize("who", ["a", "newbie"])
def test_lists_and_pages_show_nothing_of_others(world, who):
    client = world.client(getattr(world, who))
    for url in READS + PAGES:
        r = client.get(url)
        assert r.status_code == 200 and not has_b(r.text), (url, r.status_code)
        if who == "newbie":
            assert "ownaaa" not in r.text.lower() and "111111" not in r.text, url


def test_owner_sees_own_marker(world):
    """The markers really appear in the answers, so their absence above means something."""
    client = world.client(world.b)
    for url in ("/api/analytics/page", "/api/analytics/posts", "/api/analytics/audience", "/api/finance/page",
                "/api/competitors/page", "/api/home/page", "/api/inbox/conversations", "/api/bots/meta",
                "/api/bots/rules", "/api/bots/media", "/api/bots/ai-settings", "/api/billing/page"):
        assert has_b(client.get(url).text), url


def test_live_api_is_owner_only(world, monkeypatch):
    monkeypatch.setattr(settings, "instagram_account_id", f"1784{B_NUMBER}")
    monkeypatch.setattr(settings, "instagram_access_token", "token")
    client = world.client(world.a)
    for path in LIVE:
        assert client.get(path.format(media_id=123)).status_code == 403, path


def test_everything_needs_a_login(world):
    client = world.client(None)
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api/") and path != "/api/health":
            for method in methods:
                r = client.request(method.upper(), re.sub(r"\{.*?\}", "1", path), json={})
                assert r.status_code == 401, (method, path, r.status_code)
    for page in PAGES:
        r = client.get(page)
        assert r.status_code == 303 and r.headers["location"].startswith("/login"), page


def test_every_id_path_is_tried(world):
    """A new endpoint with an id: add it to id_calls (or LIVE)."""
    tried = {(method, path) for method, path, *_ in id_calls(world.b)} | {("GET", path) for path in LIVE}
    known = {(method.upper(), path) for path, methods in app.openapi()["paths"].items() for method in methods
             if path.startswith("/api/") and "{" in path}
    assert known - tried == set()
