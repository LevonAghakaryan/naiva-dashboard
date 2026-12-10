from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.types import BigIntFK, BigIntPK
from core.database import Base

EMAIL_TOKEN_PURPOSES = ("verify", "reset")


class EmailToken(Base):
    """One-time link sent by email (verify the address / reset the password).
    Only the SHA-256 of the token is stored; used_at set = spent."""

    __tablename__ = "email_tokens"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(Enum(*EMAIL_TOKEN_PURPOSES, name="email_token_purpose"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
