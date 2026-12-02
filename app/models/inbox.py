"""Inbox & automations tables (block 3 of db/schema.sql, v1.4)."""
from __future__ import annotations

import hashlib
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.types import BigIntFK, BigIntPK, UInt
from core.database import Base

if TYPE_CHECKING:
    from app.models.analytics import Post

CATEGORIES = ("collab", "question", "feedback", "other")
CONV_STATUSES = ("open", "waiting", "closed")
SENDERS = ("contact", "user", "bot", "ai")
MESSAGE_TYPES = ("text", "buttons", "postback", "file", "image", "story_reply", "comment_ref")
TRIGGER_TYPES = ("comment", "story_reply", "dm_keyword", "ai_fallback")
MEDIA_MODES = ("specific", "any", "next")
MATCH_MODES = ("keywords", "any")
RULE_STATUSES = ("draft", "active", "paused")
RUN_STEPS = ("comment_reply", "opening_dm", "follow_gate", "email", "final_dm", "ai_reply", "done")
RUN_STATUSES = ("sent", "queued", "failed", "skipped_window", "skipped_limit")


def mid_key(mid: str | None) -> str | None:
    """Instagram message ids can be ~170 chars; messages.ig_message_id is VARCHAR(128).
    Long ids are stored as a stable hash, so de-duplication still works."""
    if not mid:
        return None
    mid = str(mid)
    return mid if len(mid) <= 128 else "h:" + hashlib.sha256(mid.encode()).hexdigest()


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("ig_account_id", "ig_scoped_id", name="uq_contact"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ig_account_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("ig_accounts.id", ondelete="CASCADE"))
    ig_scoped_id: Mapped[str] = mapped_column(String(64))
    username: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(255))
    profile_pic_url: Mapped[str | None] = mapped_column(Text)
    followers_count: Mapped[int | None] = mapped_column(UInt)
    type: Mapped[str] = mapped_column(Enum("person", "brand", name="contact_type"), default="person", server_default="person")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class BotRule(Base):
    __tablename__ = "bot_rules"
    __table_args__ = (
        Index("idx_rules_lookup", "ig_account_id", "status", "trigger_type"),
        Index("idx_rules_media", "media_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ig_account_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("ig_accounts.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    trigger_type: Mapped[str] = mapped_column(Enum(*TRIGGER_TYPES, name="rule_trigger"))
    media_mode: Mapped[str | None] = mapped_column(Enum(*MEDIA_MODES, name="rule_media_mode"))
    media_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("posts.id", ondelete="SET NULL"))
    match_mode: Mapped[str] = mapped_column(Enum(*MATCH_MODES, name="rule_match_mode"), default="keywords", server_default="keywords")
    keywords: Mapped[list[str] | None] = mapped_column(JSON)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(Enum(*RULE_STATUSES, name="rule_status"), default="draft", server_default="draft")
    activated_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Legacy (v1.3); kept in sync: is_active == (status == 'active')
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, server_default="1")
    stats_triggered: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    stats_dm_sent: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    stats_clicks: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    stats_links: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    media: Mapped[Post | None] = relationship()


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("ig_account_id", "contact_id", name="uq_conv_contact"),
        Index("idx_conv_list", "ig_account_id", "status", "last_message_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ig_account_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("ig_accounts.id", ondelete="CASCADE"))
    contact_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("contacts.id", ondelete="CASCADE"))
    ig_thread_id: Mapped[str | None] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(Enum(*CATEGORIES, name="conv_category"), default="other", server_default="other")
    status: Mapped[str] = mapped_column(Enum(*CONV_STATUSES, name="conv_status"), default="open", server_default="open")
    is_important: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    bot_paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    source_rule_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("bot_rules.id", ondelete="SET NULL"))
    source_media_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("posts.id", ondelete="SET NULL"))
    source_comment_text: Mapped[str | None] = mapped_column(String(500))
    unread_count: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime)
    window_expires_at: Mapped[datetime | None] = mapped_column(DateTime)

    contact: Mapped[Contact] = relationship(lazy="joined")
    source_rule: Mapped[BotRule | None] = relationship()
    source_media: Mapped[Post | None] = relationship()


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("idx_msg_conv", "conversation_id", "sent_at"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("conversations.id", ondelete="CASCADE"))
    ig_message_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    direction: Mapped[str] = mapped_column(Enum("in", "out", name="msg_direction"))
    sender: Mapped[str] = mapped_column(Enum(*SENDERS, name="msg_sender"))
    message_type: Mapped[str] = mapped_column(Enum(*MESSAGE_TYPES, name="msg_type"), default="text", server_default="text")
    body: Mapped[str | None] = mapped_column(Text)
    attachment_url: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    rule_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("bot_rules.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime] = mapped_column(DateTime)


class BotRun(Base):
    __tablename__ = "bot_runs"
    __table_args__ = (
        UniqueConstraint("rule_id", "ig_comment_id", name="uq_runs_comment"),
        Index("idx_runs_contact", "rule_id", "contact_id", "created_at"),
        Index("idx_runs_time", "rule_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("bot_rules.id", ondelete="CASCADE"))
    conversation_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("conversations.id", ondelete="SET NULL"))
    contact_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("contacts.id", ondelete="CASCADE"))
    ig_comment_id: Mapped[str | None] = mapped_column(String(64))
    step: Mapped[str] = mapped_column(Enum(*RUN_STEPS, name="run_step"), default="opening_dm", server_default="opening_dm")
    status: Mapped[str] = mapped_column(Enum(*RUN_STATUSES, name="run_status"))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # set explicitly by the engine (local time); no ORM onupdate, it would overwrite an unchanged value
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AiSettings(Base):
    __tablename__ = "ai_settings"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ig_account_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("ig_accounts.id", ondelete="CASCADE"), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    about: Mapped[str | None] = mapped_column(Text)
    prices: Mapped[str | None] = mapped_column(Text)
    faq: Mapped[list[dict[str, str]] | None] = mapped_column(JSON)
    tone: Mapped[str] = mapped_column(Enum("du", "duq", name="ai_tone"), default="du", server_default="du")
    emojis: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    handoff: Mapped[list[str] | None] = mapped_column(JSON)
    language_mode: Mapped[str] = mapped_column(Enum("auto", "hy", name="ai_language"), default="auto", server_default="auto")
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class WebhookEvent(Base):
    __tablename__ = "webhook_events"
    __table_args__ = (Index("idx_webhook_queue", "status", "next_try_at"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(191), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(Enum("pending", "done", "failed", name="webhook_status"), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    next_try_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime)


class AiUsage(Base):
    __tablename__ = "ai_usage"
    __table_args__ = (Index("idx_ai_usage", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("users.id", ondelete="CASCADE"))
    ig_account_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("ig_accounts.id", ondelete="CASCADE"))
    conversation_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("conversations.id", ondelete="SET NULL"))
    feature: Mapped[str] = mapped_column(Enum(
        "dm_classify", "dm_reply", "dm_suggest", "bot_fallback", "bot_test", "receipt_scan", "assistant", "daily_summary",
        name="ai_feature"))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(UInt, default=0, server_default="0")
    is_batch: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
