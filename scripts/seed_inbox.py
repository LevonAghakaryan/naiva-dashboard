"""Demo inbox + automations for the demo account (creatorly-namakner-boter.md §10, Phase 1). Used by scripts/seed.py.

8 conversations (collab / question / feedback; one started by an automation with a button and a click,
one with a file), 3 automations (active / paused / draft), AI settings.
Times are relative to "now", so the 24-hour window counters look alive on any day.

Only this part:  .venv\\Scripts\\python.exe scripts\\seed.py --inbox
For another (real) account:  scripts\\seed.py --inbox --account piano_nicecover
  (only the demo contacts/automations of that account are replaced; its own data stays)
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import AiSettings, BotRule, BotRun, Contact, Conversation, IgAccount, Message, Post

GUIDE_RULE = "Գայդ Դիլիջան"


def has_inbox(db: Session, acc_id: int) -> bool:
    return bool(db.scalar(select(func.count(Conversation.id)).where(Conversation.ig_account_id == acc_id)))


DEMO_CONTACT = "demo_c_"
DEMO_RULES = (GUIDE_RULE, "Գնի հարց", "Ավտոմատացում #3")


def delete_inbox(db: Session, acc_id: int, demo_only: bool = False) -> None:
    """All inbox data of the account; with demo_only — only what seed_inbox() created
    (demo contacts, the 3 demo automations), so a real account's own data stays."""
    contacts = select(Contact.id).where(Contact.ig_account_id == acc_id)
    rules = select(BotRule.id).where(BotRule.ig_account_id == acc_id)
    if demo_only:
        contacts = contacts.where(Contact.ig_scoped_id.like(DEMO_CONTACT + "%"))
        rules = rules.where(BotRule.name.in_(DEMO_RULES))
    # MySQL can't delete from a table that its own subquery reads → plain id lists
    contacts = list(db.scalars(contacts))
    rules = list(db.scalars(rules))
    conv_ids = list(db.scalars(select(Conversation.id).where(Conversation.contact_id.in_(contacts))))
    db.execute(delete(Message).where(Message.conversation_id.in_(conv_ids)))
    db.execute(delete(BotRun).where(BotRun.rule_id.in_(rules)))
    db.execute(delete(BotRun).where(BotRun.contact_id.in_(contacts)))
    db.execute(delete(Conversation).where(Conversation.id.in_(conv_ids)))
    db.execute(delete(Contact).where(Contact.id.in_(contacts)))
    db.execute(delete(BotRule).where(BotRule.id.in_(rules)))
    if not demo_only:
        db.execute(delete(AiSettings).where(AiSettings.ig_account_id == acc_id))
    db.flush()


def _config(opening: str, button: str, final: str, url: str, final_button: str = "Բացել",
            comment_reply: bool = True, follow: bool = False, email: bool = False) -> dict:
    return {
        "comment_reply": {"enabled": comment_reply,
                          "variants": ["Ուղարկեցի դիրեքթով 📩", "Ստուգիր դիրեքթը 😊", "Գրեցի քեզ դիրեքթում ✨"]},
        "opening_dm": {"enabled": True, "text": opening, "button": button},
        "follow_gate": {"enabled": follow, "text": "Հետևիր էջիս և սեղմիր կոճակը նորից 💛", "button": "Հետևեցի"},
        "email": {"enabled": email, "question": "Գրիր email-դ, որ ուղարկեմ նաև այնտեղ 📧",
                  "invalid": "Կարծես email-ը սխալ է, փորձիր նորից"},
        "final_dm": {"text": final, "url": url, "button": final_button},
    }


def seed_rules(db: Session, acc: IgAccount, now: datetime) -> dict[str, BotRule]:
    reels = db.scalars(select(Post).where(Post.ig_account_id == acc.id, Post.type == "reels")
                       .order_by(Post.posted_at.desc()).limit(2)).all()
    guide = BotRule(
        ig_account_id=acc.id, name=GUIDE_RULE, trigger_type="comment", media_mode="specific",
        media_id=reels[0].id if reels else None, match_mode="keywords", keywords=["գայդ", "guide", "гайд"],
        config=_config("Բարև 😊 Սեղմիր կոճակը, և Դիլիջանի գայդը կուղարկեմ անմիջապես ✨", "Ստանալ գայդը",
                       "Ահա խոստացածս 👇 Հաճելի ճամփորդություն 🌲", "https://ani.travels/dilijan-guide",
                       "Բացել գայդը"),
        status="active", is_active=True, activated_at=now - timedelta(days=9),
        stats_triggered=320, stats_dm_sent=301, stats_clicks=114, stats_links=109,
    )
    price = BotRule(
        ig_account_id=acc.id, name="Գնի հարց", trigger_type="dm_keyword", match_mode="keywords",
        keywords=["գին", "արժե", "price", "цена"],
        config=_config("Բարև 😊 Գովազդի գներն ու փաթեթները՝ media kit-ում։", "Ստանալ media kit-ը",
                       "Ահա media kit-ը 👇", "https://ani.travels/media-kit", comment_reply=False),
        status="paused", is_active=False, activated_at=now - timedelta(days=30),
        stats_triggered=124, stats_dm_sent=124, stats_clicks=47, stats_links=45,
    )
    story = BotRule(
        ig_account_id=acc.id, name="Ավտոմատացում #3", trigger_type="story_reply", media_mode="any",
        match_mode="any", keywords=[],
        config=_config("Շնորհակալ եմ պատասխանի համար 💛", "Ստանալ հղումը", "Ահա հղումը 👇", "",
                       comment_reply=False),
        status="draft", is_active=False,
    )
    db.add_all([guide, price, story])
    db.flush()
    return {"guide": guide, "price": price, "story": story}


# (name, username, followers, type, category, important, bot_paused, unread, messages)
# message: (minutes ago, sender, type, body, extra payload)
CONVERSATIONS = [
    ("City Mall", "citymall.am", 120_000, "brand", "collab", True, True, 2, [
        (33, "contact", "text", "Բարև Անի, մենք City Mall-ից ենք 👋", None),
        (33, "contact", "text", "Կցանկանայինք համագործակցել ձմեռային արշավի համար։", None),
        (30, "bot", "text", "Բարև Ձեզ։ Շնորհակալություն, ուրախ կլինեմ քննարկել։ Կցում եմ իմ media kit-ը։", None),
        (30, "bot", "file", None, {"name": "media-kit-ani-2026.pdf", "size": 2_516_582, "mime": "application/pdf"}),
        (2, "contact", "text", "Նախատեսում ենք 2 Reels և 3 stories դեկտեմբերին։ Ինչպիսի՞ն են Ձեր պայմանները։", None),
    ]),
    ("Tour Armenia", "tourarmenia", 58_400, "brand", "collab", False, False, 1, [
        (180, "user", "text", "Բարև, ուրախ կլինեմ համագործակցել 😊", None),
        (36, "contact", "text", "Կարո՞ղ ենք վաղը զանգահարել տուրերի մասին խոսելու։", None),
    ]),
    ("Մարիամ Ս.", "mariam.s", 1_240, "person", "question", False, False, 0, [
        (16, "contact", "text", "Բարև, ի՞նչ տեխնիկայով ես նկարում 😍", None),
        (15, "ai", "text", "Sony A7 IV և DJI Mini 4 Pro դրոն 🙂 Ամբողջ ցուցակը՝ բիոյի հղումում։", None),
    ]),
    ("Sona Travel", "sonatravel", 22_100, "brand", "collab", False, False, 1, [
        (135, "contact", "text", "Բարև Անի, կարո՞ղ ենք համատեղ Reels անել Ջերմուկում։", None),
    ]),
    ("Արամ Կ.", "aram.k", 860, "person", "question", False, False, 0, [
        (115, "contact", "text", "Որտե՞ղ է վերջին վիդեոյի սրճարանը ☕", None),
        (114, "bot", "text", "Կասկադի մոտ է։ Հասցեն և քարտեզը՝ բիոյում 📍", None),
    ]),
    ("Լուսինե Մ.", "lusine.m", 3_450, "person", "feedback", False, False, 1, [
        (190, "contact", "text", "Պատասխանեց story-ին՝ Շատ գեղեցիկ էր Դիլիջանը 😍", None),
    ]),
    ("Café Central", "cafecentral.am", 15_900, "brand", "collab", False, False, 0, [
        (330, "contact", "text", "Բարև։ Stories-ի գինը սկսվում է ֏60,000-ից՞", None),
        (329, "bot", "buttons", "Բարև 😊 Գովազդի գներն ու փաթեթները՝ media kit-ում։",
         {"buttons": [{"type": "postback", "title": "Ստանալ media kit-ը"}]}),
    ]),
]

# Started by the comment automation: comment → opening DM with a button → click → final DM with a link
GUIDE_CONV = ("Գոհար Ա.", "gohar.a", 640, [
    (55, "bot", "buttons", "Բարև 😊 Սեղմիր կոճակը, և Դիլիջանի գայդը կուղարկեմ անմիջապես ✨",
     {"buttons": [{"type": "postback", "title": "Ստանալ գայդը"}]}),
    (52, "contact", "postback", "Ստանալ գայդը", {"payload": "rule:{rule}:step:after_open"}),
    (52, "bot", "buttons", "Ահա խոստացածս 👇 Հաճելի ճամփորդություն 🌲",
     {"buttons": [{"type": "web_url", "title": "Բացել գայդը", "url": "https://ani.travels/dilijan-guide"}]}),
    (40, "contact", "text", "Շնորհակալություն 💛", None),
])


def _add_messages(db: Session, conv: Conversation, msgs, now: datetime, rule_id: int | None = None) -> None:
    last_in = None
    for minutes, sender, mtype, body, payload in msgs:
        at = now - timedelta(minutes=minutes)
        if payload and "payload" in payload:
            payload = {"payload": payload["payload"].format(rule=rule_id)}
        db.add(Message(
            conversation_id=conv.id, direction="in" if sender == "contact" else "out", sender=sender,
            message_type=mtype, body=body, payload=payload, sent_at=at,
            rule_id=rule_id if sender == "bot" else None,
        ))
        if sender == "contact":
            last_in = at
        conv.last_message_at = at
    conv.window_expires_at = last_in + timedelta(hours=24) if last_in else None


def seed_inbox(db: Session, acc: IgAccount, now: datetime | None = None) -> int:
    now = (now or datetime.now()).replace(microsecond=0)
    rules = seed_rules(db, acc, now)

    for n, (name, username, followers, ctype, category, important, paused, unread, msgs) in enumerate(CONVERSATIONS, 1):
        contact = Contact(ig_account_id=acc.id, ig_scoped_id=f"demo_c_{n}", username=username, name=name,
                          followers_count=followers, type=ctype)
        db.add(contact)
        db.flush()
        conv = Conversation(ig_account_id=acc.id, contact_id=contact.id, category=category, is_important=important,
                            bot_paused=paused, unread_count=unread, status="open")
        db.add(conv)
        db.flush()
        _add_messages(db, conv, msgs, now, rule_id=rules["price"].id if name == "Café Central" else None)

    name, username, followers, msgs = GUIDE_CONV
    guide = rules["guide"]
    contact = Contact(ig_account_id=acc.id, ig_scoped_id="demo_c_guide", username=username, name=name,
                      followers_count=followers, email=None)
    db.add(contact)
    db.flush()
    conv = Conversation(ig_account_id=acc.id, contact_id=contact.id, category="question", unread_count=1,
                        source_rule_id=guide.id, source_media_id=guide.media_id, source_comment_text="գայդ")
    db.add(conv)
    db.flush()
    _add_messages(db, conv, msgs, now, rule_id=guide.id)
    db.add(BotRun(rule_id=guide.id, conversation_id=conv.id, contact_id=contact.id, ig_comment_id="demo_comment_1",
                  step="done", status="sent", created_at=now - timedelta(minutes=55)))

    if db.scalar(select(AiSettings).where(AiSettings.ig_account_id == acc.id)) is not None:
        db.flush()
        return len(CONVERSATIONS) + 1  # keep the account's own AI settings
    db.add(AiSettings(
        ig_account_id=acc.id, enabled=True,
        about="Անի Հակոբյան, ճամփորդական բլոգեր։ Նկարում եմ Հայաստանի բնությունն ու քաղաքները, պատրաստում եմ գայդեր։",
        prices="Reels՝ ֏150,000-ից, 3 stories՝ ֏90,000, փաթեթ (Reels + 3 stories)՝ ֏220,000։",
        faq=[{"q": "Ինչով ես նկարում", "a": "Sony A7 IV և DJI Mini 4 Pro"},
             {"q": "Որտեղ գտնել գայդը", "a": "Բիոյի հղումում"}],
        tone="du", emojis=True, handoff=["collab", "complaint", "unsure"], language_mode="auto",
    ))
    db.flush()
    return len(CONVERSATIONS) + 1
