"""Crypto helpers: Fernet for secrets stored in the DB, bcrypt passwords, RS256 JWT, TOTP 2FA.

Never log or return what goes through here (passwords, hashes, secrets, tokens).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import bcrypt
import jwt
import pyotp
from cryptography.fernet import Fernet

from core.config import settings

if TYPE_CHECKING:
    from app.models import User

# ---------- Fernet (Instagram tokens) ----------


def _fernet() -> Fernet:
    if not settings.encryption_key:
        raise RuntimeError("ENCRYPTION_KEY is not set in .env")
    return Fernet(settings.encryption_key.encode())


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


# ---------- passwords (bcrypt) ----------

BCRYPT_ROUNDS = 12  # tests lower it for speed
PASSWORD_MAX_BYTES = 72  # bcrypt ignores everything after 72 bytes


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:  # not a bcrypt hash (e.g. "!no-login-yet" of Instagram-created users)
        return False


@lru_cache
def _dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(16))


def burn_password_check(password: str) -> None:
    """Same bcrypt cost as a real check, so an unknown login takes as long as a wrong password."""
    verify_password(password, _dummy_hash())


# ---------- JWT (RS256: private key signs, public key verifies) ----------

ACCESS, REFRESH, TWO_FA = "access", "refresh", "2fa"


@lru_cache
def _read_key(path: Path) -> str:
    try:
        return Path(path).read_text()
    except FileNotFoundError:
        raise RuntimeError(f"JWT key not found: {path} (README «Auth» → generate keys)") from None


def encode_jwt(payload: dict[str, Any], expire: timedelta) -> str:
    now = datetime.now(timezone.utc)
    claims = payload | {"iat": now, "exp": now + expire}
    return jwt.encode(claims, _read_key(settings.auth_private_key_path), algorithm=settings.auth_algorithm)


def decode_jwt(token: str) -> dict[str, Any]:
    """Raises jwt.PyJWTError on a bad signature, a malformed token or an expired one."""
    return jwt.decode(token, _read_key(settings.auth_public_key_path), algorithms=[settings.auth_algorithm],
                      options={"require": ["exp", "iat", "sub", "type"]})


def create_access_token(user: User) -> str:
    return encode_jwt({"sub": str(user.id), "type": ACCESS, "role": user.role},
                      timedelta(minutes=settings.access_token_expire_minutes))


def create_refresh_token(user: User) -> str:
    return encode_jwt({"sub": str(user.id), "type": REFRESH, "ver": user.token_version},
                      timedelta(days=settings.refresh_token_expire_days))


def create_2fa_token(user: User) -> str:
    return encode_jwt({"sub": str(user.id), "type": TWO_FA},
                      timedelta(minutes=settings.two_fa_token_expire_minutes))


# ---------- TOTP secrets (own Fernet key) ----------


def _totp_fernet() -> Fernet:
    if not settings.totp_encryption_key:
        raise RuntimeError("TOTP_ENCRYPTION_KEY is not set in .env")
    return Fernet(settings.totp_encryption_key.encode())


def encrypt_secret(secret: str) -> str:
    return _totp_fernet().encrypt(secret.encode()).decode()


def decrypt_secret(token: str) -> str:
    return _totp_fernet().decrypt(token.encode()).decode()


def _clock() -> float:  # tests replace it to control TOTP time
    return time.time()


def verify_totp(user: User, code: str) -> bool:
    """Accepts the current 30 s step ±1. A step already used (or older) is refused, so a code
    seen once can't be replayed. On success saves the step on `user`; the caller commits."""
    if not user.totp_secret or not code.isdigit() or len(code) != 6:
        return False
    totp = pyotp.TOTP(decrypt_secret(user.totp_secret))
    now_step = int(_clock() // totp.interval)
    for step in (now_step - 1, now_step, now_step + 1):
        if hmac.compare_digest(totp.generate_otp(step), code):
            if user.totp_last_used_step is not None and step <= user.totp_last_used_step:
                return False
            user.totp_last_used_step = step
            return True
    return False


# ---------- backup codes ----------
# Random 40-bit codes, so a fast SHA-256 is enough (no brute force on high-entropy values) and
# checking up to 10 of them on login stays instant.

_BACKUP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


def new_backup_code() -> str:
    raw = "".join(secrets.choice(_BACKUP_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_backup_code(code: str) -> str:
    return code.replace("-", "").replace(" ", "").upper()


def hash_backup_code(code: str) -> str:
    return hashlib.sha256(normalize_backup_code(code).encode()).hexdigest()
