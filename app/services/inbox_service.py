"""«Նամակներ» business logic: list, conversation, reply (24h window), flags, summary."""
from __future__ import annotations

from datetime import datetime

from app.integrations.instagram_graph import InstagramError
from app.integrations.instagram_messenger import messenger_for, text_message
from app.models import Conversation, Deal, IgAccount, Message
from app.models.inbox import mid_key
from app.services.media_service import avatar_url, thumb_url
from app.repositories.inbox_repository import InboxRepository
from app.schemas.inbox import (
    ContactOut,
    ConversationDetail,
    ConversationItem,
    ConversationList,
    ConversationPatch,
    DealOut,
    MessageOut,
    MessagesPage,
    RuleRef,
    SourceCard,
    SummaryOut,
)

PAGE_SIZE = 30
MESSAGES_PAGE = 50
PREVIEW_LEN = 120


class InboxNotFound(Exception):
    pass


class InboxInvalid(Exception):
    pass


class WindowClosed(Exception):
    pass


class InboxSendFailed(Exception):
    pass


# Until AI is connected (Phase 6): short ready-made replies per category.
SUGGESTIONS = {
    "collab": ["Շնորհակալություն առաջարկի համար։ Կուղարկե՞ք brief-ը և ժամկետները։",
               "Ուրախ կլինեմ համագործակցել։ Կարո՞ղ ենք վաղը զանգով քննարկել։",
               "Ահա իմ media kit-ը, այնտեղ կան գներն ու փաթեթները։"],
    "question": ["Շնորհակալ եմ հարցի համար 😊", "Մանրամասները՝ բիոյի հղումում։", "Գրիր, եթե այլ հարց ունես 🙂"],
    "feedback": ["Շատ շնորհակալ եմ 💛", "Ուրախ եմ, որ դուր եկավ 😊", "Շնորհակալություն, դա ինձ ոգեշնչում է ✨"],
    "other": ["Բարև 😊", "Շնորհակալություն նամակի համար", "Կպատասխանեմ մի փոքր ուշ"],
}


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _cursor(at: datetime, id_: int) -> str:
    return f"{at.isoformat()}_{id_}"


def _parse_cursor(cursor: str | None) -> tuple[datetime, int] | None:
    if not cursor:
        return None
    try:
        at, id_ = cursor.rsplit("_", 1)
        return datetime.fromisoformat(at), int(id_)
    except ValueError as e:
        raise InboxInvalid("Սխալ cursor") from e


def _preview(m: Message | None) -> str:
    if m is None:
        return ""
    if m.message_type == "file":
        return "📎 " + ((m.payload or {}).get("name") or "Ֆայլ")
    if m.message_type == "image":
        return "🖼 Նկար"
    if m.message_type == "postback":
        return "👆 Սեղմեց․ " + (m.body or "")
    text = " ".join((m.body or "").split())
    return text[:PREVIEW_LEN]


class InboxService:
    def __init__(self, repo: InboxRepository, account: IgAccount, messenger_factory=messenger_for):
        self.repo = repo
        self.account = account
        self.messenger_factory = messenger_factory

    # ---------- list ----------
    def conversations(self, filter_: str = "all", q: str | None = None, cursor: str | None = None,
                      limit: int = PAGE_SIZE) -> ConversationList:
        q = (q or "").strip()[:100] or None
        rows = self.repo.list_conversations(self.account.id, filter_=filter_, q=q,
                                            before=_parse_cursor(cursor), limit=limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        last = self.repo.last_messages([c.id for c in rows])
        rules = self.repo.rules_by_id(self.account.id, {c.source_rule_id for c in rows if c.source_rule_id})
        items = [self._item(c, last.get(c.id), rules) for c in rows]
        nxt = _cursor(rows[-1].last_message_at, rows[-1].id) if more and rows else None
        return ConversationList(items=items, next_cursor=nxt)

    def _item(self, c: Conversation, last: Message | None, rules: dict) -> ConversationItem:
        ct = c.contact
        rule = rules.get(c.source_rule_id) if c.source_rule_id else None
        return ConversationItem(
            id=c.id,
            contact=ContactOut(id=ct.id, name=ct.name or ct.username or "Instagram user", username=ct.username,
                               avatar_url=avatar_url(ct), followers=ct.followers_count, type=ct.type),
            category=c.category, is_important=c.is_important, bot_paused=c.bot_paused,
            unread_count=c.unread_count, last_message_at=c.last_message_at,
            preview=_preview(last), last_sender=last.sender if last else None,
            replied_by=last.sender if last and last.sender in ("bot", "ai") else None,
            source_rule=RuleRef(id=rule.id, name=rule.name) if rule else None,
        )

    # ---------- one conversation ----------
    def _get(self, conv_id: int) -> Conversation:
        conv = self.repo.get_conversation(self.account.id, conv_id)
        if conv is None:
            raise InboxNotFound("Զրույցը չի գտնվել")
        return conv

    def _detail(self, conv: Conversation) -> ConversationDetail:
        last = self.repo.last_messages([conv.id]).get(conv.id)
        rules = self.repo.rules_by_id(self.account.id, {conv.source_rule_id} if conv.source_rule_id else set())
        item = self._item(conv, last, rules)
        source = None
        if conv.source_rule_id or conv.source_media_id:
            rule = rules.get(conv.source_rule_id)
            post = self.repo.get_post(self.account.id, conv.source_media_id)
            source = SourceCard(
                rule=item.source_rule, trigger_type=rule.trigger_type if rule else None,
                comment_text=conv.source_comment_text,
                media_type=post.type if post else None, media_thumb=thumb_url(post),
                media_permalink=post.permalink if post else None,
            )
        return ConversationDetail(**item.model_dump(), window_expires_at=conv.window_expires_at,
                                  status=conv.status, source=source)

    def messages(self, conv_id: int, cursor: str | None = None) -> MessagesPage:
        conv = self._get(conv_id)
        try:
            before = int(cursor) if cursor else None
        except ValueError as e:
            raise InboxInvalid("Սխալ cursor") from e
        rows = self.repo.list_messages(conv.id, before, MESSAGES_PAGE + 1)
        more = len(rows) > MESSAGES_PAGE
        rows = rows[-MESSAGES_PAGE:]
        return MessagesPage(
            conversation=self._detail(conv),
            messages=[self._msg(m) for m in rows],
            next_cursor=str(rows[0].id) if more and rows else None,
            now=now(),
        )

    @staticmethod
    def _msg(m: Message) -> MessageOut:
        return MessageOut(id=m.id, direction=m.direction, sender=m.sender, type=m.message_type, body=m.body,
                          attachment_url=m.attachment_url, payload=m.payload, rule_id=m.rule_id, sent_at=m.sent_at)

    def send(self, conv_id: int, text: str) -> MessageOut:
        """Reply as the blogger: sent through Instagram first, stored only when Instagram accepted it.
        Instagram allows it only within 24h of the person's last message (or click)."""
        conv = self._get(conv_id)
        t = now()
        if conv.window_expires_at is None or conv.window_expires_at <= t:
            raise WindowClosed("24 ժամն անցել է․ կարող ես պատասխանել, երբ մարդը նորից գրի")
        mid = None
        igsid = conv.contact.ig_scoped_id
        if not igsid.startswith(("demo_", "sim_")):  # demo / simulator contacts don't exist on Instagram
            messenger = self.messenger_factory(self.account)
            try:
                mid = messenger.send({"id": igsid}, text_message(text))
            except InstagramError as e:
                raise InboxSendFailed(f"Instagram-ը չընդունեց նամակը. {e}") from e
        msg = self.repo.add_message(Message(conversation_id=conv.id, ig_message_id=mid_key(mid), direction="out", sender="user",
                                            message_type="text", body=text, sent_at=t))
        conv.last_message_at = t
        conv.unread_count = 0
        self.repo.commit()
        return self._msg(msg)

    def update(self, conv_id: int, patch: ConversationPatch) -> ConversationDetail:
        conv = self._get(conv_id)
        for field, value in patch.model_dump(exclude_none=True).items():
            setattr(conv, field, value)
        self.repo.commit()
        return self._detail(conv)

    def mark_read(self, conv_id: int) -> None:
        conv = self._get(conv_id)
        if conv.unread_count:
            conv.unread_count = 0
            self.repo.commit()

    def suggestions(self, conv_id: int) -> list[str]:
        return SUGGESTIONS.get(self._get(conv_id).category, SUGGESTIONS["other"])

    def create_deal(self, conv_id: int) -> DealOut:
        """«Ֆինանսներ +»: a deal in the "negotiation" stage for this contact (once)."""
        conv = self._get(conv_id)
        ct = conv.contact
        deal = self.repo.find_deal(self.account.user_id, ct.id)
        if deal:
            return DealOut(id=deal.id, created=False, brand_name=deal.brand_name)
        deal = Deal(user_id=self.account.user_id, contact_id=ct.id, brand_name=(ct.name or ct.username or "Instagram")[:120],
                    stage="negotiation")
        self.repo.add(deal)
        self.repo.commit()
        return DealOut(id=deal.id, created=True, brand_name=deal.brand_name)

    # ---------- header ----------
    def summary(self) -> SummaryOut:
        today = now().replace(hour=0, minute=0, second=0)
        return SummaryOut(unread=self.repo.unread_conversations(self.account.id),
                          auto_replies_today=self.repo.auto_replies_since(self.account.id, today),
                          has_conversations=self.repo.has_conversations(self.account.id))
