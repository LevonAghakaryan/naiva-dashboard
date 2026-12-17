"""Billing DB access only (no money logic here)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Payment, PaymentEvent, Plan, Subscription, User


class BillingRepository:
    def __init__(self, db: Session):
        self.db = db

    # ---------- plans ----------
    def plans(self) -> list[Plan]:
        return list(self.db.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order)))

    def plan(self, code: str) -> Plan | None:
        return self.db.get(Plan, code)

    # ---------- users / subscriptions ----------
    def user(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def subscription_for_user(self, user_id: int) -> Subscription | None:
        return self.db.scalar(select(Subscription).where(Subscription.user_id == user_id))

    def due_renewals(self, now: datetime) -> list[Subscription]:
        """Period over, not canceled, and (first try or the retry time has come)."""
        return list(self.db.scalars(select(Subscription).where(
            Subscription.status.in_(("active", "past_due")),
            Subscription.cancel_at_period_end.is_(False),
            Subscription.current_period_end <= now,
            (Subscription.next_retry_at.is_(None)) | (Subscription.next_retry_at <= now),
        ).order_by(Subscription.id)))

    def upcoming_renewals(self, now: datetime, until: datetime) -> list[Subscription]:
        """Active, will be charged automatically within (now, until]: for the reminder email."""
        return list(self.db.scalars(select(Subscription).where(
            Subscription.status == "active",
            Subscription.cancel_at_period_end.is_(False),
            Subscription.current_period_end > now,
            Subscription.current_period_end <= until,
        ).order_by(Subscription.id)))

    def ended_cancellations(self, now: datetime) -> list[Subscription]:
        return list(self.db.scalars(select(Subscription).where(
            Subscription.status.in_(("active", "past_due")),
            Subscription.cancel_at_period_end.is_(True),
            Subscription.current_period_end <= now,
        )))

    # ---------- payments ----------
    def payment(self, payment_id: int) -> Payment | None:
        return self.db.get(Payment, payment_id)

    def payment_by_order(self, provider: str, order_id: int) -> Payment | None:
        return self.db.scalar(select(Payment).where(Payment.provider == provider,
                                                    Payment.provider_order_id == order_id))

    def payments_for_user(self, user_id: int, limit: int = 30) -> list[Payment]:
        return list(self.db.scalars(select(Payment).where(Payment.user_id == user_id)
                                    .order_by(Payment.created_at.desc(), Payment.id.desc()).limit(limit)))

    def pending_initial_payments(self, created_before: datetime) -> list[Payment]:
        return list(self.db.scalars(select(Payment).where(
            Payment.status == "pending", Payment.kind.in_(("initial", "card_change")),
            Payment.created_at <= created_before,
        ).order_by(Payment.id)))

    def pending_renewals(self, created_before: datetime) -> list[Payment]:
        """Monthly charges whose outcome we don't know yet."""
        return list(self.db.scalars(select(Payment).where(
            Payment.status == "pending", Payment.kind == "renewal", Payment.created_at <= created_before,
        ).order_by(Payment.id)))

    def has_pending_renewal(self, subscription_id: int) -> bool:
        return self.db.scalar(select(Payment.id).where(
            Payment.subscription_id == subscription_id, Payment.status == "pending", Payment.kind == "renewal",
        ).limit(1)) is not None

    # ---------- events (idempotency) ----------
    def claim_event(self, key: str, type_: str, payment_id: int | None = None, payload: dict | None = None) -> bool:
        """Insert the event; False when the same key exists already (= this step was done before)."""
        try:
            with self.db.begin_nested():
                self.db.add(PaymentEvent(event_key=key[:191], type=type_, payment_id=payment_id, payload=payload))
        except IntegrityError:
            return False
        return True

    def log_event(self, key: str, type_: str, payment_id: int | None = None, payload: dict | None = None) -> None:
        self.claim_event(key, type_, payment_id, payload)

    # ---------- unit of work ----------
    def add(self, obj) -> None:
        self.db.add(obj)

    def flush(self) -> None:
        self.db.flush()

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()
