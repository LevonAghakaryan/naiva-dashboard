"""Inbox queries only (no business logic)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.models import BotRule, Contact, Conversation, Deal, Message, Post


class InboxRepository:
    def __init__(self, db: Session):
        self.db = db

    # ---------- conversations ----------
    def list_conversations(self, account_id: int, *, filter_: str, q: str | None,
                           before: tuple[datetime, int] | None, limit: int) -> list[Conversation]:
        stmt = select(Conversation).join(Contact, Contact.id == Conversation.contact_id) \
            .where(Conversation.ig_account_id == account_id, Conversation.last_message_at.is_not(None))
        if filter_ == "unread":
            stmt = stmt.where(Conversation.unread_count > 0)
        elif filter_ in ("collab", "question", "feedback"):
            stmt = stmt.where(Conversation.category == filter_)
        elif filter_ == "automation":
            stmt = stmt.where(Conversation.source_rule_id.is_not(None))
        if q:
            like = f"%{q}%"
            body_hit = exists().where(Message.conversation_id == Conversation.id, Message.body.like(like))
            stmt = stmt.where(or_(Contact.name.like(like), Contact.username.like(like), body_hit))
        if before:
            at, cid = before
            stmt = stmt.where(or_(Conversation.last_message_at < at,
                                  and_(Conversation.last_message_at == at, Conversation.id < cid)))
        stmt = stmt.order_by(Conversation.last_message_at.desc(), Conversation.id.desc()).limit(limit)
        return list(self.db.scalars(stmt).unique())

    def get_conversation(self, account_id: int, conv_id: int) -> Conversation | None:
        return self.db.scalar(select(Conversation).where(
            Conversation.id == conv_id, Conversation.ig_account_id == account_id))

    def last_messages(self, conv_ids: list[int]) -> dict[int, Message]:
        """The newest message of each conversation."""
        if not conv_ids:
            return {}
        newest = select(Message.conversation_id, func.max(Message.id).label("mid")) \
            .where(Message.conversation_id.in_(conv_ids)).group_by(Message.conversation_id).subquery()
        rows = self.db.scalars(select(Message).join(newest, Message.id == newest.c.mid))
        return {m.conversation_id: m for m in rows}

    def rules_by_id(self, account_id: int, ids: set[int]) -> dict[int, BotRule]:
        """Only this account's rules, even if a stored id pointed elsewhere."""
        if not ids:
            return {}
        return {r.id: r for r in self.db.scalars(
            select(BotRule).where(BotRule.id.in_(ids), BotRule.ig_account_id == account_id))}

    def get_post(self, account_id: int, post_id: int | None) -> Post | None:
        if not post_id:
            return None
        return self.db.scalar(select(Post).where(Post.id == post_id, Post.ig_account_id == account_id))

    # ---------- messages ----------
    def list_messages(self, conv_id: int, before_id: int | None, limit: int) -> list[Message]:
        stmt = select(Message).where(Message.conversation_id == conv_id)
        if before_id:
            stmt = stmt.where(Message.id < before_id)
        rows = list(self.db.scalars(stmt.order_by(Message.id.desc()).limit(limit)))
        rows.reverse()
        return rows

    def add_message(self, msg: Message) -> Message:
        self.db.add(msg)
        self.db.flush()
        return msg

    # ---------- summary ----------
    def unread_conversations(self, account_id: int) -> int:
        return self.db.scalar(select(func.count(Conversation.id)).where(
            Conversation.ig_account_id == account_id, Conversation.unread_count > 0)) or 0

    def auto_replies_since(self, account_id: int, since: datetime) -> int:
        return self.db.scalar(
            select(func.count(Message.id)).join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.ig_account_id == account_id, Message.sender.in_(("bot", "ai")),
                   Message.sent_at >= since)) or 0

    def has_conversations(self, account_id: int) -> bool:
        return self.db.scalar(select(func.count(Conversation.id)).where(Conversation.ig_account_id == account_id)) > 0

    # ---------- finance ----------
    def find_deal(self, user_id: int, contact_id: int) -> Deal | None:
        return self.db.scalar(select(Deal).where(Deal.user_id == user_id, Deal.contact_id == contact_id)
                              .order_by(Deal.id.desc()).limit(1))

    def add(self, obj) -> None:
        self.db.add(obj)
        self.db.flush()

    def commit(self) -> None:
        self.db.commit()
