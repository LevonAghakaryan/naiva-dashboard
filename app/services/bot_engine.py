"""Automation engine: turns Instagram webhook events into replies (creatorly-namakner-boter.md §8.3–8.5).

  comment  → (public reply) → private reply: opening DM with a postback button, or the final DM
  postback → follow gate (if on) → email question (if on) → final DM with the link
  message  → stored in the inbox; email step / story reply / DM keyword automations; AI later (Phase 6)

Instagram rules kept here: one private reply per comment (7 days); later DMs only within 24 hours of the
person's last message or click; one DM per person per automation per 24 hours; hourly DM limit → queued.
"""
from __future__ import annotations

import logging
import random
import re
from collections.abc import Callable
from datetime import datetime, timedelta

from app.integrations.instagram_graph import InstagramError, media_type, parse_ts
from app.integrations.instagram_messenger import Messenger, button_message, messenger_for, text_message
from app.models import BotRule, BotRun, Contact, Conversation, IgAccount, Message, Post
from app.models.inbox import mid_key
from app.repositories.engine_repository import EngineRepository
from app.schemas.bots import RuleConfig
from app.services.bot_matching import matches
from app.services.media_service import is_real_contact, refresh_profile
from core.config import settings

log = logging.getLogger(__name__)

WINDOW = timedelta(hours=24)
ECHO_WINDOW = timedelta(seconds=15)  # our send ↔ Instagram's echo of it
PRIVATE_REPLY_DAYS = 7
REPEAT_CLICK = timedelta(minutes=10)  # taps on a button right after the link was sent are ignored
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PAYLOAD_RE = re.compile(r"rule:(\d+):step:(after_open|check_follow)")
MODE_RANK = {"specific": 0, "next": 1, "any": 2, None: 3}


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def from_ms(ms) -> datetime:
    try:
        return datetime.fromtimestamp(int(ms) / 1000).replace(microsecond=0)
    except (TypeError, ValueError, OSError):
        return now()


def postback(title: str, payload: str) -> dict:
    return {"type": "postback", "title": title, "payload": payload}


def final_message(cfg: RuleConfig) -> dict:
    f = cfg.final_dm
    if f.url:
        return button_message(f.text, [{"type": "web_url", "url": f.url, "title": f.button or "Բացել"}])
    return text_message(f.text)


class BotEngine:
    def __init__(self, repo: EngineRepository, messenger_factory: Callable[[IgAccount], Messenger] = messenger_for,
                 clock: Callable[[], datetime] = now, rng: random.Random | None = None):
        self.repo = repo
        self.messenger_factory = messenger_factory
        self.clock = clock
        self.rng = rng or random.Random()
        self._messengers: dict[int, Messenger] = {}

    def messenger(self, acc: IgAccount) -> Messenger:
        if acc.id not in self._messengers:
            self._messengers[acc.id] = self.messenger_factory(acc)
        return self._messengers[acc.id]

    # ---------- entry point ----------
    def handle(self, event: dict) -> None:
        acc = self.repo.account_by_ig_id(event.get("account", ""))
        if acc is None:
            log.info("webhook for an unknown account %s — skipped", event.get("account"))
            return
        kind = event.get("kind")
        if kind == "comment":
            self.on_comment(acc, event.get("value") or {})
        elif kind == "message":
            self.on_message(acc, event.get("item") or {})
        elif kind == "postback":
            self.on_postback(acc, event.get("item") or {})

    # ---------- shared helpers ----------
    def _contact(self, acc: IgAccount, igsid: str, username: str | None = None, fetch: bool = False) -> Contact:
        """fetch: ask Instagram for the profile (only shared after the person wrote or tapped a button,
        so not at comment time); retried on every later event until we have a picture."""
        c = self.repo.contact(acc.id, igsid)
        if c is None:
            c = Contact(ig_account_id=acc.id, ig_scoped_id=igsid, username=username, name=username)
            self.repo.add(c)
        elif username and not c.username:
            c.username = username
        if fetch and not c.profile_pic_url and is_real_contact(c):
            refresh_profile(c, self.messenger(acc))
        return c

    def _conversation(self, acc: IgAccount, contact: Contact) -> Conversation:
        conv = self.repo.conversation(acc.id, contact.id)
        if conv is None:
            conv = Conversation(ig_account_id=acc.id, contact_id=contact.id, unread_count=0, status="open")
            self.repo.add(conv)
        return conv

    def _post(self, acc: IgAccount, ig_media_id: str, product_type: str | None) -> Post | None:
        if not ig_media_id:
            return None
        post = self.repo.post_by_media_id(acc.id, ig_media_id)
        if post is not None:
            return post
        info = self.messenger(acc).media(ig_media_id) or {}
        try:
            posted_at = parse_ts(info["timestamp"]) if info.get("timestamp") else self.clock()
        except ValueError:
            posted_at = self.clock()
        kind = media_type(info) if info else ("reels" if product_type == "REELS" else "post")
        post = Post(ig_account_id=acc.id, ig_media_id=ig_media_id, type=kind, caption=info.get("caption"),
                    permalink=info.get("permalink"), thumbnail_url=info.get("thumbnail_url") or info.get("media_url"),
                    posted_at=posted_at)
        self.repo.add(post)
        return post

    def _over_hourly_limit(self, acc: IgAccount) -> bool:
        return self.repo.automated_sent_since(acc.id, self.clock() - timedelta(hours=1)) >= settings.bots_hourly_limit

    def _send(self, acc: IgAccount, rule: BotRule, conv: Conversation, run: BotRun, recipient: dict, msg: dict) -> bool:
        """Send one automated DM and record it. False (run failed) on an API error."""
        try:
            mid = self.messenger(acc).send(recipient, msg)
        except InstagramError as e:
            run.status, run.error = "failed", str(e)[:1000]
            log.warning("automation %s: DM failed: %s", rule.id, e)
            return False
        t = self.clock()
        att = (msg.get("attachment") or {}).get("payload") or {}
        self.repo.add(Message(
            conversation_id=conv.id, ig_message_id=mid_key(mid), direction="out", sender="bot",
            message_type="buttons" if att else "text", body=att.get("text") or msg.get("text"),
            payload={"buttons": att["buttons"]} if att.get("buttons") else None, rule_id=rule.id, sent_at=t))
        conv.last_message_at = t
        rule.stats_dm_sent += 1
        run.status, run.updated_at = "sent", t
        self.repo.commit()  # the DM is out: a retry of this event must not send it again
        return True

    def _finish(self, acc, rule, cfg, run, conv, recipient) -> None:
        if self._send(acc, rule, conv, run, recipient, final_message(cfg)):
            run.step, run.updated_at = "done", self.clock()
            rule.stats_links += 1

    @staticmethod
    def _config(rule: BotRule) -> RuleConfig:
        return RuleConfig.model_validate(rule.config or {})

    # ---------- comments (§8.3) ----------
    def _pick_comment_rule(self, acc: IgAccount, post: Post | None, text: str) -> BotRule | None:
        hits = []
        for r in self.repo.active_rules(acc.id, "comment"):
            if r.media_mode == "specific":
                ok = post is not None and r.media_id == post.id
            elif r.media_mode == "next":
                ok = post is not None and (r.media_id == post.id or (
                    r.media_id is None and r.activated_at is not None and post.posted_at >= r.activated_at))
            else:
                ok = True
            if ok and matches(text, r.match_mode, r.keywords):
                hits.append(r)
        hits.sort(key=lambda r: (MODE_RANK.get(r.media_mode, 3), r.match_mode != "keywords", r.id))
        return hits[0] if hits else None

    def on_comment(self, acc: IgAccount, value: dict) -> None:
        frm = value.get("from") or {}
        igsid = str(frm.get("id") or "")
        comment_id = str(value.get("comment_id") or value.get("id") or "")
        if not igsid or not comment_id:
            return
        if igsid == acc.ig_user_id or (frm.get("username") or "").lower() == acc.username.lower():
            return  # the blogger's own comment (also our public replies)
        text = value.get("text") or ""
        media = value.get("media") or {}
        post = self._post(acc, str(media.get("id") or ""), media.get("media_product_type"))
        rule = self._pick_comment_rule(acc, post, text)
        if rule is None:
            return
        t = self.clock()
        contact = self._contact(acc, igsid, frm.get("username"))
        run = BotRun(rule_id=rule.id, contact_id=contact.id, ig_comment_id=comment_id, step="comment_reply",
                     status="sent", created_at=t, updated_at=t)
        if not self.repo.try_add(run):
            return  # this comment was already processed
        if rule.media_mode == "next" and rule.media_id is None and post is not None:
            rule.media_id = post.id  # bound for good
        rule.stats_triggered += 1
        conv = self._conversation(acc, contact)
        run.conversation_id = conv.id
        if conv.source_rule_id is None:
            conv.source_rule_id, conv.source_comment_text = rule.id, text[:500]
            conv.source_media_id = post.id if post else None
        if conv.bot_paused:
            run.status, run.error = "skipped_limit", "Բոտը կանգնեցված է այս զրույցում"
            return
        cfg = self._config(rule)
        variants = [v for v in cfg.comment_reply.variants if v.strip()]
        if cfg.comment_reply.enabled and variants:
            try:
                self.messenger(acc).reply_comment(comment_id, self.rng.choice(variants))
            except InstagramError as e:
                run.error = f"Քոմենթի պատասխան. {e}"[:1000]
            self.repo.commit()  # the run row now blocks a second reply on retry
        if self.repo.dm_sent_since(rule.id, contact.id, t - WINDOW, exclude_id=run.id):
            run.status, run.error = "skipped_limit", "Վերջին 24 ժամում այս մարդն արդեն ստացել է այս ավտոմատացման DM-ը"
            return
        if self._over_hourly_limit(acc):
            run.status, run.step = "queued", "opening_dm"
            return
        self._private_reply(acc, rule, cfg, run, conv, comment_id)

    def _private_reply(self, acc, rule, cfg, run, conv, comment_id) -> None:
        recipient = {"comment_id": comment_id}
        if cfg.opening_dm.enabled:
            msg = button_message(cfg.opening_dm.text,
                                 [postback(cfg.opening_dm.button or "Ստանալ", f"rule:{rule.id}:step:after_open")])
            if self._send(acc, rule, conv, run, recipient, msg):
                run.step = "opening_dm"
        else:
            self._finish(acc, rule, cfg, run, conv, recipient)

    def resume_queued(self, run: BotRun) -> None:
        """A comment DM held back by the hourly limit."""
        rule = self.repo.db.get(BotRule, run.rule_id)
        conv = self.repo.db.get(Conversation, run.conversation_id) if run.conversation_id else None
        if rule is None or conv is None or not run.ig_comment_id:
            run.status, run.error = "failed", "Տվյալները չեն գտնվել"
            return
        acc = self.repo.db.get(IgAccount, rule.ig_account_id)
        if self.clock() - run.created_at > timedelta(days=PRIVATE_REPLY_DAYS):
            run.status, run.error = "failed", "7 օրն անցել է, Instagram-ը այլևս թույլ չի տալիս պատասխանել"
            return
        if conv.bot_paused or rule.status != "active" or self._over_hourly_limit(acc):
            if conv.bot_paused or rule.status != "active":
                run.status, run.error = "skipped_limit", "Ավտոմատացումը կամ բոտը կանգնեցված է"
            return
        self._private_reply(acc, rule, self._config(rule), run, conv, run.ig_comment_id)

    # ---------- button clicks (§8.4) ----------
    def on_postback(self, acc: IgAccount, item: dict) -> None:
        pb = item.get("postback") or {}
        igsid = str((item.get("sender") or {}).get("id") or "")
        mid = pb.get("mid")
        if not igsid or igsid == acc.ig_user_id or (mid and self.repo.message_exists(mid_key(mid))):
            return
        at = from_ms(item.get("timestamp"))
        contact = self._contact(acc, igsid, fetch=True)
        conv = self._conversation(acc, contact)
        self.repo.add(Message(conversation_id=conv.id, ig_message_id=mid_key(mid), direction="in", sender="contact",
                              message_type="postback", body=pb.get("title"), payload={"payload": pb.get("payload")},
                              sent_at=at))
        conv.last_message_at = at
        conv.window_expires_at = at + WINDOW  # a click opens the 24h window
        m = PAYLOAD_RE.fullmatch(pb.get("payload") or "")
        if not m:
            return
        rule = self.repo.rule(acc.id, int(m.group(1)))
        if rule is None or rule.status != "active" or conv.bot_paused:
            return
        run = self.repo.latest_run(rule.id, contact.id)
        if run is None:
            t = self.clock()
            run = BotRun(rule_id=rule.id, contact_id=contact.id, conversation_id=conv.id, step="opening_dm",
                         status="sent", created_at=t, updated_at=t)
            self.repo.add(run)
        if run.step == "done" and run.updated_at and self.clock() - run.updated_at < REPEAT_CLICK:
            return  # several taps in a row: the link was just sent
        if m.group(2) == "after_open":
            rule.stats_clicks += 1
        self._after_click(acc, rule, self._config(rule), run, conv, contact)

    def _after_click(self, acc, rule, cfg: RuleConfig, run, conv, contact: Contact) -> None:
        recipient = {"id": contact.ig_scoped_id}
        if cfg.follow_gate.enabled:
            profile = self.messenger(acc).profile(contact.ig_scoped_id)
            follows = (profile or {}).get("is_user_follow_business")
            if follows is False:  # unknown (None) does not block the link
                msg = button_message(cfg.follow_gate.text,
                                     [postback(cfg.follow_gate.button or "Հետևեցի", f"rule:{rule.id}:step:check_follow")])
                if self._send(acc, rule, conv, run, recipient, msg):
                    run.step = "follow_gate"
                return
        if cfg.email.enabled and not contact.email:
            if self._send(acc, rule, conv, run, recipient, text_message(cfg.email.question)):
                run.step = "email"
            return
        self._finish(acc, rule, cfg, run, conv, recipient)

    # ---------- direct messages & story replies (§8.5) ----------
    def on_message(self, acc: IgAccount, item: dict) -> None:
        msg = item.get("message") or {}
        mid = msg.get("mid")
        if not mid or msg.get("is_deleted") or self.repo.message_exists(mid_key(mid)):
            return
        at = from_ms(item.get("timestamp"))
        if msg.get("is_echo"):  # sent by the account itself (Instagram app); ours are already stored
            igsid = str((item.get("recipient") or {}).get("id") or "")
            if not igsid:
                return
            conv = self._conversation(acc, self._contact(acc, igsid))
            if self._is_echo_of_ours(conv, msg, at):
                return
            self.repo.add(Message(conversation_id=conv.id, ig_message_id=mid_key(mid), direction="out", sender="user",
                                  message_type="text", body=msg.get("text"), sent_at=at))
            conv.last_message_at = at
            return
        igsid = str((item.get("sender") or {}).get("id") or "")
        if not igsid or igsid == acc.ig_user_id:
            return
        contact = self._contact(acc, igsid, fetch=True)
        conv = self._conversation(acc, contact)
        story = (msg.get("reply_to") or {}).get("story")
        atts = msg.get("attachments") or []
        first = atts[0] if atts else {}
        mtype = "story_reply" if story else ("image" if first.get("type") == "image" else "file" if atts else "text")
        payload = {"story": story} if story else ({"attachments": atts} if atts else None)
        self.repo.add(Message(conversation_id=conv.id, ig_message_id=mid_key(mid), direction="in", sender="contact",
                              message_type=mtype, body=msg.get("text"), payload=payload,
                              attachment_url=(first.get("payload") or {}).get("url"), sent_at=at))
        conv.unread_count += 1
        conv.status = "open"
        conv.last_message_at = at
        conv.window_expires_at = at + WINDOW
        if conv.bot_paused:
            return
        text = msg.get("text") or ""
        waiting = self.repo.waiting_email_run(contact.id, self.clock() - WINDOW)
        if waiting is not None:
            self._email_answer(acc, waiting, contact, conv, text)
            return
        rule = self._pick_dm_rule(acc, text, story)
        if rule is not None:
            self._start_dm_rule(acc, rule, contact, conv)
        # else: AI reply (Phase 6)

    def _is_echo_of_ours(self, conv: Conversation, msg: dict, at: datetime) -> bool:
        """Instagram echoes every message the account sends, ours too, with a different mid than the send API
        returned. An echo matching something we stored a few seconds around it is that message, not a new one:
        the same text, or — for a template / attachment echo without text — any non-text message we sent."""
        ours = self.repo.outgoing_between(conv.id, at - ECHO_WINDOW, at + ECHO_WINDOW)
        text = (msg.get("text") or "").strip()
        if text:
            return any((m.body or "").strip() == text for m in ours)
        return any(m.message_type != "text" for m in ours)

    def _pick_dm_rule(self, acc: IgAccount, text: str, story: dict | None) -> BotRule | None:
        if story:
            story_post = self.repo.post_by_media_id(acc.id, str(story.get("id") or ""))
            hits = [r for r in self.repo.active_rules(acc.id, "story_reply")
                    if (r.media_mode != "specific" or (story_post is not None and r.media_id == story_post.id))
                    and matches(text, r.match_mode, r.keywords)]
            hits.sort(key=lambda r: (MODE_RANK.get(r.media_mode, 3), r.match_mode != "keywords", r.id))
        else:
            hits = [r for r in self.repo.active_rules(acc.id, "dm_keyword") if matches(text, r.match_mode, r.keywords)]
            hits.sort(key=lambda r: (r.match_mode != "keywords", r.id))
        return hits[0] if hits else None

    def _start_dm_rule(self, acc, rule: BotRule, contact: Contact, conv: Conversation) -> None:
        t = self.clock()
        run = BotRun(rule_id=rule.id, contact_id=contact.id, conversation_id=conv.id, step="opening_dm",
                     status="sent", created_at=t, updated_at=t)
        self.repo.add(run)
        rule.stats_triggered += 1
        if self.repo.dm_sent_since(rule.id, contact.id, t - WINDOW, exclude_id=run.id):
            run.status, run.error = "skipped_limit", "Վերջին 24 ժամում այս մարդն արդեն ստացել է այս ավտոմատացման DM-ը"
            return
        if self._over_hourly_limit(acc):
            run.status, run.error = "skipped_limit", "Ժամային սահմանը լրացել է"
            return
        cfg = self._config(rule)
        recipient = {"id": contact.ig_scoped_id}
        o = cfg.opening_dm
        if not o.enabled:
            return self._finish(acc, rule, cfg, run, conv, recipient)
        if o.button:  # wait for the click
            msg = button_message(o.text, [postback(o.button, f"rule:{rule.id}:step:after_open")])
            if self._send(acc, rule, conv, run, recipient, msg):
                run.step = "opening_dm"
            return
        # DM trigger without a button: the window is already open — opening text, then the rest
        if self._send(acc, rule, conv, run, recipient, text_message(o.text)):
            self._after_click(acc, rule, cfg, run, conv, contact)

    def _email_answer(self, acc, run: BotRun, contact: Contact, conv: Conversation, text: str) -> None:
        rule = self.repo.db.get(BotRule, run.rule_id)
        if rule is None or rule.status != "active":
            run.step = "done"
            return
        cfg = self._config(rule)
        recipient = {"id": contact.ig_scoped_id}
        m = EMAIL_RE.search(text)
        if m:
            contact.email = m.group(0)[:255]
            self._finish(acc, rule, cfg, run, conv, recipient)
        else:
            self._send(acc, rule, conv, run, recipient, text_message(cfg.email.invalid))
            run.step = "email"
