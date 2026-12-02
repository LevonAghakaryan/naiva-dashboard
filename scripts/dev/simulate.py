r"""Local simulator: fake Instagram webhooks for the CURRENT account (the one the dashboard shows),
processed by the real automation engine. Nothing is sent to Instagram (dry run) — what would be sent is
printed, and everything lands in the DB, so it shows up in «Նամակներ» and in the automation stats.

    .venv\Scripts\python.exe scripts\dev\simulate.py flow                 # comment «գայդ» → DM → click → … → link
    .venv\Scripts\python.exe scripts\dev\simulate.py comment "Ուզում եմ գայդ"  [--media IG_MEDIA_ID] [--user sim_anna]
    .venv\Scripts\python.exe scripts\dev\simulate.py click RULE_ID [--step after_open|check_follow] [--not-following]
    .venv\Scripts\python.exe scripts\dev\simulate.py message "Ինչ արժե Reels-ը?" [--user sim_anna]
    .venv\Scripts\python.exe scripts\dev\simulate.py clean                # delete the simulator's contacts (sim_*)
    --account ani.travels (before the command) works on another account instead of the current one.

The comment goes under the post of the first active «comment» automation unless --media is given.
"""
from __future__ import annotations

import argparse
import itertools
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import delete, select  # noqa: E402

from app.integrations.instagram_messenger import DryRunMessenger  # noqa: E402
from app.models import BotRule, BotRun, Contact, Conversation, IgAccount, Message, Post  # noqa: E402
from app.repositories.analytics_repository import AnalyticsRepository  # noqa: E402
from app.repositories.engine_repository import EngineRepository  # noqa: E402
from app.services import webhook_service  # noqa: E402
from core.database import SessionLocal  # noqa: E402

_seq = itertools.count(int(time.time()))


def uid(prefix: str) -> str:
    return f"{prefix}_{next(_seq)}"


def show(m: DryRunMessenger, start_sent: int, start_replies: int) -> None:
    for cid, text in m.replies[start_replies:]:
        print(f"   💬 public reply to comment {cid}: «{text}»")
    for rcpt, msg in m.sent[start_sent:]:
        att = (msg.get("attachment") or {}).get("payload") or {}
        text = att.get("text") or msg.get("text")
        btns = " ".join(f"[{b['title']}{' → ' + b['url'] if b.get('url') else ''}]" for b in att.get("buttons", []))
        print(f"   ✉️  DM to {rcpt}: «{text}» {btns}")
    if len(m.sent) == start_sent and len(m.replies) == start_replies:
        print("   (nothing was sent — no automation matched, a limit applied, or the bot is paused)")


def fire(db, acc, m: DryRunMessenger, body: dict) -> None:
    repo = EngineRepository(db)
    s, r = len(m.sent), len(m.replies)
    webhook_service.store_events(repo, body)
    webhook_service.process_pending(repo, lambda a: m)
    show(m, s, r)


def comment_body(acc, media_id, text, user):
    return {"object": "instagram", "entry": [{"id": acc.ig_user_id, "changes": [{"field": "comments", "value": {
        "from": {"id": user, "username": user}, "comment_id": uid("sim_comment"), "text": text,
        "media": {"id": media_id, "media_product_type": "REELS"}}}]}]}


def click_body(acc, payload, user, title="Ստանալ"):
    return {"object": "instagram", "entry": [{"id": acc.ig_user_id, "messaging": [{
        "sender": {"id": user}, "recipient": {"id": acc.ig_user_id}, "timestamp": int(time.time() * 1000),
        "postback": {"mid": uid("sim_pb"), "title": title, "payload": payload}}]}]}


def message_body(acc, text, user):
    return {"object": "instagram", "entry": [{"id": acc.ig_user_id, "messaging": [{
        "sender": {"id": user}, "recipient": {"id": acc.ig_user_id}, "timestamp": int(time.time() * 1000),
        "message": {"mid": uid("sim_mid"), "text": text}}]}]}


def default_media(db, acc) -> str | None:
    rule = db.scalar(select(BotRule).where(BotRule.ig_account_id == acc.id, BotRule.status == "active",
                                           BotRule.trigger_type == "comment").order_by(BotRule.id))
    if rule and rule.media_id:
        return db.get(Post, rule.media_id).ig_media_id
    return db.scalar(select(Post.ig_media_id).where(Post.ig_account_id == acc.id, Post.type != "story")
                     .order_by(Post.posted_at.desc()))


def main() -> int:
    p = argparse.ArgumentParser(description="Fake Instagram webhooks for the current account (dry run)")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("flow")
    f.add_argument("--text", default="գայդ")
    f.add_argument("--not-following", action="store_true", help="the person doesn't follow yet (follow gate)")
    c = sub.add_parser("comment")
    c.add_argument("text")
    c.add_argument("--media")
    c.add_argument("--user", default="sim_anna")
    k = sub.add_parser("click")
    k.add_argument("rule_id", type=int)
    k.add_argument("--step", default="after_open", choices=["after_open", "check_follow"])
    k.add_argument("--user", default="sim_anna")
    k.add_argument("--not-following", action="store_true")
    m_ = sub.add_parser("message")
    m_.add_argument("text")
    m_.add_argument("--user", default="sim_anna")
    sub.add_parser("clean")
    p.add_argument("--account", help="Instagram username instead of the current account (e.g. ani.travels)")
    a = p.parse_args()

    with SessionLocal() as db:
        acc = (db.scalar(select(IgAccount).where(IgAccount.username == a.account.lstrip("@"))) if a.account
               else AnalyticsRepository(db).get_current_account())
        if acc is None:
            print("Բազայում Instagram հաշիվ չկա։")
            return 1
        print(f"Account: @{acc.username} (dry run — nothing goes to Instagram)\n")
        if a.cmd == "clean":
            contacts = list(db.scalars(select(Contact.id).where(Contact.ig_account_id == acc.id,
                                                                 Contact.ig_scoped_id.like("sim%"))))
            convs = list(db.scalars(select(Conversation.id).where(Conversation.contact_id.in_(contacts))))
            db.execute(delete(Message).where(Message.conversation_id.in_(convs)))
            db.execute(delete(BotRun).where(BotRun.contact_id.in_(contacts)))
            db.execute(delete(Conversation).where(Conversation.id.in_(convs)))
            db.execute(delete(Contact).where(Contact.id.in_(contacts)))
            db.commit()
            print(f"Deleted {len(contacts)} simulator contacts and their conversations.")
            return 0
        following = not getattr(a, "not_following", False)
        m = DryRunMessenger(following=following)
        if a.cmd == "comment":
            media = a.media or default_media(db, acc)
            print(f"→ @{a.user} comments «{a.text}» under {media}")
            fire(db, acc, m, comment_body(acc, media, a.text, a.user))
        elif a.cmd == "click":
            print(f"→ @{a.user} taps the button ({a.step})")
            fire(db, acc, m, click_body(acc, f"rule:{a.rule_id}:step:{a.step}", a.user))
        elif a.cmd == "message":
            print(f"→ @{a.user} writes «{a.text}»")
            fire(db, acc, m, message_body(acc, a.text, a.user))
        else:  # flow
            user = uid("sim_user")
            media = default_media(db, acc)
            print(f"1) @{user} comments «{a.text}» under {media}")
            fire(db, acc, m, comment_body(acc, media, a.text, user))
            payloads = [b["payload"] for _, msg in m.sent for b in
                        ((msg.get("attachment") or {}).get("payload") or {}).get("buttons", []) if b["type"] == "postback"]
            step = 2
            while payloads and step < 8:
                print(f"{step}) @{user} taps the button")
                m.following = True if step > 2 else following
                before = len(m.sent)
                fire(db, acc, m, click_body(acc, payloads[-1], user))
                new = m.sent[before:]
                if new and "attachment" not in new[-1][1]:  # a plain question (email step)
                    step += 1
                    print(f"{step}) @{user} writes an email")
                    fire(db, acc, m, message_body(acc, "anna@mail.am", user))
                payloads = [b["payload"] for _, msg in new for b in
                            ((msg.get("attachment") or {}).get("payload") or {}).get("buttons", []) if b["type"] == "postback"]
                step += 1
            print("\nOpen «Նամակներ» → the conversation of", user)
    return 0


if __name__ == "__main__":
    sys.exit(main())
