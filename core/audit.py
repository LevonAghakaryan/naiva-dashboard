"""Security event log: one JSON line per event in data/logs/security.log (rotated, 10 × 5 MB) and in the
server log. Read it when something looks wrong: who was locked out, a stolen refresh token, CSRF refusals.

Never pass passwords, codes, tokens or emails' contents here: only ids, IPs, usernames and event names.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from core.config import BASE_DIR, settings

LOG_PATH = BASE_DIR / "data" / "logs" / "security.log"
# events that deserve a look right away (logged as WARNING)
WARN = frozenset({"refresh_token_reuse", "login_locked", "csrf_refused", "twofa_locked", "passkey_sign_count",
                  "production_problem"})

log = logging.getLogger("creatorly.security")
log.setLevel(logging.INFO)
_ready = False


def _setup() -> None:
    global _ready
    _ready = True
    if not settings.security_log_file:
        return
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_PATH, maxBytes=5 * 1024 * 1024, backupCount=10, encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)


def _clean(value):
    if isinstance(value, str):  # no log injection: one event = one line
        return value.replace("\r", " ").replace("\n", " ")[:300]
    return value


def event(name: str, **fields) -> None:
    if not _ready:
        _setup()
    record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": name}
    record.update({k: _clean(v) for k, v in fields.items() if v is not None})
    log.log(logging.WARNING if name in WARN else logging.INFO, json.dumps(record, ensure_ascii=False))
