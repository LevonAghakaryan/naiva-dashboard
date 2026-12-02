"""«Բոտեր» business logic: automations CRUD, validation before activation (§4.4), PRO plan checks,
templates, stats, AI replies settings (creatorly-namakner-boter.md §4)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from app.models import AiSettings, BotRule, IgAccount, Post
from app.repositories.bots_repository import BotsRepository
from app.schemas.bots import (
    ActivateOut,
    AiSettingsIO,
    AiTestOut,
    MediaOut,
    MediaPage,
    MetaOut,
    RuleConfig,
    RuleIn,
    RuleListItem,
    RuleOut,
    RulesList,
    RuleStats,
    StatsOut,
)
from app.services.media_service import thumb_url
from core.config import settings
from app.services.bot_matching import clean_keywords, contains_keyword, normalize, tokens

PRO_PLANS = ("pro", "business")
MEDIA_PAGE = 12
URL_RE = re.compile(r"^https?://[^\s/$.?#][^\s]*\.[^\s]{2,}$", re.IGNORECASE)


class BotsNotFound(Exception):
    pass


class BotsInvalid(Exception):
    """errors: {step: message} — shown under the matching builder step."""

    def __init__(self, message: str, errors: dict[str, str] | None = None):
        super().__init__(message)
        self.errors = errors or {}


class ProRequired(Exception):
    pass


class AiUnavailable(Exception):
    pass


AI_SOON = "AI պատասխանները ժամանակավորապես հասանելի չեն"


def _require_ai() -> None:
    if not settings.ai_features:
        raise AiUnavailable(AI_SOON)


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _media(p: Post | None) -> MediaOut | None:
    if p is None:
        return None
    return MediaOut(id=p.id, type=p.type, thumb=thumb_url(p), caption=(p.caption or "")[:140] or None,
                    permalink=p.permalink, posted_at=p.posted_at)


# Ready-made drafts (§4.6)
TEMPLATES = {
    "guide": dict(
        name="Քոմենթից՝ գայդ դիրեքթով", trigger_type="comment", media_mode="specific", match_mode="keywords",
        keywords=["գայդ", "guide"],
        config={"opening_dm": {"enabled": True, "text": "Բարև 😊 Սեղմիր կոճակը, և գայդը կուղարկեմ անմիջապես ✨",
                               "button": "Ստանալ գայդը"},
                "final_dm": {"text": "Ահա խոստացածս գայդը 👇", "url": "", "button": "Բացել գայդը"}}),
    "price": dict(
        name="Գնի հարցին պատասխան դիրեքթով", trigger_type="dm_keyword", match_mode="keywords",
        keywords=["գին", "արժե", "price", "цена"],
        config={"comment_reply": {"enabled": False},
                "opening_dm": {"enabled": True, "text": "Բարև 😊 Գներն ու փաթեթները՝ media kit-ում։", "button": ""},
                "final_dm": {"text": "Ահա media kit-ը 👇", "url": "", "button": "Բացել"}}),
    "story_thanks": dict(
        name="Story-ի պատասխանին՝ շնորհակալություն և հղում", trigger_type="story_reply", media_mode="any",
        match_mode="any", keywords=[],
        config={"comment_reply": {"enabled": False},
                "opening_dm": {"enabled": True, "text": "Շնորհակալ եմ պատասխանի համար 💛 Սեղմիր, որ ուղարկեմ հղումը",
                               "button": "Ստանալ հղումը"},
                "final_dm": {"text": "Ահա հղումը 👇", "url": "", "button": "Բացել"}}),
}


def _merge_config(partial: dict) -> RuleConfig:
    base = RuleConfig().model_dump()
    for step, values in partial.items():
        base[step].update(values)
    return RuleConfig.model_validate(base)


class BotsService:
    def __init__(self, repo: BotsRepository, account: IgAccount):
        self.repo = repo
        self.account = account

    # ---------- plan ----------
    @property
    def is_pro(self) -> bool:
        return self.account.user.plan in PRO_PLANS

    def meta(self) -> MetaOut:
        return MetaOut(plan=self.account.user.plan, is_pro=self.is_pro, username=self.account.username,
                       ai_available=settings.ai_features,
                       avatar_url=self.account.profile_pic_url)

    def _check_plan(self, trigger_type: str, media_mode: str | None, cfg: RuleConfig) -> None:
        if self.is_pro:
            return
        if trigger_type == "comment" and media_mode in ("any", "next"):
            raise ProRequired("«Ցանկացած» և «հաջորդ» փոստը հասանելի են Pro փաթեթում")
        if cfg.opening_dm.enabled and (cfg.follow_gate.enabled or cfg.email.enabled):
            raise ProRequired("Հետևելու խնդրանքը և email-ը հասանելի են Pro փաթեթում")

    # ---------- list / one ----------
    def rules(self, status: str | None = None) -> RulesList:
        rows = self.repo.list_rules(self.account.id)
        if status == "active":
            rows = [r for r in rows if r.status == "active"]
        elif status == "off":
            rows = [r for r in rows if r.status != "active"]
        posts = self.repo.posts_by_id({r.media_id for r in rows if r.media_id})
        ai = self.repo.ai_settings(self.account.id)
        return RulesList(ai_enabled=bool(ai and ai.enabled) and settings.ai_features,
                         ai_available=settings.ai_features, items=[
            RuleListItem(id=r.id, name=r.name, trigger_type=r.trigger_type, status=r.status,
                         keywords=r.keywords or [], match_mode=r.match_mode,
                         media_type=posts[r.media_id].type if r.media_id in posts else None,
                         media_thumb=thumb_url(posts.get(r.media_id)),
                         dm_sent=r.stats_dm_sent, clicks=r.stats_clicks) for r in rows])

    def _get(self, rule_id: int) -> BotRule:
        rule = self.repo.get_rule(self.account.id, rule_id)
        if rule is None:
            raise BotsNotFound("Ավտոմատացումը չի գտնվել")
        return rule

    def _out(self, r: BotRule) -> RuleOut:
        return RuleOut(
            id=r.id, name=r.name, trigger_type=r.trigger_type, media_mode=r.media_mode,
            media=_media(self.repo.get_post(self.account.id, r.media_id)), match_mode=r.match_mode,
            keywords=r.keywords or [], config=RuleConfig.model_validate(r.config or {}), status=r.status,
            activated_at=r.activated_at, updated_at=r.updated_at,
            stats=RuleStats(triggered=r.stats_triggered, dm_sent=r.stats_dm_sent, clicks=r.stats_clicks, links=r.stats_links),
        )

    def rule(self, rule_id: int) -> RuleOut:
        return self._out(self._get(rule_id))

    # ---------- create / update ----------
    def _next_name(self) -> str:
        nums = [int(m.group(1)) for n in self.repo.rule_names(self.account.id)
                if (m := re.fullmatch(r"Ավտոմատացում #(\d+)", n))]
        return f"Ավտոմատացում #{max(nums, default=len(self.repo.rule_names(self.account.id))) + 1}"

    def create(self, trigger_type: str, template: str | None = None) -> RuleOut:
        if template:
            t = TEMPLATES[template]
            rule = BotRule(ig_account_id=self.account.id, name=t["name"], trigger_type=t["trigger_type"],
                           media_mode=t.get("media_mode"), match_mode=t["match_mode"], keywords=t["keywords"],
                           config=_merge_config(t["config"]).model_dump())
        else:
            cfg = RuleConfig()
            if trigger_type != "comment":
                cfg.comment_reply.enabled = False
            rule = BotRule(ig_account_id=self.account.id, name=self._next_name(), trigger_type=trigger_type,
                           media_mode="specific" if trigger_type == "comment" else ("any" if trigger_type == "story_reply" else None),
                           match_mode="keywords" if trigger_type != "story_reply" else "any",
                           keywords=[], config=cfg.model_dump())
        rule.status, rule.is_active = "draft", False
        self.repo.add(rule)
        self.repo.commit()
        return self._out(rule)

    def update(self, rule_id: int, data: RuleIn) -> RuleOut:
        rule = self._get(rule_id)
        media_mode, media_id, cfg = self._normalized(rule.trigger_type, data)
        self._check_plan(rule.trigger_type, media_mode, cfg)
        keywords = clean_keywords(data.keywords)
        if rule.status == "active":  # an active automation can't be saved broken
            self._validate(rule.trigger_type, media_mode, media_id, data.match_mode, keywords, cfg)
        if media_mode == "next" and rule.media_mode == "next":
            media_id = rule.media_id  # keep the post it already bound to
        rule.name, rule.media_mode, rule.media_id = data.name, media_mode, media_id
        rule.match_mode, rule.keywords, rule.config = data.match_mode, keywords, cfg.model_dump()
        rule.updated_at = now()
        self.repo.commit()
        return self._out(rule)

    def _normalized(self, trigger_type: str, data: RuleIn) -> tuple[str | None, int | None, RuleConfig]:
        cfg = data.config.model_copy(deep=True)
        if trigger_type != "comment":
            cfg.comment_reply.enabled = False
        if not cfg.opening_dm.enabled:  # follow gate / email need the opening message's 24h window
            cfg.follow_gate.enabled = False
            cfg.email.enabled = False
        if trigger_type == "dm_keyword":
            return None, None, cfg
        mode = data.media_mode or ("specific" if trigger_type == "comment" else "any")
        if trigger_type == "story_reply" and mode == "next":
            mode = "any"
        media_id = data.media_id if mode == "specific" else None
        if media_id is not None:
            post = self.repo.get_post(self.account.id, media_id)
            want_story = trigger_type == "story_reply"
            if post is None or (post.type == "story") != want_story:
                raise BotsInvalid("Ընտրված փոստը չի գտնվել", {"media": "Ընտրիր փոստը նորից"})
        return mode, media_id, cfg

    # ---------- validation (§4.4) ----------
    def _validate(self, trigger_type, media_mode, media_id, match_mode, keywords, cfg: RuleConfig) -> None:
        e: dict[str, str] = {}
        if trigger_type in ("comment", "story_reply") and media_mode == "specific" and not media_id:
            e["media"] = "Ընտրիր փոստը" if trigger_type == "comment" else "Ընտրիր story-ն"
        if match_mode == "keywords" and not keywords:
            e["keywords"] = "Ավելացրու առնվազն մեկ բառ"
        if trigger_type == "comment" and cfg.comment_reply.enabled and not any(v.strip() for v in cfg.comment_reply.variants):
            e["comment_reply"] = "Լրացրու պատասխանի առնվազն մեկ տարբերակ"
        if cfg.opening_dm.enabled:
            if not cfg.opening_dm.text:
                e["opening_dm"] = "Լրացրու բացման նամակի տեքստը"
            elif not cfg.opening_dm.button and trigger_type != "dm_keyword":
                e["opening_dm"] = "Լրացրու կոճակի անունը"
        if cfg.follow_gate.enabled and not (cfg.follow_gate.text and cfg.follow_gate.button):
            e["follow_gate"] = "Լրացրու նամակի տեքստը և կոճակի անունը"
        if cfg.email.enabled and not (cfg.email.question and cfg.email.invalid):
            e["email"] = "Լրացրու հարցը և սխալ email-ի պատասխանը"
        if not cfg.final_dm.text:
            e["final_dm"] = "Լրացրու վերջնական նամակի տեքստը"
        elif cfg.final_dm.url and not URL_RE.match(cfg.final_dm.url):
            e["final_dm"] = "Հղումը սխալ է (օրինակ՝ https://example.com)"
        elif cfg.final_dm.url and not cfg.final_dm.button:
            e["final_dm"] = "Լրացրու հղման կոճակի անունը"
        if e:
            raise BotsInvalid("Լրացրու նշված դաշտերը, հետո միացրու", e)

    def _conflicts(self, rule: BotRule) -> list[str]:
        """Same post (or both «any») + same keyword in another active automation: a warning, not a block."""
        out = []
        mine = {normalize(k) for k in rule.keywords or []}
        for other in self.repo.active_rules(self.account.id, rule.trigger_type, rule.id):
            same_media = rule.trigger_type == "dm_keyword" or (
                other.media_mode == rule.media_mode == "specific" and other.media_id == rule.media_id) or (
                "any" in (other.media_mode, rule.media_mode))
            if not same_media:
                continue
            if rule.match_mode == "any" or other.match_mode == "any":
                common = "ցանկացած բառ"
            else:
                theirs = {normalize(k) for k in other.keywords or []}
                both = sorted(mine & theirs)
                if not both:
                    continue
                common = ", ".join(both)
            out.append(f"«{other.name}» ավտոմատացումը նույնպես աշխատում է այստեղ ({common})։ Կաշխատի ավելի կոնկրետը։")
        return out

    def activate(self, rule_id: int) -> ActivateOut:
        rule = self._get(rule_id)
        cfg = RuleConfig.model_validate(rule.config or {})
        self._check_plan(rule.trigger_type, rule.media_mode, cfg)
        self._validate(rule.trigger_type, rule.media_mode, rule.media_id, rule.match_mode, rule.keywords or [], cfg)
        rule.status, rule.is_active = "active", True
        rule.activated_at = now()
        if rule.media_mode == "next":
            rule.media_id = None  # bound to the first post published from now on (Phase 5)
        self.repo.commit()
        return ActivateOut(rule=self._out(rule), warnings=self._conflicts(rule))

    def pause(self, rule_id: int) -> RuleOut:
        rule = self._get(rule_id)
        if rule.status == "active":
            rule.status, rule.is_active = "paused", False
            self.repo.commit()
        return self._out(rule)

    def duplicate(self, rule_id: int) -> RuleOut:
        src = self._get(rule_id)
        copy = BotRule(ig_account_id=self.account.id, name=f"{src.name} (պատճեն)"[:120], trigger_type=src.trigger_type,
                       media_mode=src.media_mode, media_id=src.media_id, match_mode=src.match_mode,
                       keywords=list(src.keywords or []), config=dict(src.config or {}), status="draft", is_active=False)
        self.repo.add(copy)
        self.repo.commit()
        return self._out(copy)

    def delete(self, rule_id: int) -> None:
        self.repo.delete(self._get(rule_id))
        self.repo.commit()

    # ---------- media picker ----------
    def media(self, kind: str = "posts", cursor: str | None = None, limit: int = MEDIA_PAGE) -> MediaPage:
        before = None
        if cursor:
            try:
                at, pid = cursor.rsplit("_", 1)
                before = (datetime.fromisoformat(at), int(pid))
            except ValueError as e:
                raise BotsInvalid("Սխալ cursor") from e
        since = now() - timedelta(hours=24) if kind == "stories" else None  # only active stories
        rows = self.repo.media(self.account.id, kind, since, before, limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        nxt = f"{rows[-1].posted_at.isoformat()}_{rows[-1].id}" if more and rows else None
        return MediaPage(items=[_media(p) for p in rows], next_cursor=nxt)

    # ---------- stats ----------
    def stats(self, range_: str) -> StatsOut:
        t = now()
        since = t.replace(hour=0, minute=0, second=0) if range_ == "today" else t - timedelta(days=7)
        a = self.account.id
        return StatsOut(
            range=range_, triggered=self.repo.runs_since(a, since),
            dm_sent=self.repo.messages_since(a, since, "bot"),
            clicks=self.repo.messages_since(a, since, "contact", "postback"),
            links=self.repo.runs_since(a, since, step="done"),
            ai_replies=self.repo.messages_since(a, since, "ai"),
            active_rules=self.repo.count_active(a),
        )

    # ---------- AI replies settings ----------
    def ai_settings(self) -> AiSettingsIO:
        s = self.repo.ai_settings(self.account.id)
        if s is None:
            return AiSettingsIO()
        return AiSettingsIO(enabled=s.enabled, about=s.about or "", prices=s.prices or "", faq=s.faq or [],
                            tone=s.tone, emojis=s.emojis, handoff=s.handoff or [], language_mode=s.language_mode)

    def save_ai_settings(self, data: AiSettingsIO) -> AiSettingsIO:
        _require_ai()
        s = self.repo.ai_settings(self.account.id)
        if s is None:
            s = AiSettings(ig_account_id=self.account.id)
            self.repo.add(s)
        s.enabled, s.about, s.prices = data.enabled, data.about, data.prices
        s.faq = [f.model_dump() for f in data.faq if f.q or f.a]
        s.tone, s.emojis, s.handoff, s.language_mode = data.tone, data.emojis, sorted(set(data.handoff)), data.language_mode
        self.repo.commit()
        return self.ai_settings()

    def ai_test(self, question: str) -> AiTestOut:
        _require_ai()
        """Phase 3 stand-in until the AI provider is connected (Phase 6): answers from the FAQ and prices only,
        hands off what it can't answer — the same rules the real AI will follow."""
        s = self.ai_settings()
        note = "Սա նախնական տարբերակ է՝ պատասխանում է միայն «Հաճախակի հարցեր»-ից և գներից։ Իրական AI-ը կմիացվի հաջորդ փուլերում։"
        if "collab" in s.handoff and any(contains_keyword(question, k) for k in
                                         ("համագործակցություն", "համագործակցել", "գովազդ", "collab", "сотрудничество", "реклама")):
            return AiTestOut(answer=None, handoff=True, note="Համագործակցության առաջարկ է → կփոխանցվի քեզ։ " + note)
        if "complaint" in s.handoff and any(contains_keyword(question, k) for k in ("բողոք", "վատ", "խաբեցիք", "жалоба")):
            return AiTestOut(answer=None, handoff=True, note="Բողոք է → կփոխանցվի քեզ։ " + note)
        q = set(tokens(question))
        best, score = None, 0.0
        for f in s.faq:
            ft = set(tokens(f.q))
            if ft and (sc := len(q & ft) / len(ft)) > score:
                best, score = f, sc
        if best and score >= 0.5:
            return AiTestOut(answer=best.a, handoff=False, note=note)
        if s.prices and any(contains_keyword(question, k) for k in ("գին", "գինը", "արժե", "արժի", "price", "цена", "сколько")):
            return AiTestOut(answer=s.prices, handoff=False, note=note)
        if "unsure" in s.handoff:
            return AiTestOut(answer=None, handoff=True, note="AI-ն վստահ չէ → կփոխանցվի քեզ։ " + note)
        return AiTestOut(answer="Շնորհակալություն հարցի համար 😊 Շուտով կպատասխանեմ։", handoff=False, note=note)
