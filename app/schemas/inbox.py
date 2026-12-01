"""«Նամակներ» API shapes. Numbers and dates are raw; formatting happens in JS."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

Category = Literal["collab", "question", "feedback", "other"]
Filter = Literal["all", "unread", "collab", "question", "feedback", "automation"]


class RuleRef(BaseModel):
    id: int
    name: str


class ContactOut(BaseModel):
    id: int
    name: str
    username: str | None
    avatar_url: str | None
    followers: int | None
    type: str


class ConversationItem(BaseModel):
    id: int
    contact: ContactOut
    category: Category
    is_important: bool
    bot_paused: bool
    unread_count: int
    last_message_at: datetime | None
    preview: str
    last_sender: str | None  # contact / user / bot / ai
    replied_by: Literal["bot", "ai"] | None  # the last message is an automatic reply
    source_rule: RuleRef | None


class ConversationList(BaseModel):
    items: list[ConversationItem]
    next_cursor: str | None


class SourceCard(BaseModel):
    rule: RuleRef | None
    trigger_type: str | None
    comment_text: str | None
    media_type: str | None
    media_thumb: str | None
    media_permalink: str | None


class MessageOut(BaseModel):
    id: int
    direction: Literal["in", "out"]
    sender: str
    type: str
    body: str | None
    attachment_url: str | None
    payload: dict[str, Any] | None
    rule_id: int | None
    sent_at: datetime


class ConversationDetail(ConversationItem):
    window_expires_at: datetime | None
    status: str
    source: SourceCard | None


class MessagesPage(BaseModel):
    conversation: ConversationDetail
    messages: list[MessageOut]
    next_cursor: str | None  # older messages
    now: datetime  # server time, for the 24h countdown


class SendIn(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ConversationPatch(BaseModel):
    category: Category | None = None
    is_important: bool | None = None
    bot_paused: bool | None = None
    status: Literal["open", "waiting", "closed"] | None = None


class SuggestionsOut(BaseModel):
    items: Annotated[list[str], Field(max_length=3)]


class SummaryOut(BaseModel):
    unread: int
    auto_replies_today: int
    has_conversations: bool


class DealOut(BaseModel):
    id: int
    created: bool
    brand_name: str
