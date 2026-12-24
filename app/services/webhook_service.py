"""Instagram webhooks (creatorly-namakner-boter.md §8.2): verify the signature, store each event once
(event_key UNIQUE), answer 200 right away, process in the background with retries (1, 5, 15, 30 min; 5 tries)."""
from __future__ import annotations

import hashlib
import hmac
import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from app.integrations.instagram_messenger import messenger_for
from app.models import WebhookEvent
from app.repositories.engine_repository import EngineRepository
from app.services.bot_engine import BotEngine, now
from core.config import settings
from core.database import SessionLocal

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
BACKOFF_MIN = (1, 5, 15, 30)
_lock = threading.Lock()  # one processor at a time (request background task vs. worker thread)


def signature_ok(raw: bytes, header: str | None, secret: str | None = None) -> bool:
    secret = settings.meta_app_secret if secret is None else secret
    if not secret or not header or not header.startswith("sha256=") or len(header) != 71:
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def _key(*parts) -> str:
    key = ":".join(str(p) for p in parts)
    return key if len(key) <= 180 else parts[0] + ":" + hashlib.sha256(key.encode()).hexdigest()


def split_events(body: dict) -> list[tuple[str, dict]]:
    """Meta batches many updates in one POST → one stored event each, with a stable key for dedup."""
    if body.get("object") != "instagram":
        return []
    out = []
    for entry in body.get("entry") or []:
        acc = str(entry.get("id") or "")
        for ch in entry.get("changes") or []:
            if ch.get("field") == "comments":
                v = ch.get("value") or {}
                cid = v.get("comment_id") or v.get("id")
                if cid:
                    out.append((_key("comment", cid), {"kind": "comment", "account": acc, "value": v}))
        for it in entry.get("messaging") or []:
            if "message" in it:
                mid = (it.get("message") or {}).get("mid")
                if mid:
                    out.append((_key("message", mid), {"kind": "message", "account": acc, "item": it}))
            elif "postback" in it:
                pb = it.get("postback") or {}
                mid = pb.get("mid") or f"{(it.get('sender') or {}).get('id')}:{it.get('timestamp')}"
                out.append((_key("postback", mid), {"kind": "postback", "account": acc, "item": it}))
    return out


def store_events(repo: EngineRepository, body: dict) -> int:
    """Returns how many new events were stored (duplicates are skipped)."""
    new = 0
    for key, payload in split_events(body):
        if repo.try_add(WebhookEvent(event_key=key, payload=payload, status="pending")):
            new += 1
    repo.commit()
    return new


def process_pending(repo: EngineRepository, messenger_factory: Callable = messenger_for,
                    clock: Callable[[], datetime] = now) -> int:
    """Process due events; a failing event is retried later and given up after MAX_ATTEMPTS."""
    if not _lock.acquire(blocking=False):
        return 0
    done = 0
    try:
        for ev in repo.due_events(clock()):
            ev_id, payload = ev.id, ev.payload
            engine = BotEngine(repo, messenger_factory, clock)
            try:
                engine.handle(payload)
                ev.status, ev.processed_at, ev.error = "done", clock(), None
                repo.commit()
                done += 1
            except Exception as e:  # noqa: BLE001 — any failure is retried, never lost
                repo.rollback()
                log.exception("webhook event %s failed", ev_id)
                ev = repo.db.get(WebhookEvent, ev_id)
                ev.attempts += 1
                ev.error = str(e)[:1000]
                if ev.attempts >= MAX_ATTEMPTS:
                    ev.status = "failed"
                else:
                    ev.next_try_at = clock() + timedelta(minutes=BACKOFF_MIN[min(ev.attempts, len(BACKOFF_MIN)) - 1])
                repo.commit()
        for run in repo.queued_runs():
            try:
                BotEngine(repo, messenger_factory, clock).resume_queued(run)
                repo.commit()
            except Exception:  # noqa: BLE001
                repo.rollback()
                log.exception("queued run %s failed", run.id)
    finally:
        _lock.release()
    return done


# ---------- background worker (started in app lifespan) ----------
_wake = threading.Event()
_stop = threading.Event()


def wake() -> None:
    _wake.set()


def _loop(interval: float) -> None:
    log.info("bots worker started")
    while not _stop.is_set():
        try:
            with SessionLocal() as db:
                process_pending(EngineRepository(db))
        except Exception:  # noqa: BLE001 — e.g. DB down; try again next round
            log.exception("bots worker round failed")
        _wake.wait(interval)
        _wake.clear()


def start_worker(interval: float = 5.0) -> threading.Thread:
    _stop.clear()
    t = threading.Thread(target=_loop, args=(interval,), name="bots-worker", daemon=True)
    t.start()
    return t


def stop_worker() -> None:
    _stop.set()
    _wake.set()
