"""Billing: plans, the first payment on the bank's page, monthly charges from the saved card,
cancel / resume, refunds. The bank is behind PaymentProvider (app/integrations/payments).

Rules that keep money safe:
- the price comes from the plans table, never from the browser;
- a payment counts as paid only after we asked the bank ourselves (GetPaymentDetails) and its order id,
  amount and currency match ours — the browser's return URL proves nothing;
- every step that changes access goes through a unique payment_events key, so a double click, the
  return page and the background worker at the same time can't activate or charge twice.
"""
from __future__ import annotations

import calendar
import logging
import secrets
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from app.integrations.payments.base import PaymentDetails, PaymentProvider, PaymentProviderError
from app.models import Payment, Plan, Subscription, User
from app.repositories.billing_repository import BillingRepository
from app.schemas.billing import BillingPageOut, CheckoutOut, PaymentOut, PlanOut, SubscriptionOut

log = logging.getLogger(__name__)

FREE = "free"
PENDING_CHECK_AFTER = timedelta(minutes=2)  # the worker asks the bank about unfinished payments after this …
PENDING_GIVE_UP_AFTER = timedelta(hours=1)  # … and calls them abandoned after this


class BillingInvalid(Exception):
    pass


class BillingNotFound(Exception):
    pass


class BillingUnavailable(Exception):
    pass


class BillingProviderFailed(Exception):
    pass


def consent_text(plan: Plan) -> str:
    """Shown next to the checkbox before paying and stored with the payment, word for word."""
    price = f"{int(plan.price_amd):,}"
    every = "ամեն ամիս" if plan.period_months == 1 else f"ամեն {plan.period_months} ամիսը մեկ"
    return (f"Համաձայն եմ, որ «{plan.name}» փաթեթի համար {every} իմ քարտից ավտոմատ կգանձվի {price} ֏, "
            "մինչև ես չեղարկեմ բաժանորդագրությունը։ Չեղարկել կարող եմ ցանկացած պահի «Փաթեթ» էջից։")


def add_months(dt: datetime, months: int) -> datetime:
    """Jan 31 + 1 month = Feb 28/29 (the day is clamped to the month's length)."""
    month0 = dt.month - 1 + months
    year, month = dt.year + month0 // 12, month0 % 12 + 1
    return dt.replace(year=year, month=month, day=min(dt.day, calendar.monthrange(year, month)[1]))


class BillingService:
    def __init__(self, repo: BillingRepository, provider: PaymentProvider | None, *, public_base_url: str,
                 order_id_start: int = 0, retry_days: int = 1, max_attempts: int = 3,
                 mode: str | None = None, clock: Callable[[], datetime] = datetime.now):
        self.repo = repo
        self.provider = provider
        self.public_base_url = public_base_url.rstrip("/")
        self.order_id_start = order_id_start
        self.retry_days = retry_days
        self.max_attempts = max_attempts
        self.mode = mode
        self.clock = clock

    @property
    def back_url(self) -> str:
        return f"{self.public_base_url}/billing/return"

    def _provider(self) -> PaymentProvider:
        if self.provider is None:
            raise BillingUnavailable("Վճարումները դեռ միացված չեն")
        return self.provider

    def _now(self) -> datetime:
        return self.clock().replace(microsecond=0)

    # ---------- page ----------
    def page(self, user: User) -> BillingPageOut:
        plans = self.repo.plans()
        names = {p.code: p.name for p in plans}
        sub = self.repo.subscription_for_user(user.id)
        return BillingPageOut(
            current_plan=user.plan,
            plans=[PlanOut(code=p.code, name=p.name, price_amd=float(p.price_amd), period_months=p.period_months,
                           is_current=user.plan == p.code, consent_text=consent_text(p)) for p in plans],
            subscription=SubscriptionOut(
                plan_code=sub.plan_code, plan_name=names.get(sub.plan_code, sub.plan_code), status=sub.status,
                current_period_end=sub.current_period_end, cancel_at_period_end=sub.cancel_at_period_end,
                card_mask=sub.card_mask, failed_attempts=sub.failed_attempts, next_retry_at=sub.next_retry_at,
            ) if sub else None,
            payments=[PaymentOut(
                id=p.id, plan_name=names.get(p.plan_code, p.plan_code), kind=p.kind, amount=float(p.amount),
                currency=p.currency, status=p.status, card_mask=p.card_mask, error=p.error,
                created_at=p.created_at, paid_at=p.paid_at,
            ) for p in self.repo.payments_for_user(user.id)],
            available=self.provider is not None,
            mode=self.mode,
        )

    # ---------- buying ----------
    def checkout(self, user: User, plan_code: str, *, accept_recurring: bool, ip: str | None = None) -> CheckoutOut:
        provider = self._provider()
        plan = self.repo.plan(plan_code)
        if plan is None or not plan.is_active:
            raise BillingInvalid("Այդպիսի փաթեթ չկա")
        if not accept_recurring:  # bank terms 3.12.3: no recurring charge without the cardholder's consent
            raise BillingInvalid("Նշիր, որ համաձայն ես ամսական ավտոմատ գանձմանը")
        sub = self.repo.subscription_for_user(user.id)
        if sub and sub.status in ("active", "past_due") and sub.plan_code == plan.code:
            if sub.cancel_at_period_end:
                raise BillingInvalid("Այս փաթեթը դեռ ակտիվ է. սեղմիր «Վերականգնել», որ չանջատվի")
            raise BillingInvalid("Այս փաթեթն արդեն ակտիվ է")

        payment = Payment(user_id=user.id, user_email=user.email, plan_code=plan.code, kind="initial",
                          amount=plan.price_amd, currency="AMD", status="pending", provider=provider.name,
                          card_holder_id=f"cr{user.id}-{secrets.token_hex(8)}",  # the bank saves the card under it
                          consent_at=self._now(), consent_ip=(ip or None) and ip[:45],
                          consent_text=consent_text(plan))
        self.repo.add(payment)
        self.repo.flush()
        payment.provider_order_id = self.order_id_start + payment.id
        self.repo.commit()  # recorded before the bank is called: nothing is lost if the call dies halfway

        try:
            init = provider.init_payment(order_id=payment.provider_order_id, amount=plan.price_amd,
                                         description=self._description(plan), back_url=self.back_url,
                                         card_holder_id=payment.card_holder_id)
        except PaymentProviderError as exc:
            log.warning("checkout: payment %s init failed: %s", payment.id, exc)
            payment.status, payment.error = "failed", str(exc)[:255]
            self.repo.commit()
            raise BillingProviderFailed("Բանկը հիմա չի պատասխանում։ Փորձիր մի քանի րոպեից։") from None
        payment.provider_payment_id = init.payment_id
        self.repo.log_event(f"init:{payment.id}", "init", payment.id, {"plan": plan.code})
        self.repo.commit()
        return CheckoutOut(redirect_url=init.redirect_url)

    def handle_return(self, order_id: int | None) -> str:
        """The bank sent the browser back. Its parameters are only a hint: we ask the bank ourselves."""
        provider = self._provider()
        payment = self.repo.payment_by_order(provider.name, order_id) if order_id is not None else None
        if payment is None:
            return "unknown"
        try:
            return self.sync_payment(payment)
        except PaymentProviderError as exc:
            log.warning("return: payment %s check failed: %s", payment.id, exc)
            return "pending"  # the worker will ask again

    def sync_payment(self, payment: Payment) -> str:
        """Ask the bank about a pending payment and apply the answer. Returns the payment's status."""
        if payment.status != "pending" or not payment.provider_payment_id:
            return payment.status
        provider = self._provider()
        details = provider.get_payment_details(payment.provider_payment_id)
        self._apply(payment, details)
        self.repo.commit()
        return payment.status

    def _apply(self, payment: Payment, details: PaymentDetails) -> None:
        provider = self._provider()
        if details.status in ("paid", "approved"):
            if not self._matches(payment, details):
                log.error("payment %s: bank answer doesn't match (order %s, %s %s)", payment.id,
                          details.order_id, details.amount, details.currency)
                payment.status, payment.error = "failed", "Գումարը կամ պատվերը չի համընկնում"
                self.repo.log_event(f"mismatch:{payment.id}", "mismatch", payment.id, {
                    "order_id": details.order_id, "amount": str(details.amount), "currency": details.currency})
                return
            if details.status == "approved":  # two-stage terminal: the money is held, take it
                provider.confirm_payment(details.payment_id, payment.amount)
                details = provider.get_payment_details(details.payment_id)
                if details.status != "paid":
                    return
            self._mark_paid(payment, details)
        elif details.status in ("failed", "canceled"):
            payment.status = details.status
            payment.error = (details.message or "Մերժված է")[:255]
            self.repo.log_event(f"{details.status}:{payment.id}", details.status, payment.id)
        elif details.status == "refunded":
            payment.status, payment.refunded_at = "refunded", self._now()

    @staticmethod
    def _matches(payment: Payment, details: PaymentDetails) -> bool:
        return (details.order_id == payment.provider_order_id and details.amount == payment.amount
                and details.currency == payment.currency)

    def _mark_paid(self, payment: Payment, details: PaymentDetails) -> None:
        if not self.repo.claim_event(f"paid:{payment.id}", "paid", payment.id, {"card": details.card_mask}):
            return  # another request did it already
        now = self._now()
        payment.status, payment.paid_at, payment.error = "paid", now, None
        payment.card_mask = details.card_mask or payment.card_mask
        user = self.repo.user(payment.user_id)
        sub = self.repo.subscription_for_user(payment.user_id)
        plan = self.repo.plan(payment.plan_code)
        months = plan.period_months if plan else 1

        if payment.kind == "initial":
            old_card = sub.card_holder_id if sub else None
            if sub is None:
                sub = Subscription(user_id=payment.user_id, plan_code=payment.plan_code, status="active",
                                   current_period_start=now, current_period_end=now)
                self.repo.add(sub)
            # New purchase (or another plan): a fresh period from today. No proration yet.
            sub.plan_code, sub.status = payment.plan_code, "active"
            sub.current_period_start, sub.current_period_end = now, add_months(now, months)
            sub.cancel_at_period_end, sub.failed_attempts, sub.next_retry_at = False, 0, None
            sub.card_holder_id = details.card_holder_id or payment.card_holder_id
            sub.card_mask = payment.card_mask
            sub.consent_payment_id = payment.id  # the evidence for every monthly charge after this one
            self.repo.flush()
            payment.subscription_id = sub.id
            if old_card and old_card != sub.card_holder_id:
                self._forget_card(old_card)
        else:
            start = sub.current_period_end
            if add_months(start, months) <= now:  # was off for a long time: don't sell days in the past
                start = now
            sub.current_period_start, sub.current_period_end = start, add_months(start, months)
            sub.status, sub.failed_attempts, sub.next_retry_at = "active", 0, None
            if payment.card_mask:
                sub.card_mask = payment.card_mask
        if user is not None:
            user.plan = sub.plan_code

    def _forget_card(self, card_holder_id: str) -> None:
        try:
            self._provider().deactivate_binding(card_holder_id)
        except PaymentProviderError as exc:  # not critical: we simply never charge it again
            log.warning("deactivate binding failed: %s", exc)

    @staticmethod
    def _description(plan: Plan) -> str:
        return f"Creatorly {plan.name}, {plan.period_months} month"

    # ---------- cancel / resume ----------
    def cancel(self, user: User) -> None:
        sub = self.repo.subscription_for_user(user.id)
        if sub is None or sub.status not in ("active", "past_due"):
            raise BillingInvalid("Ակտիվ բաժանորդագրություն չկա")
        if sub.status == "past_due":  # unpaid already: stop now
            sub.status = "canceled"
            user.plan = FREE
        else:  # paid until current_period_end: keep it till then, no more charges
            sub.cancel_at_period_end = True
        self.repo.log_event(f"cancel:{sub.id}:{uuid.uuid4().hex}", "cancel", None, {"user": user.id})
        self.repo.commit()

    def resume(self, user: User) -> None:
        sub = self.repo.subscription_for_user(user.id)
        if (sub is None or sub.status != "active" or not sub.cancel_at_period_end
                or sub.current_period_end <= self._now()):
            raise BillingInvalid("Վերականգնելու բան չկա")
        sub.cancel_at_period_end = False
        self.repo.log_event(f"resume:{sub.id}:{uuid.uuid4().hex}", "resume", None, {"user": user.id})
        self.repo.commit()

    # ---------- refunds (admin) ----------
    def refund(self, payment_id: int) -> None:
        payment = self.repo.payment(payment_id)
        if payment is None:
            raise BillingNotFound("Վճարումը չի գտնվել")
        if payment.status != "paid" or not payment.provider_payment_id:
            raise BillingInvalid("Վերադարձնել կարելի է միայն վճարված վճարումը")
        try:
            self._provider().refund(payment.provider_payment_id, payment.amount)
        except PaymentProviderError as exc:
            raise BillingProviderFailed(f"Բանկը չընդունեց վերադարձը. {exc}") from None
        payment.status, payment.refunded_at = "refunded", self._now()
        sub = self.repo.subscription_for_user(payment.user_id)
        if sub and sub.id == payment.subscription_id and sub.status in ("active", "past_due"):
            sub.status = "expired"
            if (user := self.repo.user(payment.user_id)) is not None:
                user.plan = FREE
        self.repo.log_event(f"refund:{payment.id}", "refund", payment.id)
        self.repo.commit()

    # ---------- background (billing worker / scripts/billing_tick.py) ----------
    def tick(self) -> dict:
        now = self._now()
        counts = {"checked": 0, "renewed": 0, "renew_failed": 0, "ended": 0}
        if self.provider is None:
            return counts

        for payment in self.repo.pending_initial_payments(now - PENDING_CHECK_AFTER):
            try:
                self.sync_payment(payment)
            except PaymentProviderError as exc:
                log.warning("tick: payment %s check failed: %s", payment.id, exc)
                self.repo.rollback()
                continue
            counts["checked"] += 1
            if payment.status == "pending" and payment.created_at and payment.created_at <= now - PENDING_GIVE_UP_AFTER:
                payment.status, payment.error = "canceled", "Վճարումը չավարտվեց"
                self.repo.commit()

        for sub in self.repo.ended_cancellations(now):
            sub.status = "canceled"
            if (user := self.repo.user(sub.user_id)) is not None and user.plan == sub.plan_code:
                user.plan = FREE
            if sub.card_holder_id:
                self._forget_card(sub.card_holder_id)
            self.repo.commit()
            counts["ended"] += 1

        for sub in self.repo.due_renewals(now):
            result = self.renew(sub)
            if result == "paid":
                counts["renewed"] += 1
            elif result == "failed":
                counts["renew_failed"] += 1
        return counts

    def renew(self, sub: Subscription) -> str:
        """Monthly charge from the saved card. Returns paid / failed / skipped."""
        provider = self._provider()
        now = self._now()
        plan = self.repo.plan(sub.plan_code)
        attempt = sub.failed_attempts + 1
        key = f"renew:{sub.id}:{sub.current_period_end:%Y%m%d%H%M%S}:{attempt}"
        if not self.repo.claim_event(key, "renewal"):
            return "skipped"  # this attempt was made already (another process)
        if plan is None or not sub.card_holder_id:
            self._renewal_failed(sub, now)
            self.repo.commit()
            return "failed"

        user = self.repo.user(sub.user_id)
        payment = Payment(user_id=sub.user_id, user_email=user.email if user else None, subscription_id=sub.id,
                          plan_code=plan.code, kind="renewal",
                          amount=plan.price_amd, currency="AMD", status="pending", provider=provider.name,
                          card_holder_id=sub.card_holder_id, card_mask=sub.card_mask)
        self.repo.add(payment)
        self.repo.flush()
        payment.provider_order_id = self.order_id_start + payment.id
        self.repo.commit()

        try:
            details = provider.make_binding_payment(order_id=payment.provider_order_id, amount=plan.price_amd,
                                                    description=self._description(plan), back_url=self.back_url,
                                                    card_holder_id=sub.card_holder_id)
            payment.provider_payment_id = details.payment_id
            self._apply(payment, details)
        except PaymentProviderError as exc:
            # TODO(bank docs): on a timeout the bank may still have charged; check by OrderID (GetPaymentId)
            # before the retry once the real API is confirmed.
            log.warning("renewal of subscription %s failed: %s", sub.id, exc)
            payment.status, payment.error = "failed", str(exc)[:255]

        if payment.status == "paid":
            self.repo.commit()
            return "paid"
        if payment.status == "pending":
            payment.status, payment.error = "failed", payment.error or "Բանկը չհաստատեց"
        self._renewal_failed(sub, now)
        self.repo.commit()
        return "failed"

    def _renewal_failed(self, sub: Subscription, now: datetime) -> None:
        sub.failed_attempts += 1
        if sub.failed_attempts >= self.max_attempts:
            sub.status, sub.next_retry_at = "expired", None
            if (user := self.repo.user(sub.user_id)) is not None:
                user.plan = FREE
        else:  # grace: the plan stays on while we retry
            sub.status, sub.next_retry_at = "past_due", now + timedelta(days=self.retry_days)
