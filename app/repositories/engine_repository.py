"""Queries for the webhook queue and the automation engine (no business logic)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import BotRule, BotRun, Contact, Conversation, IgAccount, Message, Post, WebhookEvent


class EngineRepository:
    def __init__(self, db: Session):
        self.db = db

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()

    def add(self, obj) -> None:
        self.db.add(obj)
        self.db.flush()

    def try_add(self, obj) -> bool:
        """Insert unless a UNIQUE key already has it (duplicate webhook / comment) → False."""
        try:
            with self.db.begin_nested():
                self.db.add(obj)
            return True
        except IntegrityError:
            return False

    # ---------- webhook queue ----------
    def due_events(self, now: datetime, limit: int = 50) -> list[WebhookEvent]:
        return list(self.db.scalars(
            select(WebhookEvent).where(WebhookEvent.status == "pending",
                                       or_(WebhookEvent.next_try_at.is_(None), WebhookEvent.next_try_at <= now))
            .order_by(WebhookEvent.id).limit(limit)))

    # ---------- lookups ----------
    def account_by_ig_id(self, ig_user_id: str) -> IgAccount | None:
        return self.db.scalar(select(IgAccount).where(IgAccount.ig_user_id == str(ig_user_id)))

    def post_by_media_id(self, account_id: int, ig_media_id: str) -> Post | None:
        return self.db.scalar(select(Post).where(Post.ig_account_id == account_id, Post.ig_media_id == str(ig_media_id)))

    def active_rules(self, account_id: int, trigger_type: str) -> list[BotRule]:
        return list(self.db.scalars(select(BotRule).where(
            BotRule.ig_account_id == account_id, BotRule.status == "active", BotRule.trigger_type == trigger_type)
            .order_by(BotRule.id)))

    def rule(self, account_id: int, rule_id: int) -> BotRule | None:
        return self.db.scalar(select(BotRule).where(BotRule.id == rule_id, BotRule.ig_account_id == account_id))

    def contact(self, account_id: int, igsid: str) -> Contact | None:
        return self.db.scalar(select(Contact).where(Contact.ig_account_id == account_id, Contact.ig_scoped_id == str(igsid)))

    def conversation(self, account_id: int, contact_id: int) -> Conversation | None:
        return self.db.scalar(select(Conversation).where(
            Conversation.ig_account_id == account_id, Conversation.contact_id == contact_id))

    def outgoing_between(self, conv_id: int, start: datetime, end: datetime) -> list[Message]:
        """Messages we sent (bot / inbox) in a time window — to recognize Instagram's echo of them."""
        return list(self.db.scalars(select(Message).where(
            Message.conversation_id == conv_id, Message.direction == "out", Message.sent_at.between(start, end))))

    def message_exists(self, ig_message_id: str) -> bool:
        return self.db.scalar(select(Message.id).where(Message.ig_message_id == ig_message_id)) is not None

    # ---------- runs ----------
    def dm_sent_since(self, rule_id: int, contact_id: int, since: datetime, exclude_id: int | None = None) -> bool:
        stmt = select(BotRun.id).where(BotRun.rule_id == rule_id, BotRun.contact_id == contact_id,
                                       BotRun.created_at >= since, BotRun.status == "sent")
        if exclude_id:
            stmt = stmt.where(BotRun.id != exclude_id)
        return self.db.scalar(stmt.limit(1)) is not None

    def latest_run(self, rule_id: int, contact_id: int) -> BotRun | None:
        return self.db.scalar(select(BotRun).where(BotRun.rule_id == rule_id, BotRun.contact_id == contact_id)
                              .order_by(BotRun.id.desc()).limit(1))

    def waiting_email_run(self, contact_id: int, since: datetime) -> BotRun | None:
        return self.db.scalar(select(BotRun).where(BotRun.contact_id == contact_id, BotRun.step == "email",
                                                   BotRun.status == "sent", BotRun.updated_at >= since)
                              .order_by(BotRun.id.desc()).limit(1))

    def queued_runs(self, limit: int = 50) -> list[BotRun]:
        return list(self.db.scalars(select(BotRun).where(BotRun.status == "queued").order_by(BotRun.id).limit(limit)))

    def automated_sent_since(self, account_id: int, since: datetime) -> int:
        return self.db.scalar(
            select(func.count(Message.id)).join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.ig_account_id == account_id, Message.sender.in_(("bot", "ai")),
                   Message.sent_at >= since)) or 0
