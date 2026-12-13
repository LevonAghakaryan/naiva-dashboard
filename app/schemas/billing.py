from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class PlanOut(BaseModel):
    code: str
    name: str
    price_amd: float
    period_months: int
    is_current: bool
    consent_text: str  # shown next to the checkbox before paying (and stored with the payment)
    features: list[str] = []


class SubscriptionOut(BaseModel):
    plan_code: str
    plan_name: str
    status: Literal["active", "past_due", "canceled", "expired"]
    current_period_end: datetime
    cancel_at_period_end: bool
    card_mask: str | None
    failed_attempts: int
    next_retry_at: datetime | None
    card_consent_text: str | None = None  # the checkbox text for «Փոխել քարտը»


class PaymentOut(BaseModel):
    id: int
    plan_name: str
    kind: Literal["initial", "renewal", "card_change"]
    amount: float
    currency: str
    status: Literal["pending", "paid", "failed", "canceled", "refunded"]
    card_mask: str | None
    error: str | None
    created_at: datetime | None
    paid_at: datetime | None


class BillingPageOut(BaseModel):
    current_plan: str  # users.plan: free / start / pro / business
    plans: list[PlanOut]
    subscription: SubscriptionOut | None
    payments: list[PaymentOut]
    available: bool  # false = the bank isn't set up: plans are shown, buying is off
    mode: Literal["fake", "test", "live"] | None
    card_check_amount: int = 10  # AMD charged and refunded right away when the card is changed


class CheckoutIn(BaseModel):
    plan_code: str = Field(min_length=1, max_length=16)  # only the code: the price is read on the server
    accept_recurring: bool = False  # the checkbox: consent to monthly charges (required)


class CardChangeIn(BaseModel):
    accept_recurring: bool = False


class CheckoutOut(BaseModel):
    redirect_url: str
