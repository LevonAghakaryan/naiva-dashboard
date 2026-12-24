"""Crypto helpers: Fernet for secrets stored in the DB, Argon2id passwords (old bcrypt hashes still
verify and are upgraded on the next login), RS256 JWT with issuer/audience, TOTP 2FA.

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
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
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


# ---------- passwords (Argon2id; legacy bcrypt hashes verify and get upgraded) ----------
# OWASP Password Storage Cheat Sheet: Argon2id, at least m=19 MiB, t=2, p=1. We use 64 MiB, t=3.
ARGON2_TIME_COST = 3
ARGON2_MEMORY_KIB = 64 * 1024
ARGON2_PARALLELISM = 1
BCRYPT_ROUNDS = 12  # only used by tests that build legacy bcrypt hashes
PASSWORD_MAX_BYTES = 256  # a DoS guard; Argon2 has no 72-byte cut-off like bcrypt


@lru_cache
def _hasher(time_cost: int, memory_kib: int, parallelism: int) -> PasswordHasher:
    return PasswordHasher(time_cost=time_cost, memory_cost=memory_kib, parallelism=parallelism)


def _ph() -> PasswordHasher:
    """Reads the module values on each call, so tests can lower the cost."""
    return _hasher(ARGON2_TIME_COST, ARGON2_MEMORY_KIB, ARGON2_PARALLELISM)


def hash_password(password: str) -> str:
    return _ph().hash(password)


def _is_bcrypt(hashed: str) -> bool:
    return hashed.startswith(("$2a$", "$2b$", "$2y$"))


def legacy_bcrypt_hash(password: str) -> str:
    """How passwords were stored before 2026-12 (tests use it to check the upgrade path)."""
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def verify_password(password: str, hashed: str) -> bool:
    if not hashed or hashed.startswith("!"):
        # "!no-login-yet" / "!google-only": no password ever matches, but take as long as a real check,
        # so the answer time doesn't tell which accounts have no password
        burn_password_check(password)
        return False
    if _is_bcrypt(hashed):
        try:
            return bcrypt.checkpw(password.encode(), hashed.encode())
        except ValueError:  # more than 72 bytes, or a broken hash
            return False
    try:
        return _ph().verify(hashed, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        # also "!no-login-yet" / "!google-only": not a hash, so no password ever matches
        return False


def password_needs_rehash(hashed: str) -> bool:
    """True for bcrypt hashes and for Argon2 hashes made with weaker parameters than today's."""
    if not hashed or hashed.startswith("!"):
        return False
    if _is_bcrypt(hashed):
        return True
    try:
        return _ph().check_needs_rehash(hashed)
    except InvalidHashError:
        return False


@lru_cache
def _dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(16))


def burn_password_check(password: str) -> None:
    """Same hashing cost as a real check, so an unknown login takes as long as a wrong password."""
    verify_password(password, _dummy_hash())


# ---------- password policy (NIST SP 800-63B-4) ----------
# Length over composition rules, no forced rotation, a blocklist of common and context passwords.
PASSWORD_MIN_LENGTH = 8
_COMMON_PASSWORDS = frozenset("""
123456 1234567 12345678 123456789 1234567890 12345678910 0123456789 987654321 11111111 00000000 88888888
password password1 password12 password123 passw0rd p@ssw0rd p@ssword qwerty qwerty123 qwertyuiop qwerty12
1q2w3e4r 1q2w3e4r5t 1qaz2wsx zaq12wsx asdfghjk asdfghjkl zxcvbnm1 iloveyou iloveyou1 letmein1 welcome1
welcome123 admin123 administrator abc12345 abcd1234 aa123456 football baseball superman batman123 sunshine
princess dragon123 monkey123 starwars trustno1 whatever freedom1 master123 shadow123 michael1 jennifer
computer internet samsung1 google123 facebook instagram instagram1 creatorly creatorly1 changeme changeme1
default1 secret123 test1234 testtest qwer1234 1234qwer q1w2e3r4 a1b2c3d4 11223344 12341234 12121212
""".split())


def password_problem(password: str, *context: str | None) -> str | None:
    """None when the password is acceptable, else the reason in Armenian (the pages show it as is)."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Գաղտնաբառը պետք է լինի առնվազն {PASSWORD_MIN_LENGTH} նիշ։"
    if len(password.encode()) > PASSWORD_MAX_BYTES:
        return "Գաղտնաբառը շատ երկար է։"
    low = password.lower()
    if low in _COMMON_PASSWORDS or len(set(low)) < 3:
        return "Այս գաղտնաբառը շատ տարածված է և հեշտ է գուշակել։ Ընտրիր ուրիշը։"
    for value in context:
        v = (value or "").lower().split("@")[0]
        if len(v) >= 3 and v in low and len(low) - len(v) <= 4:
            return "Գաղտնաբառը չպետք է հիմնված լինի username-ի կամ email-ի վրա։"
    return None


# ---------- JWT (RS256: private key signs, public key verifies) ----------

ACCESS, REFRESH, TWO_FA = "access", "refresh", "2fa"
# Only asymmetric algorithms: a misconfigured AUTH_ALGORITHM=HS256 must never turn the public key into a secret.
ALLOWED_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "EdDSA"})


def _algorithm() -> str:
    if settings.auth_algorithm not in ALLOWED_ALGORITHMS:
        raise RuntimeError(f"AUTH_ALGORITHM must be one of {sorted(ALLOWED_ALGORITHMS)}")
    return settings.auth_algorithm


@lru_cache
def _read_key(path: Path) -> str:
    try:
        return Path(path).read_text()
    except FileNotFoundError:
        raise RuntimeError(f"JWT key not found: {path} (README «Auth» → generate keys)") from None


def encode_jwt(payload: dict[str, Any], expire: timedelta) -> str:
    now = datetime.now(timezone.utc)
    claims = {"jti": secrets.token_urlsafe(16)} | payload | {
        "iat": now, "nbf": now, "exp": now + expire, "iss": settings.jwt_issuer, "aud": settings.jwt_audience}
    return jwt.encode(claims, _read_key(settings.auth_private_key_path), algorithm=_algorithm())


def decode_jwt(token: str) -> dict[str, Any]:
    """Raises jwt.PyJWTError on a bad signature, a malformed or expired token, or one issued for another
    app (iss / aud). 30 s leeway for clock drift."""
    return jwt.decode(token, _read_key(settings.auth_public_key_path), algorithms=[_algorithm()],
                      audience=settings.jwt_audience, issuer=settings.jwt_issuer, leeway=30,
                      options={"require": ["exp", "iat", "nbf", "sub", "type", "iss", "aud"]})


def create_access_token(user: User) -> str:
    return encode_jwt({"sub": str(user.id), "type": ACCESS, "role": user.role, "ver": user.token_version},
                      timedelta(minutes=settings.access_token_expire_minutes))


def create_refresh_token(user: User, jti: str) -> str:
    """jti is stored (hashed) in refresh_tokens: rotation and reuse detection (auth_service.refresh)."""
    return encode_jwt({"sub": str(user.id), "type": REFRESH, "ver": user.token_version, "jti": jti},
                      timedelta(days=settings.refresh_token_expire_days))


def create_2fa_token(user: User) -> str:
    return encode_jwt({"sub": str(user.id), "type": TWO_FA, "ver": user.token_version},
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
# Random 40-bit codes, stored as HMAC-SHA256 keyed with a secret that is not in the DB (derived from the
# TOTP key): a leaked table alone can't be brute-forced offline. Old rows (plain SHA-256) still match.

_BACKUP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


def new_backup_code() -> str:
    raw = "".join(secrets.choice(_BACKUP_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_backup_code(code: str) -> str:
    return code.replace("-", "").replace(" ", "").upper()


def _backup_pepper() -> bytes:
    if not settings.totp_encryption_key:
        raise RuntimeError("TOTP_ENCRYPTION_KEY is not set in .env")
    return hashlib.sha256(b"creatorly-backup-codes:" + settings.totp_encryption_key.encode()).digest()


def hash_backup_code(code: str) -> str:
    return hmac.new(_backup_pepper(), normalize_backup_code(code).encode(), hashlib.sha256).hexdigest()


def legacy_backup_hash(code: str) -> str:
    """How codes were stored before 2026-12 (plain SHA-256): still accepted at login."""
    return hashlib.sha256(normalize_backup_code(code).encode()).hexdigest()
