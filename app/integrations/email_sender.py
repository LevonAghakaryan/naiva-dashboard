"""Sends one email. Which way depends on settings.email_backend (README «Email»):

- console: printed to the server log (default, nothing to set up)
- smtp:    any SMTP server. Locally Mailpit catches everything: localhost:1025, inbox at http://localhost:8025
- resend:  Resend HTTP API (resend.com), for the live site; needs RESEND_API_KEY and a verified domain
- memory:  kept in `outbox` (tests)

Never raises: a failed email is logged, the request that triggered it still succeeds.
"""
from __future__ import annotations

import json
import logging
import smtplib
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.message import EmailMessage

from core.config import settings

log = logging.getLogger("uvicorn.error")

RESEND_URL = "https://api.resend.com/emails"


@dataclass
class Mail:
    to: str
    subject: str
    text: str
    html: str


outbox: list[Mail] = []  # email_backend=memory


def send(mail: Mail) -> bool:
    backend = settings.email_backend.strip().lower()
    try:
        if backend == "memory":
            outbox.append(mail)
        elif backend == "smtp":
            _smtp(mail)
        elif backend == "resend":
            _resend(mail)
        else:
            log.info("EMAIL (console) to=%s subject=%s\n%s", mail.to, mail.subject, mail.text)
        return True
    except Exception as e:  # noqa: BLE001 — an email must never break the request
        log.warning("email to %s failed (%s): %s", mail.to, backend, e)
        return False


def _smtp(mail: Mail) -> None:
    msg = EmailMessage()
    msg["From"] = settings.email_from
    msg["To"] = mail.to
    msg["Subject"] = mail.subject
    msg.set_content(mail.text)
    msg.add_alternative(mail.html, subtype="html")
    # Certificates are verified (smtplib's own default context does not check them).
    tls = ssl.create_default_context()
    if settings.smtp_port == 465:  # implicit TLS ("SMTPS")
        conn = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15, context=tls)
    else:
        conn = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
    with conn as s:
        if settings.smtp_starttls and settings.smtp_port != 465:
            s.starttls(context=tls)
        if settings.smtp_user:
            s.login(settings.smtp_user, settings.smtp_password)
        s.send_message(msg)


def _resend(mail: Mail) -> None:
    if not settings.resend_api_key:
        raise RuntimeError("RESEND_API_KEY is not set in .env")
    body = json.dumps({"from": settings.email_from, "to": [mail.to], "subject": mail.subject,
                       "text": mail.text, "html": mail.html}).encode()
    req = urllib.request.Request(RESEND_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {settings.resend_api_key}", "Content-Type": "application/json",
        "User-Agent": "creatorly"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # nosec B310 — fixed https URL (RESEND_URL)
            resp.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Resend {e.code}: {e.read()[:300]!r}") from None
