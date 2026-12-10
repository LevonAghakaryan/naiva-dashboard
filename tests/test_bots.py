"""«Բոտեր» API + keyword matching, in-memory SQLite on the demo data."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.dependencies import get_db
from app.main import app
from app.models import BotRule, Post, User
from app.services.bot_matching import clean_keywords, contains_keyword, matches
from core.config import settings
from scripts.seed import seed
from tests.conftest import act_as


# ---------- keyword matching (§4.2.2) ----------

@pytest.mark.parametrize("text,kw,ok", [
    ("Գայդ", "գայդ", True),
    ("ուզում եմ ԳԱՅԴԸ", "գայդ", True),           # a word form (article)
    ("արժեքը որքան է", "արժեք", True),
    ("Արժեքներից խոսենք", "արժեք", True),
    ("շատ արժեքավոր փոստ էր", "արժեք", False),   # another word, not a form
    ("ինչ արժե", "արժեք", False),
    ("Какая цена?", "цена", True),
    ("Скажите цену", "цена", True),
    ("Сколько стоят цены", "цена", True),
    ("ценный совет", "цена", False),
    ("what are your prices?", "price", True),
    ("գինը՞", "գին", True),
    ("Բարև, ինչ   արժե Reels-ը?", "ինչ արժե", True),   # a phrase
    ("Ուղարկի՛ր գայդ, խնդրում եմ!!!", "գայդ", True),
    ("Գինը՞", "գինը", True),
    ("գինի", "գին", False),
    ("Хочу ГАЙД!", "гайд", True),
    ("send me the Guide.", "guide", True),
    ("guidebook", "guide", False),
    ("Ինչ  է   գինը   ստորիի", "գինը ստորիի", True),  # multi-word, extra spaces
    ("", "գայդ", False),
])
def test_contains_keyword(text, kw, ok):
    assert contains_keyword(text, kw) is ok


def test_matches_and_clean():
    assert matches("ինչ որ բան", "any", [])
    assert not matches("ինչ որ բան", "keywords", [])
    assert clean_keywords([" Գին ", "գին", "", "Price,", "price"]) == ["Գին", "Price"]


# ---------- API ----------

@pytest.fixture
def client(db):
    seed(db, date.today())
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    act_as(app, db)
    yield TestClient(app)
    app.dependency_overrides.clear()


def set_plan(db, plan):
    for u in db.scalars(select(User)):
        u.plan = plan
    db.commit()


def a_reel(db):
    return db.scalars(select(Post).where(Post.type == "reels").order_by(Post.posted_at.desc())).first().id


def body(rule, **over):
    b = {k: rule[k] for k in ("name", "media_mode", "match_mode", "keywords", "config")}
    b["media_id"] = rule["media"]["id"] if rule["media"] else None
    b.update(over)
    return b


def test_list_and_ai_flag(client):
    d = client.get("/api/bots/rules").json()
    assert [r["status"] for r in d["items"]] == ["draft", "paused", "active"]
    assert d["ai_enabled"] is False  # AI is «Շուտով» (AI_FEATURES off)
    assert [r["status"] for r in client.get("/api/bots/rules", params={"status": "off"}).json()["items"]] == ["draft", "paused"]


@pytest.mark.parametrize("trigger", ["comment", "story_reply", "dm_keyword"])
def test_create_each_trigger_as_draft(client, trigger):
    r = client.post("/api/bots/rules", json={"trigger_type": trigger}).json()
    assert r["status"] == "draft" and r["trigger_type"] == trigger
    assert r["name"].startswith("Ավտոմատացում #")
    assert r["config"]["comment_reply"]["enabled"] is (trigger == "comment")


def test_activation_validation_errors_per_step(client):
    r = client.post("/api/bots/rules", json={"trigger_type": "comment"}).json()
    res = client.post(f"/api/bots/rules/{r['id']}/activate")
    assert res.status_code == 422
    assert set(res.json()["errors"]) == {"media", "keywords"}


def test_activate_after_filling_and_bad_url(client, db):
    r = client.post("/api/bots/rules", json={"trigger_type": "comment"}).json()
    cfg = r["config"]
    cfg["final_dm"]["url"] = "not a url"
    r = client.put(f"/api/bots/rules/{r['id']}", json=body(r, media_id=a_reel(db), keywords=["գայդ", "Գայդ"], config=cfg)).json()
    assert r["keywords"] == ["գայդ"]
    assert client.post(f"/api/bots/rules/{r['id']}/activate").json()["errors"] == {"final_dm": "Հղումը սխալ է (օրինակ՝ https://example.com)"}
    cfg["final_dm"]["url"] = "https://ani.travels/guide"
    client.put(f"/api/bots/rules/{r['id']}", json=body(r, config=cfg))
    out = client.post(f"/api/bots/rules/{r['id']}/activate").json()
    assert out["rule"]["status"] == "active"
    # an active one can't be saved broken
    res = client.put(f"/api/bots/rules/{r['id']}", json=body(out["rule"], keywords=[]))
    assert res.status_code == 422 and "keywords" in res.json()["errors"]


def test_conflict_is_a_warning_not_a_block(client, db):
    guide = next(r for r in db.scalars(select(BotRule)) if r.status == "active")
    r = client.post("/api/bots/rules", json={"trigger_type": "comment"}).json()
    client.put(f"/api/bots/rules/{r['id']}", json=body(r, media_id=guide.media_id, keywords=["ԳԱՅԴ"]))
    out = client.post(f"/api/bots/rules/{r['id']}/activate").json()
    assert out["rule"]["status"] == "active" and len(out["warnings"]) == 1


def test_pro_options_blocked_on_free_plan(client):
    r = client.post("/api/bots/rules", json={"trigger_type": "comment"}).json()
    res = client.put(f"/api/bots/rules/{r['id']}", json=body(r, media_mode="any"))
    assert res.status_code == 403 and res.json()["code"] == "pro_required"
    cfg = r["config"]
    cfg["email"]["enabled"] = True
    assert client.put(f"/api/bots/rules/{r['id']}", json=body(r, config=cfg)).status_code == 403


def test_pro_options_allowed_on_pro(client, db):
    set_plan(db, "pro")
    r = client.post("/api/bots/rules", json={"trigger_type": "comment"}).json()
    cfg = r["config"]
    cfg["email"]["enabled"] = True
    r = client.put(f"/api/bots/rules/{r['id']}", json=body(r, media_mode="any", config=cfg)).json()
    assert r["media_mode"] == "any" and r["config"]["email"]["enabled"] is True


def test_opening_off_turns_off_follow_and_email(client, db):
    set_plan(db, "pro")
    r = client.post("/api/bots/rules", json={"trigger_type": "comment"}).json()
    cfg = r["config"]
    cfg["opening_dm"]["enabled"] = False
    cfg["follow_gate"]["enabled"] = True
    r = client.put(f"/api/bots/rules/{r['id']}", json=body(r, config=cfg)).json()
    assert r["config"]["follow_gate"]["enabled"] is False


def test_config_schema_rejects_unknown_and_long_button(client):
    r = client.post("/api/bots/rules", json={"trigger_type": "dm_keyword"}).json()
    cfg = r["config"]
    cfg["opening_dm"]["button"] = "x" * 21
    assert client.put(f"/api/bots/rules/{r['id']}", json=body(r, config=cfg)).status_code == 422
    cfg["opening_dm"]["button"] = "ok"
    cfg["extra"] = {}
    assert client.put(f"/api/bots/rules/{r['id']}", json=body(r, config=cfg)).status_code == 422


@pytest.mark.parametrize("template,trigger", [("guide", "comment"), ("price", "dm_keyword"), ("story_thanks", "story_reply")])
def test_templates(client, template, trigger):
    r = client.post("/api/bots/rules", json={"trigger_type": trigger, "template": template}).json()
    assert r["trigger_type"] == trigger and r["status"] == "draft" and r["config"]["opening_dm"]["text"]


def test_duplicate_pause_delete(client, db):
    guide = next(r for r in db.scalars(select(BotRule)) if r.status == "active")
    copy = client.post(f"/api/bots/rules/{guide.id}/duplicate").json()
    assert copy["status"] == "draft" and copy["stats"]["dm_sent"] == 0 and copy["name"].endswith("(պատճեն)")
    assert client.post(f"/api/bots/rules/{guide.id}/pause").json()["status"] == "paused"
    assert client.delete(f"/api/bots/rules/{copy['id']}").status_code == 204
    assert client.get(f"/api/bots/rules/{copy['id']}").status_code == 404


def test_media_paging_and_wrong_media(client, db):
    first = client.get("/api/bots/media", params={"limit": 4}).json()
    assert len(first["items"]) == 4 and first["next_cursor"]
    second = client.get("/api/bots/media", params={"limit": 4, "cursor": first["next_cursor"]}).json()
    assert not {i["id"] for i in first["items"]} & {i["id"] for i in second["items"]}
    r = client.post("/api/bots/rules", json={"trigger_type": "story_reply"}).json()
    res = client.put(f"/api/bots/rules/{r['id']}", json=body(r, media_mode="specific", media_id=a_reel(db)))
    assert res.status_code == 422  # a reel is not a story


def test_ai_is_soon_by_default(client):
    assert client.get("/api/bots/meta").json()["ai_available"] is False
    d = client.get("/api/bots/rules").json()
    assert d["ai_available"] is False and d["ai_enabled"] is False  # demo has AI on, but the feature is off
    ai = client.get("/api/bots/ai-settings").json()
    assert client.put("/api/bots/ai-settings", json=ai).status_code == 503
    r = client.post("/api/bots/ai-settings/test", json={"question": "Ինչ արժե"})
    assert r.status_code == 503 and r.json()["code"] == "ai_unavailable"


def test_stats_and_ai_settings(client, monkeypatch):
    monkeypatch.setattr(settings, "ai_features", True)
    s = client.get("/api/bots/stats", params={"range": "7d"}).json()
    assert s["active_rules"] == 1 and s["dm_sent"] >= 1 and s["clicks"] == 1
    ai = client.get("/api/bots/ai-settings").json()
    ai["tone"] = "duq"
    ai["faq"].append({"q": "Որտեղ ես ապրում", "a": "Երևանում"})
    assert client.put("/api/bots/ai-settings", json=ai).json()["tone"] == "duq"
    assert client.post("/api/bots/ai-settings/test", json={"question": "Որտե՞ղ ես ապրում"}).json()["answer"] == "Երևանում"
    assert client.post("/api/bots/ai-settings/test", json={"question": "Ուզում ենք համագործակցել"}).json()["handoff"] is True
