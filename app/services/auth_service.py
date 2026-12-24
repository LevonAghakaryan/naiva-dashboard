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
from qrcode.image.pure import PyPNGImage  # pure-Python PNG: no Pillow (an image library we don't otherwise need)

from app.integrations import email_sender
from app.integrations.email_sender import Mail
from app.models import RefreshToken, User
from app.repositories.auth_repository import AuthRepository
from app.services import auth_emails
from core import audit, security
from core.config import settings
from core.rate_limit import make_limiter

INVALID_LOGIN = "invalid login or password"
EXPIRED_TEMP = "expired, login again"
INVALID_CODE = "invalid code"
EMAIL_NOT_VERIFIED = "email not verified"
INVALID_LINK = "invalid or expired link"
INVALID_REFRESH = "invalid refresh token"
REFRESH_REUSE_GRACE = timedelta(seconds=60)
BACKUP_CODES_COUNT = 10
GOOGLE_UNVERIFIED = "google email not verified"
# password_hash of users who signed up with Google: not a bcrypt hash, so no password ever matches.
# They can set one with «forgot password» (the link goes to the same Gmail).
NO_PASSWORD = "!google-only"

# One limiter for the whole process. Login: "pair:<login>|<ip>" blocks after max failures, "ip:<ip>" and
# "login:<value>" only after 4× as many, so a stranger can't lock a user out by failing on purpose from
# one place, and one IP can't spray many accounts. "user:<id>" guards 2FA codes and password checks.
login_limiter = make_limiter("login", settings.login_max_failures, settings.login_failure_window_minutes * 60)
LOOSE = 4  # × login_max_failures for the per-IP and per-login keys
# New accounts per IP per hour (sign-up spam, mass email-verification sends).
register_limiter = make_limiter("register", settings.registrations_per_ip_hour, 3600)
# Emails sent: per address ("mail:<email>") and, three times looser, per IP ("ip:<address>").
mail_limiter = make_limiter("mail", settings.email_max_per_window, settings.email_window_minutes * 60)
mail_ip_limiter = make_limiter("mail_ip", settings.email_max_per_window * 3, settings.email_window_minutes * 60)


def reset_limiters() -> None:
    """Tests start each case with empty counters."""
    for limiter in (login_limiter, register_limiter, mail_limiter, mail_ip_limiter):
        limiter.reset()
    from app.services import passkey_service  # noqa: PLC0415 (it imports this module)
    passkey_service.used_challenges.reset()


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


class AuthUnprocessable(AuthError):
    """A new password that the policy refuses (too common, based on the username …) → 422."""
    status = 422


class EmailNotVerified(AuthForbidden):
    """Right password, but the link from the registration email wasn't clicked yet → 403.
    Carries the address (safe: the password matched) so the page can offer «send again»."""

    def __init__(self, message: str, email: str):
        super().__init__(message)
        self.email = email


class AuthService:
    def __init__(self, repo: AuthRepository, mailer: Callable[[Mail], object] | None = None,
                 ip: str | None = None, user_agent: str | None = None):
        self.repo = repo
        self.ip, self.user_agent = ip, user_agent  # stored with each login session
        self.mailer = mailer or email_sender.send  # the router passes one that sends in the background

    # ---------- register / login
    def register(self, username: str, email: str, password: str, ip: str = "unknown") -> User:
        """Saves the user and emails the verification link (login waits for it, see settings)."""
        email = email.lower()
        if register_limiter.blocked(f"ip:{ip}"):
            raise TooManyAttempts("too many new accounts, try again later")
        self._check_password(password, username, email)
        if self.repo.taken(username, email):
            raise AuthConflict("username or email already taken")
        register_limiter.fail(f"ip:{ip}")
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
        pair, ip_key, login_key = f"pair:{login.lower()}|{ip}", f"ip:{ip}", f"login:{login.lower()}"
        loose = settings.login_max_failures * LOOSE
        if login_limiter.blocked(pair) or login_limiter.blocked(ip_key, login_key, limit=loose):
            audit.event("login_locked", login=login[:64], ip=ip)
            raise TooManyAttempts("too many attempts, try again later")
        user = self.repo.get_by_email(login.lower()) if "@" in login else self.repo.get_by_username(login)
        if user is None:
            security.burn_password_check(password)
            ok = False
        else:
            ok = security.verify_password(password, user.password_hash)
        if not ok:
            login_limiter.fail(pair, ip_key, login_key)
            audit.event("login_failed", login=login[:64], ip=ip, known=user is not None)
            raise AuthError(INVALID_LOGIN)
        if not user.is_active:
            raise AuthForbidden("account is disabled")
        login_limiter.clear(pair)
        if security.password_needs_rehash(user.password_hash):  # bcrypt → Argon2id, silently
            user.password_hash = security.hash_password(password)
            self.repo.commit()
        if user.email_verified_at is None and settings.require_email_verification:
            raise EmailNotVerified(EMAIL_NOT_VERIFIED, user.email)  # after the password check: no hint for strangers
        if user.totp_enabled:
            return {"requires_2fa": True, "temp_token": security.create_2fa_token(user)}
        audit.event("login", user_id=user.id, ip=ip, method="password")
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
        audit.event("login", user_id=user.id, ip=self.ip, method="google")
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
        if user is None or not user.totp_enabled or payload.get("ver", user.token_version) != user.token_version:
            raise AuthError(EXPIRED_TEMP)
        if not user.is_active:
            raise AuthForbidden("account is disabled")
        user_key, ip_key = f"user:{user.id}", f"ip:{ip}"
        if login_limiter.blocked(user_key) or login_limiter.blocked(ip_key, limit=settings.login_max_failures * LOOSE):
            audit.event("twofa_locked", user_id=user.id, ip=ip)
            raise TooManyAttempts("too many attempts, try again later")
        if not self._second_factor_ok(user, code):
            login_limiter.fail(user_key, ip_key)
            audit.event("twofa_failed", user_id=user.id, ip=ip)
            raise AuthError(INVALID_CODE)
        login_limiter.clear(user_key)
        audit.event("login", user_id=user.id, ip=ip, method="password+2fa")
        return self._tokens(user)

    def refresh(self, refresh_token: str) -> dict:
        """Rotation: the token is spent and a new one (same session family) comes back with the access
        token. A spent token used again after the grace period means someone else has a copy → the whole
        session is revoked (both the thief and the owner must log in again)."""
        payload = self._decode(refresh_token, security.REFRESH, INVALID_REFRESH)
        user = self.repo.get_user(int(payload["sub"]))
        if user is None or payload.get("ver") != user.token_version:
            raise AuthError(INVALID_REFRESH)
        if not user.is_active:
            raise AuthForbidden("account is disabled")
        row = self.repo.get_refresh(_hash(str(payload.get("jti") or "")))
        now = datetime.now()
        if row is None or row.user_id != user.id or row.revoked_at is not None or row.expires_at < now:
            raise AuthError(INVALID_REFRESH)
        access = {"access_token": security.create_access_token(user), "token_type": "bearer"}
        if row.used_at is not None:
            if now - row.used_at <= REFRESH_REUSE_GRACE:
                return access  # parallel requests of one browser page: the first one already rotated
            self.repo.revoke_family(row.family)
            self.repo.commit()
            audit.event("refresh_token_reuse", user_id=user.id, ip=self.ip)
            raise AuthError(INVALID_REFRESH)
        row.used_at = now
        new = self._tokens(user, family=row.family)
        return access | {"refresh_token": new["refresh_token"]}

    def logout(self, refresh_token: str | None) -> None:
        """This device only: its session family is revoked on the server, so a copied refresh cookie
        stops working too."""
        if not refresh_token:
            return
        try:
            payload = security.decode_jwt(refresh_token)
        except jwt.PyJWTError:
            return
        row = self.repo.get_refresh(_hash(str(payload.get("jti") or "")))
        if row is not None:
            self.repo.revoke_family(row.family)
            self.repo.commit()

    # ---------- logged-in actions
    def change_password(self, user: User, old_password: str, new_password: str, code: str | None) -> None:
        key = self._guard(user)
        if not security.verify_password(old_password, user.password_hash):
            login_limiter.fail(key)
            raise AuthError("wrong password")
        if user.totp_enabled and not (code and self._second_factor_ok(user, code)):
            login_limiter.fail(key)
            raise AuthError(INVALID_CODE)
        self._check_password(new_password, user.username, user.email)
        user.password_hash = security.hash_password(new_password)
        user.token_version += 1
        self.repo.commit()
        audit.event("password_changed", user_id=user.id, ip=self.ip)

    def logout_all(self, user: User) -> None:
        user.token_version += 1
        self.repo.revoke_all_refresh(user.id)
        self.repo.commit()
        audit.event("logout_all", user_id=user.id, ip=self.ip)

    def setup_2fa(self, user: User) -> dict:
        if user.totp_enabled:
            raise AuthBadRequest("2FA is already enabled")
        secret = pyotp.random_base32()
        user.totp_secret = security.encrypt_secret(secret)
        user.totp_last_used_step = None
        self.repo.commit()
        url = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=settings.totp_issuer)
        png = io.BytesIO()
        qrcode.make(url, image_factory=PyPNGImage).save(png)
        return {"qr_png_base64": base64.b64encode(png.getvalue()).decode(), "secret": secret, "otpauth_url": url}

    def confirm_2fa(self, user: User, code: str) -> list[str]:
        if user.totp_enabled:
            raise AuthBadRequest("2FA is already enabled")
        if not user.totp_secret:
            raise AuthBadRequest("call /auth/2fa/setup first")
        key = self._guard(user)
        if not security.verify_totp(user, code.strip()):
            login_limiter.fail(key)
            raise AuthError(INVALID_CODE)
        user.totp_enabled = True
        audit.event("twofa_enabled", user_id=user.id, ip=self.ip)
        codes = [security.new_backup_code() for _ in range(BACKUP_CODES_COUNT)]
        self.repo.replace_backup_codes(user.id, [security.hash_backup_code(c) for c in codes])
        self.repo.commit()
        return codes  # shown once; only hashes are stored

    def disable_2fa(self, user: User, password: str, code: str) -> None:
        if not user.totp_enabled:
            raise AuthBadRequest("2FA is not enabled")
        key = self._guard(user)
        password_ok = security.verify_password(password, user.password_hash)
        if not (password_ok and self._second_factor_ok(user, code)):
            login_limiter.fail(key)
            raise AuthError("invalid password or code")
        user.totp_secret = None
        user.totp_enabled = False
        user.totp_last_used_step = None
        self.repo.delete_backup_codes(user.id)
        user.token_version += 1
        self.repo.commit()
        audit.event("twofa_disabled", user_id=user.id, ip=self.ip)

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
        self._check_password(new_password, user.username, user.email)
        user.password_hash = security.hash_password(new_password)
        user.token_version += 1
        if user.email_verified_at is None:
            user.email_verified_at = datetime.now()
        self.repo.commit()
        login_limiter.clear(f"login:{user.username.lower()}", f"login:{user.email}", f"user:{user.id}")
        # the strict per-place lock ("pair:<login>|<ip>") too, or the owner stays locked out after the reset
        login_limiter.clear_prefix(f"pair:{user.username.lower()}|", f"pair:{user.email}|")
        audit.event("password_reset", user_id=user.id, ip=self.ip)
        return user

    def issue_tokens(self, user: User) -> dict:
        """Fresh access + refresh pair (web: after register, password change, 2FA disable)."""
        return self._tokens(user)

    # ---------- helpers
    @staticmethod
    def _check_password(password: str, *context: str) -> None:
        if problem := security.password_problem(password, *context):
            raise AuthUnprocessable(problem)

    @staticmethod
    def _guard(user: User) -> str:
        """A logged-in action that checks a password or a 2FA code: same failure budget as the login, so
        a stolen session can't be used to brute-force the code or the password."""
        key = f"user:{user.id}"
        if login_limiter.blocked(key):
            raise TooManyAttempts("too many attempts, try again later")
        return key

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

    def _tokens(self, user: User, family: str | None = None) -> dict:
        """A new login session (or the next token of `family`): the refresh token's jti is stored."""
        jti = secrets.token_urlsafe(24)
        self.repo.delete_expired_refresh(user.id)
        self.repo.add_refresh(RefreshToken(
            user_id=user.id, family=family or secrets.token_hex(16), jti_hash=_hash(jti),
            expires_at=datetime.now() + timedelta(days=settings.refresh_token_expire_days),
            ip=(self.ip or None) and self.ip[:45], user_agent=(self.user_agent or None) and self.user_agent[:255]))
        self.repo.commit()
        return {"access_token": security.create_access_token(user),
                "refresh_token": security.create_refresh_token(user, jti), "token_type": "bearer"}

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
            wanted = (security.hash_backup_code(code), security.legacy_backup_hash(code))
            match = next((c for c in self.repo.unused_backup_codes(user.id)
                          if any(secrets.compare_digest(c.code_hash, w) for w in wanted)), None)
            if match is not None:
                self.repo.mark_used(match)
            ok = match is not None
        if ok:
            self.repo.commit()
        return ok


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
