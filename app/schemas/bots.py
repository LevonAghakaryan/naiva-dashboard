"""«Բոտեր» API shapes + the bot_rules.config schema (creatorly-namakner-boter.md §6.6)."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

TriggerType = Literal["comment", "story_reply", "dm_keyword"]
MediaMode = Literal["specific", "any", "next"]
RuleStatus = Literal["draft", "active", "paused"]

# Instagram limits: button template text ≤ 640, button title ≤ 20
Text640 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=640)]
Button = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Url = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Keyword = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]

DEFAULT_VARIANTS = ["Ուղարկեցի դիրեքթով 📩", "Ստուգիր դիրեքթը 😊", "Գրեցի քեզ դիրեքթում ✨"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CommentReply(_Strict):
    enabled: bool = True
    variants: Annotated[list[Short], Field(max_length=5)] = Field(default_factory=lambda: list(DEFAULT_VARIANTS))


class OpeningDm(_Strict):
    enabled: bool = True
    text: Text640 = "Բարև 😊 Սեղմիր կոճակը, և հղումը կուղարկեմ անմիջապես ✨"
    button: Button = "Ստանալ հղումը"


class FollowGate(_Strict):
    enabled: bool = False
    text: Text640 = "Հետևիր էջիս և սեղմիր կոճակը նորից 💛"
    button: Button = "Հետևեցի"


class EmailStep(_Strict):
    enabled: bool = False
    question: Text640 = "Գրիր email-դ, որ ուղարկեմ նաև այնտեղ 📧"
    invalid: Text640 = "Կարծես email-ը սխալ է, փորձիր նորից"


class FinalDm(_Strict):
    text: Text640 = "Ահա խոստացածս 👇"
    url: Url = ""
    button: Button = "Բացել"


class RuleConfig(_Strict):
    comment_reply: CommentReply = Field(default_factory=CommentReply)
    opening_dm: OpeningDm = Field(default_factory=OpeningDm)
    follow_gate: FollowGate = Field(default_factory=FollowGate)
    email: EmailStep = Field(default_factory=EmailStep)
    final_dm: FinalDm = Field(default_factory=FinalDm)


# ---------- requests ----------

class RuleCreate(BaseModel):
    trigger_type: TriggerType
    template: Literal["guide", "price", "story_thanks"] | None = None


class RuleIn(BaseModel):
    """PUT: the whole editable state of an automation."""
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    media_mode: MediaMode | None = None
    media_id: int | None = None
    match_mode: Literal["keywords", "any"] = "keywords"
    keywords: Annotated[list[Keyword], Field(max_length=20)] = []
    config: RuleConfig


# ---------- responses ----------

class MediaOut(BaseModel):
    id: int
    type: str
    thumb: str | None
    caption: str | None
    permalink: str | None
    posted_at: datetime


class MediaPage(BaseModel):
    items: list[MediaOut]
    next_cursor: str | None


class RuleStats(BaseModel):
    triggered: int
    dm_sent: int
    clicks: int
    links: int


class RuleOut(BaseModel):
    id: int
    name: str
    trigger_type: str
    media_mode: MediaMode | None
    media: MediaOut | None
    match_mode: str
    keywords: list[str]
    config: RuleConfig
    status: RuleStatus
    activated_at: datetime | None
    stats: RuleStats
    updated_at: datetime | None


class RuleListItem(BaseModel):
    id: int
    name: str
    trigger_type: str
    status: RuleStatus
    keywords: list[str]
    match_mode: str
    media_type: str | None
    media_thumb: str | None
    dm_sent: int
    clicks: int


class RulesList(BaseModel):
    items: list[RuleListItem]
    ai_enabled: bool
    ai_available: bool


class ActivateOut(BaseModel):
    rule: RuleOut
    warnings: list[str]


class MetaOut(BaseModel):
    plan: str
    is_pro: bool
    username: str
    avatar_url: str | None
    ai_available: bool  # false → AI parts are shown as «Շուտով» (not available yet)


class StatsOut(BaseModel):
    range: Literal["today", "7d"]
    triggered: int
    dm_sent: int
    clicks: int
    links: int
    ai_replies: int
    active_rules: int


# ---------- AI replies ----------

class FaqItem(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
    a: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class AiSettingsIO(BaseModel):
    enabled: bool = False
    about: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    prices: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    faq: Annotated[list[FaqItem], Field(max_length=30)] = []
    tone: Literal["du", "duq"] = "du"
    emojis: bool = True
    handoff: list[Literal["collab", "complaint", "unsure"]] = ["collab", "complaint", "unsure"]
    language_mode: Literal["auto", "hy"] = "auto"


class AiTestIn(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class AiTestOut(BaseModel):
    answer: str | None
    handoff: bool
    note: str
