"""Webhooks + automation engine end to end, Meta API replaced by DryRunMessenger, in-memory SQLite.

comment → public reply + private reply (button) → click → follow gate → click → email → final link."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.integrations.instagram_graph import InstagramError
from app.integrations.instagram_messenger import DryRunMessenger
from app.main import app
from app.models import BotRule, BotRun, Contact, Conversation, Message, Post, WebhookEvent
from app.repositories.engine_repository import EngineRepository
from app.repositories.inbox_repository import InboxRepository
from app.routers import webhooks_api
from app.services import webhook_service
from app.services.inbox_service import InboxSendFailed, InboxService
from core.config import settings
from scripts.seed import seed

SECRET = "APP-SECRET-xyz"  # conftest sets META_APP_SECRET to this
ACC = "demo_ani_travels"


@pytest.fixture
def env(db, monkeypatch):
    acc = seed(db, date.today())
    db.commit()
    monkeypatch.setattr(settings, "meta_webhook_verify_token", "verify-me")
    monkeypatch.setattr(settings, "bots_hourly_limit", 200)
    monkeypatch.setattr(webhooks_api, "SessionLocal", sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    guide = db.scalar(select(BotRule).where(BotRule.status == "active"))
    m = DryRunMessenger(following=True)
    return type("Env", (), {"db": db, "acc": acc, "guide": guide, "m": m, "repo": EngineRepository(db),
                            "client": TestClient(app)})


def sign(raw: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def post(env, body: dict):
    raw = json.dumps(body).encode()
    return env.client.post("/webhooks/instagram", content=raw, headers={"X-Hub-Signature-256": sign(raw)})


def run_worker(env):
    return webhook_service.process_pending(env.repo, lambda acc: env.m)


def comment(env, cid, text, igsid="u1", media=None):
    media = media or env.db.get(Post, env.guide.media_id).ig_media_id
    return {"object": "instagram", "entry": [{"id": ACC, "time": 1, "changes": [{"field": "comments", "value": {
        "from": {"id": igsid, "username": "anna_s"}, "comment_id": cid, "text": text,
        "media": {"id": media, "media_product_type": "REELS"}}}]}]}


def click(payload, igsid="u1", mid="pb1"):
    return {"object": "instagram", "entry": [{"id": ACC, "time": 1, "messaging": [{
        "sender": {"id": igsid}, "recipient": {"id": ACC}, "timestamp": 1_800_000_000_000,
        "postback": {"mid": mid, "title": "Ստանալ", "payload": payload}}]}]}


def dm(text, igsid="u1", mid="m1", echo=False, **extra):
    msg = {"mid": mid, "text": text, **extra}
    if echo:
        msg["is_echo"] = True
    s, r = (ACC, igsid) if echo else (igsid, ACC)
    return {"object": "instagram", "entry": [{"id": ACC, "time": 1, "messaging": [{
        "sender": {"id": s}, "recipient": {"id": r}, "timestamp": 1_800_000_000_000, "message": msg}]}]}


def set_cfg(env, rule, **steps):
    cfg = dict(rule.config)
    for k, v in steps.items():
        cfg[k] = {**cfg[k], **v}
    rule.config = cfg
    env.db.commit()


# ---------- endpoint ----------

def test_verify_endpoint(env):
    ok = env.client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    bad = env.client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"})
    assert bad.status_code == 403


def test_signature_is_required(env):
    raw = json.dumps(comment(env, "c1", "գայդ")).encode()
    assert env.client.post("/webhooks/instagram", content=raw).status_code == 403
    assert env.client.post("/webhooks/instagram", content=raw, headers={"X-Hub-Signature-256": "sha256=00"}).status_code == 403
    assert webhook_service.signature_ok(raw, sign(raw), SECRET)
    assert not webhook_service.signature_ok(raw + b" ", sign(raw), SECRET)


# ---------- the whole flow ----------

def test_comment_to_link_with_follow_gate_and_email(env):
    set_cfg(env, env.guide, follow_gate={"enabled": True}, email={"enabled": True})
    assert post(env, comment(env, "c1", "Ուղարկի՛ր ԳԱՅԴ, խնդրում եմ")).status_code == 200
    run_worker(env)
    assert len(env.m.replies) == 1 and env.m.replies[0][0] == "c1"
    (rcpt, msg), = env.m.sent
    assert rcpt == {"comment_id": "c1"}
    btn = msg["attachment"]["payload"]["buttons"][0]
    assert btn["type"] == "postback" and btn["payload"] == f"rule:{env.guide.id}:step:after_open"
    conv = env.db.scalar(select(Conversation).join(Contact).where(Contact.ig_scoped_id == "u1"))
    assert conv.source_rule_id == env.guide.id and conv.source_comment_text.startswith("Ուղարկի")

    env.m.following = False  # not a follower yet → follow gate
    post(env, click(btn["payload"], mid="pb1"))
    run_worker(env)
    gate = env.m.sent[-1][1]["attachment"]["payload"]["buttons"][0]
    assert gate["payload"] == f"rule:{env.guide.id}:step:check_follow"
    assert conv.window_expires_at is not None

    env.m.following = True
    post(env, click(gate["payload"], mid="pb2"))
    run_worker(env)
    assert env.m.sent[-1][1] == {"text": "Գրիր email-դ, որ ուղարկեմ նաև այնտեղ 📧"}

    post(env, dm("չգիտեմ", mid="m1"))
    run_worker(env)
    assert env.m.sent[-1][1] == {"text": "Կարծես email-ը սխալ է, փորձիր նորից"}
    post(env, dm("իմ email-ը anna@mail.am է", mid="m2"))
    run_worker(env)
    final = env.m.sent[-1][1]["attachment"]["payload"]["buttons"][0]
    assert final["type"] == "web_url" and final["url"] == "https://ani.travels/dilijan-guide"
    assert env.db.scalar(select(Contact).where(Contact.ig_scoped_id == "u1")).email == "anna@mail.am"
    run = env.db.scalar(select(BotRun).where(BotRun.ig_comment_id == "c1"))
    assert run.step == "done" and run.status == "sent"
    types = [m.message_type for m in env.db.scalars(select(Message).where(Message.conversation_id == conv.id).order_by(Message.id))]
    assert types == ["buttons", "postback", "buttons", "postback", "text", "text", "text", "text", "buttons"]


def test_same_comment_is_processed_once(env):
    post(env, comment(env, "c1", "գայդ"))
    post(env, comment(env, "c1", "գայդ"))  # Meta retries
    run_worker(env)
    assert env.db.query(WebhookEvent).count() == 1
    env.repo.db.add(WebhookEvent(event_key="manual", payload={"kind": "comment", "account": ACC,
                    "value": comment(env, "c1", "գայդ")["entry"][0]["changes"][0]["value"]}, status="pending"))
    env.db.commit()
    run_worker(env)
    assert len(env.m.sent) == 1 and env.db.query(BotRun).filter(BotRun.ig_comment_id == "c1").count() == 1


def test_no_match_own_comment_and_paused_bot(env):
    post(env, comment(env, "c1", "շատ գեղեցիկ է"))  # no keyword
    post(env, comment(env, "c2", "գայդ", igsid=ACC))  # the blogger's own comment
    run_worker(env)
    assert env.m.sent == [] and env.m.replies == []
    post(env, comment(env, "c3", "գայդ", igsid="u2"))
    run_worker(env)
    conv = env.db.scalar(select(Conversation).join(Contact).where(Contact.ig_scoped_id == "u2"))
    conv.bot_paused = True
    env.db.commit()
    post(env, comment(env, "c4", "գայդ", igsid="u2"))
    run_worker(env)
    assert len(env.m.sent) == 1  # only the first one


def test_one_dm_per_person_per_day_but_comment_reply_again(env):
    post(env, comment(env, "c1", "գայդ"))
    post(env, comment(env, "c2", "գայդ նորից"))
    run_worker(env)
    assert len(env.m.replies) == 2 and len(env.m.sent) == 1
    assert env.db.scalar(select(BotRun).where(BotRun.ig_comment_id == "c2")).status == "skipped_limit"


def test_hourly_limit_queues_then_sends(env, monkeypatch):
    monkeypatch.setattr(settings, "bots_hourly_limit", 0)
    post(env, comment(env, "c1", "գայդ"))
    run_worker(env)
    assert env.m.sent == [] and env.db.scalar(select(BotRun).where(BotRun.ig_comment_id == "c1")).status == "queued"
    monkeypatch.setattr(settings, "bots_hourly_limit", 200)
    run_worker(env)
    assert len(env.m.sent) == 1 and env.db.scalar(select(BotRun).where(BotRun.ig_comment_id == "c1")).status == "sent"


def test_next_post_mode_binds_to_first_new_post(env):
    rule = env.guide
    rule.media_mode, rule.media_id = "next", None
    rule.activated_at = datetime.now() - timedelta(minutes=1)
    env.db.commit()
    old = env.db.scalar(select(Post.ig_media_id).where(Post.posted_at < rule.activated_at).order_by(Post.posted_at.desc()))
    post(env, comment(env, "c1", "գայդ", media=old))
    run_worker(env)
    assert env.m.sent == []  # an old post
    post(env, comment(env, "c2", "գայդ", media="brand_new_reel"))  # unknown → fetched/created as new
    run_worker(env)
    assert len(env.m.sent) == 1 and rule.media_id == env.db.scalar(select(Post.id).where(Post.ig_media_id == "brand_new_reel"))


def test_dm_keyword_rule_and_inbox(env):
    price = env.db.scalar(select(BotRule).where(BotRule.trigger_type == "dm_keyword"))
    price.status = "active"
    env.db.commit()
    post(env, dm("Բարև, ինչ արժե Reels-ը?", igsid="u9", mid="m9"))
    run_worker(env)
    (rcpt, msg), = env.m.sent
    assert rcpt == {"id": "u9"} and msg["attachment"]["payload"]["buttons"][0]["title"] == "Ստանալ media kit-ը"
    conv = env.db.scalar(select(Conversation).join(Contact).where(Contact.ig_scoped_id == "u9"))
    assert conv.unread_count == 1 and conv.window_expires_at is not None


def test_echo_is_stored_once(env):
    post(env, dm("գայդ", igsid="u1", mid="m1"))
    run_worker(env)
    post(env, dm("Բարև, ես եմ գրում հեռախոսից", igsid="u1", mid="e1", echo=True))
    post(env, dm("Բարև, ես եմ գրում հեռախոսից", igsid="u1", mid="e1", echo=True))
    run_worker(env)
    out = env.db.scalars(select(Message).where(Message.ig_message_id == "e1")).all()
    assert len(out) == 1 and out[0].sender == "user" and out[0].direction == "out"


def test_echo_of_our_own_send_is_not_a_new_message(env):
    """Instagram echoes the bot's sends with another mid: no duplicate text, no empty «Դու» bubble."""
    import time
    post(env, comment(env, "c1", "գայդ"))  # the automation answers with a button DM
    run_worker(env)
    conv = env.db.scalar(select(Conversation).join(Contact).where(Contact.ig_scoped_id == "u1"))
    ours = env.db.scalars(select(Message).where(Message.conversation_id == conv.id, Message.sender == "bot")).all()
    assert ours
    now_ms = int(time.time() * 1000)

    def echo(mid, **msg):
        return {"object": "instagram", "entry": [{"id": ACC, "time": 1, "messaging": [{
            "sender": {"id": ACC}, "recipient": {"id": "u1"}, "timestamp": now_ms,
            "message": {"mid": mid, "is_echo": True, **msg}}]}]}

    for i, m in enumerate(ours):
        post(env, echo(f"echo{i}", **({"text": m.body} if m.message_type == "text" else
                                      {"attachments": [{"type": "template", "payload": {}}]})))
    post(env, echo("phone1", text="Գրում եմ հեռախոսից"))  # really typed in the Instagram app
    run_worker(env)
    user = env.db.scalars(select(Message).where(Message.conversation_id == conv.id, Message.sender == "user")).all()
    assert [m.body for m in user] == ["Գրում եմ հեռախոսից"]


def test_real_length_message_ids_and_repeated_taps(env):
    long_mid = "aWdfZAG1faXRlbToxOklHTWVzc2FnZAUlEOjE3ODQx" * 4  # Instagram mids are ~170 chars
    post(env, comment(env, "c1", "գայդ"))
    run_worker(env)
    payload = env.m.sent[0][1]["attachment"]["payload"]["buttons"][0]["payload"]
    post(env, click(payload, mid=long_mid + "1"))
    post(env, click(payload, mid=long_mid + "2"))  # tapped twice
    post(env, dm("շնորհակալություն", mid=long_mid + "3"))
    run_worker(env)
    assert env.db.query(WebhookEvent).filter(WebhookEvent.status != "done").count() == 0
    links = [m for _, m in env.m.sent if "web_url" in json.dumps(m)]
    assert len(links) == 1  # the second tap doesn't send the link again
    post(env, dm("շնորհակալություն", mid=long_mid + "3"))  # Meta retry of the same message
    run_worker(env)
    assert env.db.query(Message).filter(Message.body == "շնորհակալություն").count() == 1


def test_failing_event_is_retried_then_failed(env):
    class Boom(DryRunMessenger):  # an unexpected error before anything was sent → retried later
        def reply_comment(self, *a):
            raise RuntimeError("boom")
    post(env, comment(env, "c1", "գայդ"))
    webhook_service.process_pending(env.repo, lambda acc: Boom())
    ev = env.db.scalar(select(WebhookEvent))
    assert ev.status == "pending" and ev.attempts == 1 and ev.next_try_at is not None
    for _ in range(4):
        ev.next_try_at = None
        env.db.commit()
        webhook_service.process_pending(env.repo, lambda acc: Boom())
    assert env.db.scalar(select(WebhookEvent)).status == "failed"


def test_inbox_reply_goes_to_instagram(env):
    post(env, dm("Բարև", igsid="u5", mid="m5"))
    run_worker(env)
    conv = env.db.scalar(select(Conversation).join(Contact).where(Contact.ig_scoped_id == "u5"))
    m = DryRunMessenger()
    out = InboxService(InboxRepository(env.db), env.acc, lambda acc: m).send(conv.id, "Ողջույն")
    assert m.sent == [({"id": "u5"}, {"text": "Ողջույն"})]
    assert env.db.scalar(select(Message).where(Message.id == out.id)).ig_message_id.startswith("dry_mid_")

    class Fail(DryRunMessenger):
        def send(self, *a):
            raise InstagramError("Instagram API-ի սխալ (test)")
    with pytest.raises(InboxSendFailed):
        InboxService(InboxRepository(env.db), env.acc, lambda acc: Fail()).send(conv.id, "Ողջույն")
