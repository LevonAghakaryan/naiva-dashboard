from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from core.security import PASSWORD_MAX_BYTES


def _password_bytes(v: str) -> str:
    if len(v.encode()) > PASSWORD_MAX_BYTES:
        raise ValueError(f"password must be at most {PASSWORD_MAX_BYTES} bytes")
    return v


class RegisterIn(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_]{3,32}$")  # no "@": login tells email from username by it
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    _pw = field_validator("password")(_password_bytes)


class UserOut(BaseModel):
    id: int
    username: str
    email: str


class MeOut(UserOut):
    role: str
    totp_enabled: bool


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"


class TwoFactorRequired(BaseModel):
    requires_2fa: Literal[True] = True
    temp_token: str


class AccessToken(BaseModel):
    """refresh_token: the next one (rotation) — keep it, the one you sent is spent. Missing only when the
    same token was just rotated by a parallel request (keep the newest you have)."""
    access_token: str
    refresh_token: str | None = None
    token_type: Literal["bearer"] = "bearer"


class Login2faIn(BaseModel):
    temp_token: str
    code: str = Field(min_length=6, max_length=20, description="6-digit TOTP code or a backup code")


class RefreshIn(BaseModel):
    refresh_token: str


class PasswordChangeIn(BaseModel):
    old_password: str = Field(max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    code: str | None = Field(default=None, description="required when 2FA is enabled")

    _pw = field_validator("new_password")(_password_bytes)


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class TwoFaDisableIn(BaseModel):
    password: str = Field(max_length=128)
    code: str = Field(min_length=6, max_length=20)


class TwoFaSetupOut(BaseModel):
    qr_png_base64: str
    secret: str
    otpauth_url: str


class BackupCodesOut(BaseModel):
    totp_enabled: bool
    backup_codes: list[str]


class OkOut(BaseModel):
    ok: bool = True


# ---------- email links
class EmailIn(BaseModel):
    email: EmailStr


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class PasswordResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=8, max_length=128)

    _pw = field_validator("new_password")(_password_bytes)


class RegisterOut(UserOut):
    email_verified: bool  # False → a link was emailed, login waits for it


# ---------- web pages (cookies instead of tokens in the body)
class WebLoginIn(BaseModel):
    login: str = Field(min_length=1, max_length=255, description="username or email")
    password: str = Field(min_length=1, max_length=128)


class WebLogin2faIn(BaseModel):
    temp_token: str | None = None  # None: «Sign in with Google» left it in the cr_2fa cookie
    code: str = Field(min_length=6, max_length=20)


class WebLoginOut(BaseModel):
    """ok → cookies are set; requires_2fa → send temp_token + code to /auth/web/login/2fa."""
    ok: bool
    requires_2fa: bool = False
    temp_token: str | None = None
