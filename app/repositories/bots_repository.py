"""Automations queries only (no business logic)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models import AiSettings, BotRule, BotRun, Conversation, Message, Post


class BotsRepository:
    def __init__(self, db: Session):
        self.db = db

    # ---------- rules ----------
    def list_rules(self, account_id: int) -> list[BotRule]:
        return list(self.db.scalars(
            select(BotRule).where(BotRule.ig_account_id == account_id, BotRule.trigger_type != "ai_fallback")
            .order_by(BotRule.id.desc())))

    def get_rule(self, account_id: int, rule_id: int) -> BotRule | None:
        return self.db.scalar(select(BotRule).where(BotRule.id == rule_id, BotRule.ig_account_id == account_id))

    def rule_names(self, account_id: int) -> list[str]:
        return list(self.db.scalars(select(BotRule.name).where(BotRule.ig_account_id == account_id)))

    def active_rules(self, account_id: int, trigger_type: str, exclude_id: int) -> list[BotRule]:
        return list(self.db.scalars(select(BotRule).where(
            BotRule.ig_account_id == account_id, BotRule.status == "active",
            BotRule.trigger_type == trigger_type, BotRule.id != exclude_id)))

    def add(self, obj) -> None:
        self.db.add(obj)
        self.db.flush()

    def delete(self, obj) -> None:
        self.db.delete(obj)
        self.db.flush()

    def commit(self) -> None:
        self.db.commit()

    # ---------- media ----------
    def get_post(self, account_id: int, post_id: int | None) -> Post | None:
        if not post_id:
            return None
        return self.db.scalar(select(Post).where(Post.id == post_id, Post.ig_account_id == account_id))

    def posts_by_id(self, ids: set[int]) -> dict[int, Post]:
        if not ids:
            return {}
        return {p.id: p for p in self.db.scalars(select(Post).where(Post.id.in_(ids)))}

    def media(self, account_id: int, kind: str, since: datetime | None,
              before: tuple[datetime, int] | None, limit: int) -> list[Post]:
        stmt = select(Post).where(Post.ig_account_id == account_id)
        stmt = stmt.where(Post.type == "story") if kind == "stories" else stmt.where(Post.type != "story")
        if since:
            stmt = stmt.where(Post.posted_at >= since)
        if before:
            at, pid = before
            stmt = stmt.where(or_(Post.posted_at < at, and_(Post.posted_at == at, Post.id < pid)))
        return list(self.db.scalars(stmt.order_by(Post.posted_at.desc(), Post.id.desc()).limit(limit)))

    # ---------- stats ----------
    def _account_rule_ids(self, account_id: int):
        return select(BotRule.id).where(BotRule.ig_account_id == account_id)

    def _account_msgs(self, account_id: int, since: datetime):
        return select(func.count(Message.id)).join(Conversation, Conversation.id == Message.conversation_id) \
            .where(Conversation.ig_account_id == account_id, Message.sent_at >= since)

    def runs_since(self, account_id: int, since: datetime, step: str | None = None) -> int:
        stmt = select(func.count(BotRun.id)).where(BotRun.rule_id.in_(self._account_rule_ids(account_id)))
        if step:
            stmt = stmt.where(BotRun.step == step, BotRun.updated_at >= since)
        else:
            stmt = stmt.where(BotRun.created_at >= since)
        return self.db.scalar(stmt) or 0

    def messages_since(self, account_id: int, since: datetime, sender: str, message_type: str | None = None) -> int:
        stmt = self._account_msgs(account_id, since).where(Message.sender == sender)
        if message_type:
            stmt = stmt.where(Message.message_type == message_type)
        return self.db.scalar(stmt) or 0

    def count_active(self, account_id: int) -> int:
        return self.db.scalar(select(func.count(BotRule.id)).where(
            BotRule.ig_account_id == account_id, BotRule.status == "active")) or 0

    # ---------- AI settings ----------
    def ai_settings(self, account_id: int) -> AiSettings | None:
        return self.db.scalar(select(AiSettings).where(AiSettings.ig_account_id == account_id))
