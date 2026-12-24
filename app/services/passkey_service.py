"""Passkeys (WebAuthn): sign in with the phone's / laptop's fingerprint, face or PIN.

Phishing-resistant (a passkey only works on this domain) and two factors in one (the device + the person's
biometrics/PIN, user verification required), so a passkey login skips the password and the 2FA code.

The challenge travels in a short-lived signed cookie (a JWT, 5 minutes), so nothing is stored for it.
Adding a passkey needs the password (or the 2FA code for Google-only accounts): someone with a stolen session
must not be able to plant their own key and keep access forever.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import jwt
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import bytes_to_base64url, base64url_to_bytes
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.models import Passkey, User
from app.repositories.auth_repository import AuthRepository
from app.services.auth_service import (
    AuthBadRequest,
    AuthError,
    AuthForbidden,
    AuthService,
    TooManyAttempts,
    login_limiter,
)
from core import audit, security
from core.rate_limit import make_limiter
from core.config import settings

CHALLENGE_TYPE = "webauthn"
CHALLENGE_TTL = timedelta(minutes=5)
MAX_PASSKEYS = 10
used_challenges = make_limiter("webauthn_used", 1, CHALLENGE_TTL.total_seconds() + 60)
INVALID_PASSKEY = "passkey not accepted"
NEEDS_SECOND_CHECK = "set a password or turn on 2FA before adding a passkey"


def rp_id() -> str:
    return (urlsplit(settings.public_base_url).hostname or "localhost").lower()


def expected_origin() -> str:
    return settings.public_origin


def _challenge_token(challenge: bytes, purpose: str, user_id: int = 0) -> str:
    return security.encode_jwt({"sub": str(user_id), "type": CHALLENGE_TYPE, "purpose": purpose,
                                "challenge": bytes_to_base64url(challenge)}, CHALLENGE_TTL)


def _read_challenge(token: str | None, purpose: str, user_id: int = 0) -> bytes:
    try:
        payload = security.decode_jwt(token or "")
    except jwt.PyJWTError:
        raise AuthBadRequest("passkey request expired, try again") from None
    if payload.get("type") != CHALLENGE_TYPE or payload.get("purpose") != purpose or payload["sub"] != str(user_id):
        raise AuthBadRequest("passkey request expired, try again")
    # one use per challenge: a captured answer + cookie can't be replayed inside the 5 minutes
    if used_challenges.blocked(payload["challenge"]):
        raise AuthBadRequest("passkey request expired, try again")
    used_challenges.fail(payload["challenge"])
    return base64url_to_bytes(payload["challenge"])


def _transports(raw: str | None) -> list[AuthenticatorTransport]:
    out = []
    for t in (raw or "").split(","):
        try:
            out.append(AuthenticatorTransport(t))
        except ValueError:
            continue
    return out


class PasskeyService:
    def __init__(self, repo: AuthRepository, auth: AuthService):
        self.repo = repo
        self.auth = auth

    # ---------- list / delete
    def list(self, user: User) -> list[Passkey]:
        return self.repo.passkeys(user.id)

    def delete(self, user: User, passkey_id: int) -> None:
        pk = self.repo.get_passkey(user.id, passkey_id)
        if pk is None:
            raise AuthBadRequest("passkey not found")
        self.repo.delete(pk)
        self.repo.commit()
        audit.event("passkey_removed", user_id=user.id, ip=self.auth.ip)

    # ---------- registration (logged in)
    def _reauthenticate(self, user: User, password: str | None, code: str | None) -> None:
        key = f"user:{user.id}"
        if login_limiter.blocked(key):
            raise TooManyAttempts("too many attempts, try again later")
        if user.has_password:
            ok = bool(password) and security.verify_password(password, user.password_hash)
        elif user.totp_enabled:
            ok = bool(code) and self.auth._second_factor_ok(user, code)
        else:
            # Google-only without 2FA: nothing to re-check, so a stolen session could plant a key → first set
            # a password («forgot password» link) or turn on 2FA
            raise AuthBadRequest(NEEDS_SECOND_CHECK)
        if not ok:
            login_limiter.fail(key)
            raise AuthError("wrong password")

    def registration_options(self, user: User, password: str | None, code: str | None) -> tuple[dict, str]:
        """(options for navigator.credentials.create, challenge cookie value)."""
        self._reauthenticate(user, password, code)
        existing = self.repo.passkeys(user.id)
        if len(existing) >= MAX_PASSKEYS:
            raise AuthBadRequest(f"at most {MAX_PASSKEYS} passkeys")
        options = generate_registration_options(
            rp_id=rp_id(), rp_name=settings.app_name, user_name=user.email,
            user_id=f"creatorly-user-{user.id}".encode(), user_display_name=user.name or user.username,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
            exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(p.credential_id),
                                                               transports=_transports(p.transports)) for p in existing],
        )
        return json.loads(options_to_json(options)), _challenge_token(options.challenge, "register", user.id)

    def register(self, user: User, credential: dict, name: str, challenge_cookie: str | None) -> Passkey:
        challenge = _read_challenge(challenge_cookie, "register", user.id)
        try:
            verified = verify_registration_response(
                credential=credential, expected_challenge=challenge, expected_rp_id=rp_id(),
                expected_origin=expected_origin(), require_user_verification=True)
        except (InvalidRegistrationResponse, ValueError, KeyError, TypeError) as e:
            audit.event("passkey_register_failed", user_id=user.id, ip=self.auth.ip, reason=str(e)[:120])
            raise AuthBadRequest(INVALID_PASSKEY) from None
        cred_id = bytes_to_base64url(verified.credential_id)
        if self.repo.passkey_by_credential(cred_id) is not None:
            raise AuthBadRequest("this passkey is already added")
        transports = credential.get("response", {}).get("transports") or []
        pk = Passkey(user_id=user.id, credential_id=cred_id, public_key=verified.credential_public_key,
                     sign_count=verified.sign_count, name=(name.strip() or "Passkey")[:64],
                     transports=",".join(str(t) for t in transports if isinstance(t, str))[:255] or None)
        self.repo.add_passkey(pk)
        self.repo.commit()
        audit.event("passkey_added", user_id=user.id, ip=self.auth.ip)
        return pk

    # ---------- login (anonymous)
    def login_options(self) -> tuple[dict, str]:
        options = generate_authentication_options(rp_id=rp_id(), user_verification=UserVerificationRequirement.REQUIRED)
        return json.loads(options_to_json(options)), _challenge_token(options.challenge, "login")

    def login(self, credential: dict, challenge_cookie: str | None) -> dict:
        ip = self.auth.ip or "unknown"
        ip_key = f"ip:{ip}"
        if login_limiter.blocked(ip_key, limit=settings.login_max_failures * 4):
            raise TooManyAttempts("too many attempts, try again later")
        challenge = _read_challenge(challenge_cookie, "login")
        pk = self.repo.passkey_by_credential(str(credential.get("id") or credential.get("rawId") or ""))
        if pk is None:
            login_limiter.fail(ip_key)
            raise AuthError(INVALID_PASSKEY)
        try:
            verified = verify_authentication_response(
                credential=credential, expected_challenge=challenge, expected_rp_id=rp_id(),
                expected_origin=expected_origin(), credential_public_key=pk.public_key,
                credential_current_sign_count=pk.sign_count, require_user_verification=True)
        except (InvalidAuthenticationResponse, ValueError, KeyError, TypeError) as e:
            login_limiter.fail(ip_key)
            # a counter that went backwards = a cloned key: logged as a warning
            name = "passkey_sign_count" if "sign count" in str(e).lower() else "passkey_login_failed"
            audit.event(name, user_id=pk.user_id, ip=ip, reason=str(e)[:120])
            raise AuthError(INVALID_PASSKEY) from None
        user = self.repo.get_user(pk.user_id)
        if user is None or not user.is_active:
            raise AuthForbidden("account is disabled")
        pk.sign_count = verified.new_sign_count
        pk.last_used_at = datetime.now()
        self.repo.commit()
        audit.event("login", user_id=user.id, ip=ip, method="passkey")
        return self.auth.issue_tokens(user)
