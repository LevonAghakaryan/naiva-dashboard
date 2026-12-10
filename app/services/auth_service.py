"""Registration, login (username or email), JWT refresh and TOTP 2FA. Flow: README «Auth»."""
from __future__ import annotations

import base64
import hashlib
import io
import re
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta

import jwt
import pyotp
import qrcode

from app.integrations import email_sender
from app.integrations.email_sender import Mail
from app.models import User
from app.repositories.auth_repository import AuthRepository
from app.services import auth_emails
from core import security
from core.config import settings
from core.rate_limit import FailureLimiter

INVALID_LOGIN = "invalid login or password"
EXPIRED_TEMP = "expired, login again"
INVALID_CODE = "invalid code"
EMAIL_NOT_VERIFIED = "email not verified"
INVALID_LINK = "invalid or expired link"
BACKUP_CODES_COUNT = 10
GOOGLE_UNVERIFIED = "google email not verified"
# password_hash of users who signed up with Google: not a bcrypt hash, so no password ever matches.
# They can set one with «forgot password» (the link goes to the same Gmail).
NO_PASSWORD = "!google-only"

# One limiter for the whole process: keys are "login:<value>", "user:<id>" and "ip:<address>".
login_limiter = FailureLimiter(settings.login_max_failures, settings.login_failure_window_minutes * 60)
# Emails sent: per address ("mail:<email>") and, three times looser, per IP ("ip:<address>").
mail_limiter = FailureLimiter(settings.email_max_per_window, settings.email_window_minutes * 60)
mail_ip_limiter = FailureLimiter(settings.email_max_per_window * 3, settings.email_window_minutes * 60)


class AuthError(Exception):
    """«Who are you» failed → 401."""
    status = 401


class AuthForbidden(AuthError):
    """Known user, not allowed → 403."""
    status = 403


class AuthConflict(AuthError):
    status = 409


class AuthBadRequest(AuthError):
    status = 400


class TooManyAttempts(AuthError):
    status = 429


class EmailNotVerified(AuthForbidden):
    """Right password, but the link from the registration email wasn't clicked yet → 403.
    Carries the address (safe: the password matched) so the page can offer «send again»."""

    def __init__(self, message: str, email: str):
        super().__init__(message)
        self.email = email


class AuthService:
    def __init__(self, repo: AuthRepository, mailer: Callable[[Mail], object] | None = None):
        self.repo = repo
        self.mailer = mailer or email_sender.send  # the router passes one that sends in the background

    # ---------- register / login
    def register(self, username: str, email: str, password: str, ip: str = "unknown") -> User:
        """Saves the user and emails the verification link (login waits for it, see settings)."""
        email = email.lower()
        if self.repo.taken(username, email):
            raise AuthConflict("username or email already taken")
        user = User(username=username, email=email, name=username,
                    password_hash=security.hash_password(password))
        if not settings.require_email_verification:
            user.email_verified_at = datetime.now()
        self.repo.add_user(user)
        self.repo.commit()
        if user.email_verified_at is None:
            self._send_link(user, "verify", ip)
        return user

    def login(self, login: str, password: str, ip: str) -> dict:
        login = login.strip()
        keys = (f"login:{login.lower()}", f"ip:{ip}")
        if login_limiter.blocked(*keys):
            raise TooManyAttempts("too many attempts, try again later")
        user = self.repo.get_by_email(login.lower()) if "@" in login else self.repo.get_by_username(login)
        if user is None:
            security.burn_password_check(password)
            ok = False
        else:
            ok = security.verify_password(password, user.password_hash)
        if not ok:
            login_limiter.fail(*keys)
            raise AuthError(INVALID_LOGIN)
        if not user.is_active:
            raise AuthForbidden("account is disabled")
        login_limiter.clear(keys[0])
        if user.email_verified_at is None and settings.require_email_verification:
            raise EmailNotVerified(EMAIL_NOT_VERIFIED, user.email)  # after the password check: no hint for strangers
        if user.totp_enabled:
            return {"requires_2fa": True, "temp_token": security.create_2fa_token(user)}
        return self._tokens(user)

    def google_login(self, claims: dict) -> dict:
        """Verified Google ID token → our user (found by Google id, else by email, else created).
        Same result as login(): tokens, or {"requires_2fa"} when the user turned 2FA on."""
        email = str(claims.get("email") or "").strip().lower()
        if not email or claims.get("email_verified") is not True:
            raise AuthForbidden(GOOGLE_UNVERIFIED)
        sub = str(claims["sub"])
        user = self.repo.get_by_google_sub(sub)
        if user is None:
            user = self.repo.get_by_email(email)
            if user is not None:
                self._link_google(user, sub)
            else:
                user = self._google_user(sub, email, claims.get("name"))
        if not user.is_active:
            raise AuthForbidden("account is disabled")
        if user.totp_enabled:
            return {"requires_2fa": True, "temp_token": security.create_2fa_token(user)}
        return self._tokens(user)

    def _link_google(self, user: User, sub: str) -> None:
        """Same email registered with a password. Google proved the address is theirs, so the account
        is theirs. If the email was never verified, whoever set that password may not own the address:
        the password stops working (they can set a new one via «forgot password»)."""
        if user.google_sub and user.google_sub != sub:  # another Google account had this address before
            raise AuthConflict("email is linked to another Google account")
        user.google_sub = sub
        if user.email_verified_at is None:
            user.email_verified_at = datetime.now()
            user.password_hash = NO_PASSWORD
            user.token_version += 1
        self.repo.commit()

    def _google_user(self, sub: str, email: str, name: str | None) -> User:
        base = re.sub(r"[^A-Za-z0-9_]", "_", email.split("@")[0])[:24].strip("_") or "user"
        base = base if len(base) >= 3 else f"{base}_user"
        username = base
        while self.repo.get_by_username(username) is not None:
            username = f"{base}_{secrets.token_hex(3)}"
        user = User(username=username, email=email, name=(name or username)[:120], google_sub=sub,
                    password_hash=NO_PASSWORD, email_verified_at=datetime.now())
        self.repo.add_user(user)
        self.repo.commit()
        return user

    def login_2fa(self, temp_token: str, code: str, ip: str) -> dict:
        payload = self._decode(temp_token, security.TWO_FA, EXPIRED_TEMP)
        user = self.repo.get_user(int(payload["sub"]))
        if user is None or not user.totp_enabled:
            raise AuthError(EXPIRED_TEMP)
        if not user.is_active:
            raise AuthForbidden("account is disabled")
        keys = (f"user:{user.id}", f"ip:{ip}")
        if login_limiter.blocked(*keys):
            raise TooManyAttempts("too many attempts, try again later")
        if not self._second_factor_ok(user, code):
            login_limiter.fail(*keys)
            raise AuthError(INVALID_CODE)
        login_limiter.clear(keys[0])
        return self._tokens(user)

    def refresh(self, refresh_token: str) -> dict:
        payload = self._decode(refresh_token, security.REFRESH, "invalid refresh token")
        user = self.repo.get_user(int(payload["sub"]))
        if user is None or payload.get("ver") != user.token_version:
            raise AuthError("invalid refresh token")
        if not user.is_active:
            raise AuthForbidden("account is disabled")
        return {"access_token": security.create_access_token(user), "token_type": "bearer"}

    # ---------- logged-in actions
    def change_password(self, user: User, old_password: str, new_password: str, code: str | None) -> None:
        if not security.verify_password(old_password, user.password_hash):
            raise AuthError("wrong password")
        if user.totp_enabled and not (code and self._second_factor_ok(user, code)):
            raise AuthError(INVALID_CODE)
        user.password_hash = security.hash_password(new_password)
        user.token_version += 1
        self.repo.commit()

    def logout_all(self, user: User) -> None:
        user.token_version += 1
        self.repo.commit()

    def setup_2fa(self, user: User) -> dict:
        if user.totp_enabled:
            raise AuthBadRequest("2FA is already enabled")
        secret = pyotp.random_base32()
        user.totp_secret = security.encrypt_secret(secret)
        user.totp_last_used_step = None
        self.repo.commit()
        url = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=settings.totp_issuer)
        png = io.BytesIO()
        qrcode.make(url).save(png, format="PNG")
        return {"qr_png_base64": base64.b64encode(png.getvalue()).decode(), "secret": secret, "otpauth_url": url}

    def confirm_2fa(self, user: User, code: str) -> list[str]:
        if user.totp_enabled:
            raise AuthBadRequest("2FA is already enabled")
        if not user.totp_secret:
            raise AuthBadRequest("call /auth/2fa/setup first")
        if not security.verify_totp(user, code.strip()):
            raise AuthError(INVALID_CODE)
        user.totp_enabled = True
        codes = [security.new_backup_code() for _ in range(BACKUP_CODES_COUNT)]
        self.repo.replace_backup_codes(user.id, [security.hash_backup_code(c) for c in codes])
        self.repo.commit()
        return codes  # shown once; only hashes are stored

    def disable_2fa(self, user: User, password: str, code: str) -> None:
        if not user.totp_enabled:
            raise AuthBadRequest("2FA is not enabled")
        password_ok = security.verify_password(password, user.password_hash)
        if not (password_ok and self._second_factor_ok(user, code)):
            raise AuthError("invalid password or code")
        user.totp_secret = None
        user.totp_enabled = False
        user.totp_last_used_step = None
        self.repo.delete_backup_codes(user.id)
        user.token_version += 1
        self.repo.commit()

    # ---------- email links: verify the address, reset the password
    def verify_email(self, token: str) -> User:
        """The link from the registration email. The web page then logs in (unless 2FA is on)."""
        user = self._use_link(token, "verify")
        if user.email_verified_at is None:
            user.email_verified_at = datetime.now()
        self.repo.commit()
        return user

    def resend_verification(self, email: str, ip: str) -> None:
        """Always "ok" for the caller, so nobody learns which emails are registered."""
        user = self.repo.get_by_email(email.strip().lower())
        if user is not None and user.is_active and user.email_verified_at is None:
            self._send_link(user, "verify", ip)
        else:
            self._check_ip(ip)

    def forgot_password(self, email: str, ip: str) -> None:
        """Emails a reset link if the address is registered. Always "ok" for the caller."""
        user = self.repo.get_by_email(email.strip().lower())
        if user is not None and user.is_active:
            self._send_link(user, "reset", ip)
        else:
            self._check_ip(ip)

    def reset_password(self, token: str, new_password: str) -> User:
        """New password, every device logged out. Clicking the link also proves the email is theirs.
        2FA stays on: the next login still asks for the code."""
        user = self._use_link(token, "reset")
        user.password_hash = security.hash_password(new_password)
        user.token_version += 1
        if user.email_verified_at is None:
            user.email_verified_at = datetime.now()
        self.repo.commit()
        login_limiter.clear(f"login:{user.username.lower()}", f"login:{user.email}")
        return user

    def issue_tokens(self, user: User) -> dict:
        """Fresh access + refresh pair (web: after register, password change, 2FA disable)."""
        return self._tokens(user)

    # ---------- helpers
    def _check_ip(self, ip: str) -> None:
        if mail_ip_limiter.blocked(f"ip:{ip}"):
            raise TooManyAttempts("too many emails, try again later")
        mail_ip_limiter.fail(f"ip:{ip}")

    def _send_link(self, user: User, purpose: str, ip: str) -> None:
        """New one-time link (older unused ones stop working) → email. Over the limit: an IP gets 429,
        an address is skipped quietly (the answer must look the same for any email)."""
        self._check_ip(ip)
        key = f"mail:{user.email}"
        if mail_limiter.blocked(key):
            return
        mail_limiter.fail(key)
        token = secrets.token_urlsafe(32)
        ttl = (timedelta(hours=settings.email_verify_hours) if purpose == "verify"
               else timedelta(minutes=settings.email_reset_minutes))
        self.repo.spend_email_tokens(user.id, purpose)
        self.repo.add_email_token(user.id, purpose, _hash(token), datetime.now() + ttl)
        self.repo.commit()
        build = auth_emails.verify_email if purpose == "verify" else auth_emails.reset_password
        self.mailer(build(user.email, user.name or user.username, token))

    def _use_link(self, token: str, purpose: str) -> User:
        row = self.repo.get_email_token(_hash(token.strip())) if token else None
        if row is None or row.purpose != purpose or row.used_at is not None or row.expires_at < datetime.now():
            raise AuthBadRequest(INVALID_LINK)
        user = self.repo.get_user(row.user_id)
        if user is None or not user.is_active:
            raise AuthBadRequest(INVALID_LINK)
        self.repo.spend_email_tokens(user.id, purpose)
        return user

    def _tokens(self, user: User) -> dict:
        return {"access_token": security.create_access_token(user),
                "refresh_token": security.create_refresh_token(user), "token_type": "bearer"}

    @staticmethod
    def _decode(token: str, expected_type: str, message: str) -> dict:
        try:
            payload = security.decode_jwt(token)
        except jwt.PyJWTError:
            raise AuthError(message) from None
        if payload.get("type") != expected_type:
            raise AuthError(message)
        return payload

    def _second_factor_ok(self, user: User, code: str) -> bool:
        """A 6-digit TOTP code or an unused backup code (spent on success). Commits on success."""
        code = code.strip()
        if code.isdigit() and len(code) == 6:
            ok = security.verify_totp(user, code)
        else:
            wanted = security.hash_backup_code(code)
            match = next((c for c in self.repo.unused_backup_codes(user.id) if c.code_hash == wanted), None)
            if match is not None:
                self.repo.mark_used(match)
            ok = match is not None
        if ok:
            self.repo.commit()
        return ok


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
