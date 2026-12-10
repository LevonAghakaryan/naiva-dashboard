"""«Նամակներ» API on the demo inbox (scripts/seed_inbox.py), in-memory SQLite."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.dependencies import get_db
from app.main import app
from app.models import Conversation, Deal, Message
from app.services.inbox_service import now
from core.config import settings
from scripts.seed import seed
from tests.conftest import act_as


@pytest.fixture
def client(db):
    seed(db, date.today())
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    act_as(app, db)
    yield TestClient(app)
    app.dependency_overrides.clear()


def names(resp):
    return [i["contact"]["name"] for i in resp.json()["items"]]


def conv_id(db, name):
    return next(c.id for c in db.scalars(select(Conversation)) if c.contact.name == name)


def test_list_is_newest_first_with_flags(client):
    items = client.get("/api/inbox/conversations").json()["items"]
    assert len(items) == 8
    times = [i["last_message_at"] for i in items]
    assert times == sorted(times, reverse=True)
    by = {i["contact"]["name"]: i for i in items}
    assert by["City Mall"]["is_important"] and by["City Mall"]["unread_count"] == 2
    assert by["Մարիամ Ս."]["replied_by"] == "ai"
    assert by["Գոհար Ա."]["source_rule"]["name"] == "Գայդ Դիլիջան"


@pytest.mark.parametrize("flt,expected", [
    ("unread", {"City Mall", "Tour Armenia", "Sona Travel", "Լուսինե Մ.", "Գոհար Ա."}),
    ("feedback", {"Լուսինե Մ."}),
    ("automation", {"Գոհար Ա."}),
])
def test_filters(client, flt, expected):
    assert set(names(client.get("/api/inbox/conversations", params={"filter": flt}))) == expected


def test_search_by_name_username_and_text(client):
    assert names(client.get("/api/inbox/conversations", params={"q": "city"})) == ["City Mall"]
    assert names(client.get("/api/inbox/conversations", params={"q": "lusine"})) == ["Լուսինե Մ."]
    assert names(client.get("/api/inbox/conversations", params={"q": "Ջերմուկ"})) == ["Sona Travel"]


def test_cursor_pagination_covers_everything_once(client, monkeypatch):
    monkeypatch.setattr("app.services.inbox_service.PAGE_SIZE", 3)
    seen, cursor = [], None
    while True:
        d = client.get("/api/inbox/conversations", params={"cursor": cursor} if cursor else {}).json()
        seen += [i["id"] for i in d["items"]]
        cursor = d["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 8


def test_messages_and_source_card(client, db):
    d = client.get(f"/api/inbox/conversations/{conv_id(db, 'Գոհար Ա.')}/messages").json()
    assert [m["type"] for m in d["messages"]] == ["buttons", "postback", "buttons", "text"]
    assert d["conversation"]["source"]["comment_text"] == "գայդ"
    assert d["conversation"]["source"]["trigger_type"] == "comment"
    assert client.get("/api/inbox/conversations/99999/messages").status_code == 404


def test_send_within_window(client, db):
    cid = conv_id(db, "Tour Armenia")
    r = client.post(f"/api/inbox/conversations/{cid}/messages", json={"text": "  Բարև  "})
    assert r.status_code == 201 and r.json()["body"] == "Բարև" and r.json()["sender"] == "user"
    assert client.post(f"/api/inbox/conversations/{cid}/messages", json={"text": "   "}).status_code == 422


def test_send_after_window_is_blocked(client, db):
    cid = conv_id(db, "Tour Armenia")
    db.get(Conversation, cid).window_expires_at = now() - timedelta(minutes=1)
    db.commit()
    before = len(db.scalars(select(Message).where(Message.conversation_id == cid)).all())
    r = client.post(f"/api/inbox/conversations/{cid}/messages", json={"text": "Բարև"})
    assert r.status_code == 409 and r.json()["code"] == "window_closed"
    assert len(db.scalars(select(Message).where(Message.conversation_id == cid)).all()) == before


def test_patch_read_and_summary(client, db):
    cid = conv_id(db, "City Mall")
    d = client.patch(f"/api/inbox/conversations/{cid}", json={"bot_paused": False, "category": "feedback"}).json()
    assert d["bot_paused"] is False and d["category"] == "feedback"
    assert client.patch(f"/api/inbox/conversations/{cid}", json={"category": "spam"}).status_code == 422
    unread = client.get("/api/inbox/summary").json()["unread"]
    assert client.post(f"/api/inbox/conversations/{cid}/read").status_code == 204
    assert client.get("/api/inbox/summary").json()["unread"] == unread - 1


def test_deal_is_created_once(client, db):
    cid = conv_id(db, "Sona Travel")
    first = client.post(f"/api/inbox/conversations/{cid}/deal").json()
    second = client.post(f"/api/inbox/conversations/{cid}/deal").json()
    assert first["created"] and not second["created"] and first["id"] == second["id"]
    assert db.get(Deal, first["id"]).stage == "negotiation"


def test_suggestions_and_page(client, db, monkeypatch):
    url = f"/api/inbox/conversations/{conv_id(db, 'City Mall')}/ai-suggestions"
    assert client.get(url).json()["items"] == []  # AI is «Շուտով» by default
    monkeypatch.setattr(settings, "ai_features", True)
    assert len(client.get(url).json()["items"]) == 3
    assert client.get("/inbox").status_code == 200
