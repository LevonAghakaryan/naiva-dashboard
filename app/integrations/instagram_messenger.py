"""What the automation engine needs from Instagram, behind one small interface.

InstagramMessenger talks to the Graph API with the account's token; DryRunMessenger only logs
(demo accounts, INSTAGRAM_SEND=false, the local simulator, tests).
"""
from __future__ import annotations

import itertools
import logging
from typing import Protocol

from app.integrations.instagram_graph import InstagramClient, InstagramError
from app.models import IgAccount
from core.config import settings

log = logging.getLogger(__name__)

PROFILE_FIELDS = "name,username,profile_pic,follower_count,is_user_follow_business"


def text_message(text: str) -> dict:
    return {"text": text}


def button_message(text: str, buttons: list[dict]) -> dict:
    """Button template: text ≤ 640, 1–3 buttons ({type: postback|web_url, title, payload|url})."""
    return {"attachment": {"type": "template", "payload": {"template_type": "button", "text": text, "buttons": buttons}}}


class Messenger(Protocol):
    dry: bool

    def send(self, recipient: dict, message: dict) -> str | None: ...  # → message id
    def reply_comment(self, comment_id: str, text: str) -> str | None: ...
    def profile(self, igsid: str) -> dict | None: ...
    def media(self, media_id: str) -> dict | None: ...


class InstagramMessenger:
    dry = False

    def __init__(self, client: InstagramClient):
        self.client = client

    def send(self, recipient: dict, message: dict) -> str | None:
        return self.client.send_message(recipient, message).get("message_id")

    def reply_comment(self, comment_id: str, text: str) -> str | None:
        return self.client.reply_comment(comment_id, text).get("id")

    def profile(self, igsid: str) -> dict | None:
        """Best effort: not documented for Unified login tokens, so a failure just means «unknown»."""
        try:
            return self.client.user_profile(igsid, PROFILE_FIELDS)
        except InstagramError as e:
            log.info("user profile %s unavailable: %s", igsid, e)
            return None

    def media(self, media_id: str) -> dict | None:
        try:
            return self.client.media_info(media_id)
        except InstagramError as e:
            log.info("media %s unavailable: %s", media_id, e)
            return None


class DryRunMessenger:
    """Records what would be sent. `following` decides the follow-gate answer."""

    dry = True
    _ids = itertools.count(1)

    def __init__(self, following: bool | None = True):
        self.sent: list[tuple[dict, dict]] = []
        self.replies: list[tuple[str, str]] = []
        self.following = following

    def send(self, recipient: dict, message: dict) -> str | None:
        self.sent.append((recipient, message))
        log.info("[dry-run] DM to %s: %s", recipient, message)
        return f"dry_mid_{next(self._ids)}"

    def reply_comment(self, comment_id: str, text: str) -> str | None:
        self.replies.append((comment_id, text))
        log.info("[dry-run] comment reply to %s: %s", comment_id, text)
        return f"dry_cid_{next(self._ids)}"

    def profile(self, igsid: str) -> dict | None:
        return None if self.following is None else {"is_user_follow_business": self.following}

    def media(self, media_id: str) -> dict | None:
        return None


def messenger_for(account: IgAccount) -> Messenger:
    if account.ig_user_id.startswith("demo_") or not settings.instagram_send:
        return DryRunMessenger()
    return InstagramMessenger(InstagramClient(account.get_access_token(), account.ig_user_id))
