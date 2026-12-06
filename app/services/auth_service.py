"""Registration, login (username or email), JWT refresh and TOTP 2FA. Flow: README «Auth»."""
from __future__ import annotations

import base64
import io

import jwt
import pyotp
import qrcode

from app.models import User
from app.repositories.auth_repository import AuthRepository
from core import security
from core.config import settings
from core.rate_limit import FailureLimiter

INVALID_LOGIN = "invalid login or password"
EXPIRED_TEMP = "expired, login again"
INVALID_CODE = "invalid code"
BACKUP_CODES_COUNT = 10

# One limiter for the whole process: keys are "login:<value>", "user:<id>" and "ip:<address>".
login_limiter = FailureLimiter(settings.login_max_failures, settings.login_failure_window_minutes * 60)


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


class AuthService:
    def __init__(self, repo: AuthRepository):
        self.repo = repo

    # ---------- register / login
    def register(self, username: str, email: str, password: str) -> User:
        email = email.lower()
        if self.repo.taken(username, email):
            raise AuthConflict("username or email already taken")
        user = User(username=username, email=email, name=username,
                    password_hash=security.hash_password(password))
        self.repo.add_user(user)
        self.repo.commit()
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
        if user.totp_enabled:
            return {"requires_2fa": True, "temp_token": security.create_2fa_token(user)}
        return self._tokens(user)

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

    def issue_tokens(self, user: User) -> dict:
        """Fresh access + refresh pair (web: after register, password change, 2FA disable)."""
        return self._tokens(user)

    # ---------- helpers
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
