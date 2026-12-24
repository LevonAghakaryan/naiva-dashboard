"""Post thumbnails served from our own server.

Instagram CDN links expire after a few days and are often blocked by browsers' tracking protection
(cdninstagram.com is a Meta domain). So the server downloads a thumbnail once, keeps it in data/thumbs/,
and when the stored CDN link has expired asks the Graph API for a fresh one (posts.thumbnail_url is updated).
"""
from __future__ import annotations

import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from app.integrations.instagram_graph import InstagramClient, InstagramError
from app.integrations.instagram_messenger import messenger_for
from app.models import Contact, IgAccount, Post
from core.config import BASE_DIR

log = logging.getLogger(__name__)

CACHE_DIR = BASE_DIR / "data" / "thumbs"
MAX_AGE = 30 * 86400  # a post's cover doesn't change; refresh monthly anyway
MAX_BYTES = 5 * 1024 * 1024


def thumb_url(post: Post | None) -> str | None:
    """What the frontend should load: our proxy, or nothing (→ gradient + caption)."""
    if post is None or (not post.thumbnail_url and post.ig_media_id.startswith("demo_")):
        return None
    # real posts without a stored link too: Instagram sometimes omits it during a sync, the proxy asks again
    return f"/api/media/{post.id}/thumb"


# SSRF guard: the server only fetches pictures from Meta's CDNs over https. A stored URL pointing anywhere
# else (http://127.0.0.1:3306, the cloud metadata address, file:///…) is never requested.
ALLOWED_HOST_SUFFIXES = (".cdninstagram.com", ".fbcdn.net", ".fbsbx.com")
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/avif")


def allowed_image_url(url: str | None) -> bool:
    if not url or len(url) > 4096:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and not parts.username and parts.port in (None, 443) and \
        any(host.endswith(s) for s in ALLOWED_HOST_SUFFIXES)


class _SameRulesRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is followed only to another allowed CDN address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_image_url(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SameRulesRedirect)


def _download(url: str) -> bytes | None:
    if not allowed_image_url(url):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with _opener.open(req, timeout=15) as r:  # noqa: S310 — https + Meta CDN only (allowed_image_url)
            if (r.headers.get("Content-Type") or "").split(";")[0].strip().lower() not in IMAGE_TYPES:
                return None
            data = r.read(MAX_BYTES + 1)
            return data if len(data) <= MAX_BYTES else None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


class MediaService:
    def __init__(self, db, account: IgAccount, cache_dir: Path = CACHE_DIR):
        self.db = db
        self.account = account
        self.cache_dir = cache_dir

    def thumbnail(self, post_id: int) -> tuple[bytes, str] | None:
        """(image bytes, content type) or None when there's no picture."""
        post = self.db.get(Post, post_id)
        if post is None or post.ig_account_id != self.account.id:
            return None
        path = self.cache_dir / f"{post.id}.jpg"
        if path.exists() and time.time() - path.stat().st_mtime < MAX_AGE:
            return path.read_bytes(), "image/jpeg"
        data = _download(post.thumbnail_url) if post.thumbnail_url else None
        if data is None and not self.account.ig_user_id.startswith("demo_"):
            fresh = self._fresh_url(post)
            if fresh:
                data = _download(fresh)
        if data is None:
            return (path.read_bytes(), "image/jpeg") if path.exists() else None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data, "image/jpeg"

    def _fresh_url(self, post: Post) -> str | None:
        """Expired CDN link → ask Instagram for the current one and remember it."""
        try:
            info = InstagramClient(self.account.get_access_token(), self.account.ig_user_id).media_info(post.ig_media_id)
        except (InstagramError, ValueError) as e:
            log.info("thumbnail refresh for post %s failed: %s", post.id, e)
            return None
        url = info.get("thumbnail_url") or (info.get("media_url") if info.get("media_type") != "VIDEO" else None)
        if url and url != post.thumbnail_url:
            post.thumbnail_url = url
            self.db.commit()
        return url

    # ---------- contacts' profile pictures ----------
    def avatar(self, contact_id: int) -> tuple[bytes, str] | None:
        """A contact's profile picture. Instagram shares the profile only after the person wrote or tapped a
        button, so a miss is remembered for a few hours (a `.none` marker) instead of asking on every page load."""
        c = self.db.get(Contact, contact_id)
        if c is None or c.ig_account_id != self.account.id or not is_real_contact(c):
            return None
        path = self.cache_dir / f"c{c.id}.jpg"
        miss = self.cache_dir / f"c{c.id}.none"
        if path.exists() and time.time() - path.stat().st_mtime < AVATAR_MAX_AGE:
            return path.read_bytes(), "image/jpeg"
        data = _download(c.profile_pic_url) if c.profile_pic_url else None
        if data is None and not (miss.exists() and time.time() - miss.stat().st_mtime < AVATAR_RETRY):
            if refresh_profile(c, messenger_for(self.account)):
                self.db.commit()
                data = _download(c.profile_pic_url) if c.profile_pic_url else None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if data is None:
            miss.touch()
            return (path.read_bytes(), "image/jpeg") if path.exists() else None
        miss.unlink(missing_ok=True)
        path.write_bytes(data)
        return data, "image/jpeg"


AVATAR_MAX_AGE = 3 * 86400
AVATAR_RETRY = 6 * 3600


def is_real_contact(c: Contact) -> bool:
    return not c.ig_scoped_id.startswith(("demo_", "sim_"))


def avatar_url(c: Contact) -> str | None:
    """Our proxy for real Instagram users; demo/simulator contacts show initials."""
    return f"/api/media/contacts/{c.id}/avatar" if is_real_contact(c) else c.profile_pic_url


def refresh_profile(c: Contact, messenger) -> bool:
    """Fill name / username / picture / followers from Instagram. False when Instagram didn't share it."""
    p = messenger.profile(c.ig_scoped_id) or {}
    if not p.get("profile_pic") and not p.get("username"):
        return False
    c.username = p.get("username") or c.username
    if p.get("name") or not c.name or c.name == c.username:
        c.name = p.get("name") or c.username
    c.profile_pic_url = p.get("profile_pic") or c.profile_pic_url
    if p.get("follower_count") is not None:
        c.followers_count = int(p["follower_count"])
    return True
