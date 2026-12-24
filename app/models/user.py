from __future__ import annotations

import secrets
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Enum, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.types import BigIntPK
from core.database import Base

if TYPE_CHECKING:
    from app.models.ig_account import IgAccount

USER_PLANS = ("free", "start", "pro", "business")
USER_ROLES = ("user", "moderator", "admin")


def _auto_username() -> str:
    """For users created without registration (Instagram connect, demo seed): unique, no "@"."""
    return f"user_{secrets.token_hex(6)}"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True, default=_auto_username)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)  # always lowercase
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime)  # None = can't log in yet
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True)  # None = Google not linked
    password_hash: Mapped[str] = mapped_column(String(255))  # NO_PASSWORD = Google-only, can't log in with a password
    name: Mapped[str] = mapped_column(String(120))
    plan: Mapped[str] = mapped_column(Enum(*USER_PLANS, name="user_plan"), default="free", server_default="free")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Yerevan", server_default="Asia/Yerevan")
    # Auth (README «Auth»)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    role: Mapped[str] = mapped_column(Enum(*USER_ROLES, name="user_role"), default="user", server_default="user")
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # +1 = log out everywhere
    totp_secret: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted, never plain
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    totp_last_used_step: Mapped[int | None] = mapped_column(Integer)  # blocks replaying the same code
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    ig_accounts: Mapped[list[IgAccount]] = relationship(back_populates="user", cascade="all, delete-orphan")

    @property
    def has_password(self) -> bool:
        """False for Google-only / Instagram-created users ("!…" placeholders: no password ever matches)."""
        return bool(self.password_hash) and not self.password_hash.startswith("!")

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email!r}>"
