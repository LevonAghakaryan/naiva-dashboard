"""Billing: plans, subscriptions, payments, payment_events (db/migrations/2026-12-11_billing.sql)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, DateTime, Enum, ForeignKey, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.types import BigIntFK, BigIntPK, TinyUInt
from core.database import Base

SUBSCRIPTION_STATUSES = ("active", "past_due", "canceled", "expired")
PAYMENT_KINDS = ("initial", "renewal", "card_change")
PAYMENT_STATUSES = ("pending", "paid", "failed", "canceled", "refunded")


class Plan(Base):
    __tablename__ = "plans"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    price_amd: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    period_months: Mapped[int] = mapped_column(TinyUInt, default=1, server_default="1")
    sort_order: Mapped[int] = mapped_column(TinyUInt, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")


class Subscription(Base):
    """One per user. Access lasts until current_period_end; the monthly charge uses card_holder_id."""

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigIntFK, ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    plan_code: Mapped[str] = mapped_column(String(16), ForeignKey("plans.code"))
    status: Mapped[str] = mapped_column(Enum(*SUBSCRIPTION_STATUSES, name="subscription_status"))
    current_period_start: Mapped[datetime] = mapped_column(DateTime)
    current_period_end: Mapped[datetime] = mapped_column(DateTime)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    card_holder_id: Mapped[str | None] = mapped_column(String(64))
    card_mask: Mapped[str | None] = mapped_column(String(32))
    # The first payment where the user agreed to monthly charges (its consent_* columns = the evidence).
    consent_payment_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("payments.id", ondelete="SET NULL",
                                                                                use_alter=True))
    failed_attempts: Mapped[int] = mapped_column(TinyUInt, default=0, server_default="0")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("provider", "provider_order_id", name="uq_payments_order"),
        UniqueConstraint("provider", "provider_payment_id", name="uq_payments_provider_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    # Kept 3 years (bank terms 3.9): deleting the user sets user_id NULL, user_email still says who paid.
    user_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("users.id", ondelete="SET NULL"), index=True)
    user_email: Mapped[str | None] = mapped_column(String(255))
    subscription_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("subscriptions.id", ondelete="SET NULL"))
    plan_code: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(Enum(*PAYMENT_KINDS, name="payment_kind"))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3), default="AMD", server_default="AMD")
    status: Mapped[str] = mapped_column(Enum(*PAYMENT_STATUSES, name="payment_status"), default="pending",
                                        server_default="pending")
    provider: Mapped[str] = mapped_column(String(20))
    provider_order_id: Mapped[int | None] = mapped_column(BigIntFK)
    provider_payment_id: Mapped[str | None] = mapped_column(String(64))
    card_holder_id: Mapped[str | None] = mapped_column(String(64))
    card_mask: Mapped[str | None] = mapped_column(String(32))
    # Consent to monthly charges (bank terms 3.12.3): set on the first payment, exactly the text shown.
    consent_at: Mapped[datetime | None] = mapped_column(DateTime)
    consent_ip: Mapped[str | None] = mapped_column(String(45))
    consent_text: Mapped[str | None] = mapped_column(String(500))
    error: Mapped[str | None] = mapped_column(String(255))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class PaymentEvent(Base):
    """Audit log; the unique event_key makes each step happen once (idempotency)."""

    __tablename__ = "payment_events"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    payment_id: Mapped[int | None] = mapped_column(BigIntFK, ForeignKey("payments.id", ondelete="SET NULL"),
                                                   index=True)
    event_key: Mapped[str] = mapped_column(String(191), unique=True)
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
