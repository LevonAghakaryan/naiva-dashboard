"""Billing: plans, the first payment on the bank's page, monthly charges from the saved card,
cancel / resume, card change, refunds. The bank is behind PaymentProvider (app/integrations/payments).

Rules that keep money safe:
- the price comes from the plans table, never from the browser;
- a payment counts as paid only after we asked the bank ourselves (GetPaymentDetails) and its order id,
  amount and currency match ours — the browser's return URL proves nothing;
- every step that changes access goes through a unique payment_events key, so a double click, the
  return page and the background worker at the same time can't activate or charge twice;
- a monthly charge with no clear answer (timeout) stays pending, and nothing new is charged until the
  bank has told us what happened to it (_resolve_renewal).
Emails (receipt, reminder before a charge, failed charge, cancellation, card change) are queued and sent
only after the DB commit, so nobody gets a receipt for something that was rolled back.
"""
from __future__ import annotations

import calendar
import logging
import secrets
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.integrations.email_sender import Mail
from app.integrations.payments.base import (
    PaymentDetails, PaymentOutcomeUnknown, PaymentProvider, PaymentProviderError,
)
from app.models import Payment, Plan, Subscription, User
from app.plan_features import features
from app.repositories.billing_repository import BillingRepository
from app.schemas.billing import BillingPageOut, CheckoutOut, PaymentOut, PlanOut, SubscriptionOut
from app.services import billing_emails

log = logging.getLogger(__name__)

FREE = "free"
PENDING_CHECK_AFTER = timedelta(minutes=2)  # the worker asks the bank about unfinished payments after this …
PENDING_GIVE_UP_AFTER = timedelta(hours=1)  # … and calls them abandoned after this
RENEWAL_GIVE_UP_AFTER = timedelta(hours=24)  # a monthly charge the bank still calls «started» after this = not charged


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
            "մինչև ես չեղարկեմ բաժանորդագրությունը։ Չեղարկել կարող եմ ցանկացած պահի «Փաթեթ» էջից։ "
            "Ծանոթացել եմ Ծառայության պայմաններին և Վերադարձի կանոններին։")


def card_consent_text(plan: Plan, check_amount: int) -> str:
    """The same consent for a new card (card change): the monthly amount + the refunded check charge."""
    price = f"{int(plan.price_amd):,}"
    return (f"Համաձայն եմ, որ «{plan.name}» փաթեթի ավտոմատ գանձումները ({price} ֏) այսուհետ կատարվեն այս նոր "
            f"քարտից, մինչև ես չեղարկեմ բաժանորդագրությունը։ Քարտը ստուգելու համար կգանձվի {check_amount} ֏, "
            "որն անմիջապես կվերադարձվի։")


def add_months(dt: datetime, months: int) -> datetime:
    """Jan 31 + 1 month = Feb 28/29 (the day is clamped to the month's length)."""
    month0 = dt.month - 1 + months
    year, month = dt.year + month0 // 12, month0 % 12 + 1
    return dt.replace(year=year, month=month, day=min(dt.day, calendar.monthrange(year, month)[1]))


class BillingService:
    def __init__(self, repo: BillingRepository, provider: PaymentProvider | None, *, public_base_url: str,
                 order_id_start: int = 0, retry_days: int = 1, max_attempts: int = 3, reminder_days: int = 3,
                 card_check_amount: int = 10, mode: str | None = None,
                 mailer: Callable[[Mail], Any] | None = None, clock: Callable[[], datetime] = datetime.now):
        self.repo = repo
        self.provider = provider
        self.public_base_url = public_base_url.rstrip("/")
        self.order_id_start = order_id_start
        self.retry_days = retry_days
        self.max_attempts = max_attempts
        self.reminder_days = reminder_days
        self.card_check_amount = card_check_amount
        self.mode = mode
        self.mailer = mailer
        self.clock = clock
        self._outbox: list[Mail] = []

    @property
    def back_url(self) -> str:
        return f"{self.public_base_url}/billing/return"

    def _provider(self) -> PaymentProvider:
        if self.provider is None:
            raise BillingUnavailable("Վճարումները դեռ միացված չեն")
        return self.provider

    def _now(self) -> datetime:
        return self.clock().replace(microsecond=0)

    # ---------- commit + emails ----------
    def _queue(self, mail: Mail | None) -> None:
        if mail is not None and self.mailer is not None:
            self._outbox.append(mail)

    def _user_mail(self, user_id: int | None, build: Callable[[User], Mail]) -> None:
        if self.mailer is None:
            return
        user = self.repo.user(user_id) if user_id is not None else None
        if user is not None and user.email:
            self._queue(build(user))

    def _commit(self) -> None:
        self.repo.commit()
        outbox, self._outbox = self._outbox, []
        for mail in outbox:
            try:
                self.mailer(mail)
            except Exception:  # noqa: BLE001 — an email must never break billing
                log.exception("billing email failed")

    def _rollback(self) -> None:
        self.repo.rollback()
        self._outbox = []

    # ---------- page ----------
    def page(self, user: User) -> BillingPageOut:
        plans = self.repo.plans()
        names = {p.code: p.name for p in plans}
        plan_by_code = {p.code: p for p in plans}
        sub = self.repo.subscription_for_user(user.id)
        sub_plan = plan_by_code.get(sub.plan_code) if sub else None
        return BillingPageOut(
            current_plan=user.plan,
            plans=[PlanOut(code=p.code, name=p.name, price_amd=float(p.price_amd), period_months=p.period_months,
                           is_current=user.plan == p.code, consent_text=consent_text(p),
                           features=features(p.code)) for p in plans],
            subscription=SubscriptionOut(
                plan_code=sub.plan_code, plan_name=names.get(sub.plan_code, sub.plan_code), status=sub.status,
                current_period_end=sub.current_period_end, cancel_at_period_end=sub.cancel_at_period_end,
                card_mask=sub.card_mask, failed_attempts=sub.failed_attempts, next_retry_at=sub.next_retry_at,
                card_consent_text=card_consent_text(sub_plan, self.card_check_amount) if sub_plan else None,
            ) if sub else None,
            payments=[PaymentOut(
                id=p.id, plan_name=names.get(p.plan_code, p.plan_code), kind=p.kind, amount=float(p.amount),
                currency=p.currency, status=p.status, card_mask=p.card_mask, error=p.error,
                created_at=p.created_at, paid_at=p.paid_at,
            ) for p in self.repo.payments_for_user(user.id)],
            available=self.provider is not None,
            mode=self.mode,
            card_check_amount=self.card_check_amount,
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
        return self._start(provider, payment, self._description(plan), {"plan": plan.code})

    def start_card_change(self, user: User, *, accept_recurring: bool, ip: str | None = None) -> CheckoutOut:
        """New card for the monthly charges: a small check payment on the bank's page saves the new card
        (binding) and is refunded right away. The plan and its dates don't change."""
        provider = self._provider()
        sub = self.repo.subscription_for_user(user.id)
        if sub is None or sub.status not in ("active", "past_due") or sub.cancel_at_period_end:
            raise BillingInvalid("Քարտը կարելի է փոխել միայն ակտիվ բաժանորդագրության համար")
        plan = self.repo.plan(sub.plan_code)
        if plan is None:
            raise BillingInvalid("Այդպիսի փաթեթ չկա")
        if not accept_recurring:
            raise BillingInvalid("Նշիր, որ համաձայն ես ավտոմատ գանձմանը նոր քարտից")

        payment = Payment(user_id=user.id, user_email=user.email, subscription_id=sub.id, plan_code=sub.plan_code,
                          kind="card_change", amount=Decimal(self.card_check_amount), currency="AMD",
                          status="pending", provider=provider.name,
                          card_holder_id=f"cr{user.id}-{secrets.token_hex(8)}",
                          consent_at=self._now(), consent_ip=(ip or None) and ip[:45],
                          consent_text=card_consent_text(plan, self.card_check_amount))
        return self._start(provider, payment, "Creatorly card check (refunded)", {"card_change": True})

    def _start(self, provider: PaymentProvider, payment: Payment, description: str, info: dict) -> CheckoutOut:
        self.repo.add(payment)
        self.repo.flush()
        payment.provider_order_id = self.order_id_start + payment.id
        self._commit()  # recorded before the bank is called: nothing is lost if the call dies halfway

        try:
            init = provider.init_payment(order_id=payment.provider_order_id, amount=payment.amount,
                                         description=description, back_url=self.back_url,
                                         card_holder_id=payment.card_holder_id)
        except PaymentProviderError as exc:
            log.warning("payment %s init failed: %s", payment.id, exc)
            payment.status, payment.error = "failed", str(exc)[:255]
            self._commit()
            raise BillingProviderFailed("Բանկը հիմա չի պատասխանում։ Փորձիր մի քանի րոպեից։") from None
        payment.provider_payment_id = init.payment_id
        self.repo.log_event(f"init:{payment.id}", "init", payment.id, info)
        self._commit()
        return CheckoutOut(redirect_url=init.redirect_url)

    def handle_return(self, order_id: int | None) -> str:
        """The bank sent the browser back. Its parameters are only a hint: we ask the bank ourselves."""
        provider = self._provider()
        payment = self.repo.payment_by_order(provider.name, order_id) if order_id is not None else None
        if payment is None:
            return "unknown"
        try:
            status = self.sync_payment(payment)
        except PaymentProviderError as exc:
            log.warning("return: payment %s check failed: %s", payment.id, exc)
            return "pending"  # the worker will ask again
        if payment.kind == "card_change" and payment.paid_at is not None and status in ("paid", "refunded"):
            return "card"  # the check charge went through (and was refunded): the new card is saved
        return status

    def sync_payment(self, payment: Payment) -> str:
        """Ask the bank about a pending payment and apply the answer. Returns the payment's status."""
        if payment.status != "pending" or not payment.provider_payment_id or payment.kind == "renewal":
            return payment.status  # monthly charges are settled only by the worker (_resolve_renewal)
        provider = self._provider()
        details = provider.get_payment_details(payment.provider_payment_id)
        self._apply(payment, details)
        self._commit()
        return payment.status

    def _apply(self, payment: Payment, details: PaymentDetails) -> None:
        provider = self._provider()
        if details.status in ("paid", "approved"):
            if not self._matches(payment, details):
                payment.error = "Գումարը կամ պատվերը չի համընկնում"
                if payment.kind != "renewal":  # a renewal stays pending: money was taken, don't charge again
                    payment.status = "failed"
                if self.repo.claim_event(f"mismatch:{payment.id}", "mismatch", payment.id, {
                        "order_id": details.order_id, "amount": str(details.amount), "currency": details.currency}):
                    log.error("payment %s: bank answer doesn't match (order %s, %s %s)", payment.id,
                              details.order_id, details.amount, details.currency)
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

        if payment.kind == "card_change":
            self._card_changed(payment, sub, details, now)
            return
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
        elif sub is None:  # the account was deleted while the answer was unknown
            log.error("renewal payment %s was charged but has no subscription: refund it", payment.id)
            return
        else:
            if sub.status not in ("active", "past_due"):  # canceled meanwhile: give the paid month, then stop
                sub.cancel_at_period_end = True
            start = sub.current_period_end
            if add_months(start, months) <= now:  # was off for a long time: don't sell days in the past
                start = now
            sub.current_period_start, sub.current_period_end = start, add_months(start, months)
            sub.status, sub.failed_attempts, sub.next_retry_at = "active", 0, None
            if payment.card_mask:
                sub.card_mask = payment.card_mask
        if user is not None:
            user.plan = sub.plan_code
            if user.email and self.mailer is not None:
                self._queue(billing_emails.receipt(
                    user.email, user.name, plan=plan.name if plan else payment.plan_code, amount=payment.amount,
                    card_mask=payment.card_mask, paid_at=now, period_end=sub.current_period_end,
                    renewal=payment.kind == "renewal", payment_id=payment.id))

    def _card_changed(self, payment: Payment, sub: Subscription | None, details: PaymentDetails,
                      now: datetime) -> None:
        """The check payment went through: the new card replaces the old one and the check amount goes back."""
        if sub is None or sub.status not in ("active", "past_due"):
            log.warning("card change %s: no active subscription any more, only refunding", payment.id)
        else:
            old_card = sub.card_holder_id
            sub.card_holder_id = details.card_holder_id or payment.card_holder_id
            sub.card_mask = payment.card_mask
            sub.consent_payment_id = payment.id
            payment.subscription_id = sub.id
            if sub.status == "past_due":
                sub.next_retry_at = now  # unpaid month: the worker tries the new card on its next round
            if old_card and old_card != sub.card_holder_id:
                self._forget_card(old_card)
        refunded = False
        try:
            self._provider().refund(payment.provider_payment_id, payment.amount)
            payment.status, payment.refunded_at, refunded = "refunded", now, True
        except PaymentProviderError as exc:  # the card is saved anyway; the admin refunds by hand
            log.error("card change %s: refund of the check amount failed: %s", payment.id, exc)
            payment.error = "Ստուգման գումարը դեռ չի վերադարձվել"
        self.repo.log_event(f"card_change:{payment.id}", "card_change", payment.id, {"refunded": refunded})
        self._user_mail(payment.user_id, lambda u: billing_emails.card_changed(
            u.email, u.name, card_mask=payment.card_mask, check_amount=payment.amount, refunded=refunded))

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
        plan = self.repo.plan(sub.plan_code)
        plan_name = plan.name if plan else sub.plan_code
        if sub.status == "past_due":  # unpaid already: stop now
            sub.status = "canceled"
            user.plan = FREE
            until = None
        else:  # paid until current_period_end: keep it till then, no more charges
            sub.cancel_at_period_end = True
            until = sub.current_period_end
        self.repo.log_event(f"cancel:{sub.id}:{uuid.uuid4().hex}", "cancel", None, {"user": user.id})
        if user.email and self.mailer is not None:
            self._queue(billing_emails.canceled(user.email, user.name, plan=plan_name, until=until))
        self._commit()

    def resume(self, user: User) -> None:
        sub = self.repo.subscription_for_user(user.id)
        if (sub is None or sub.status != "active" or not sub.cancel_at_period_end
                or sub.current_period_end <= self._now()):
            raise BillingInvalid("Վերականգնելու բան չկա")
        sub.cancel_at_period_end = False
        self.repo.log_event(f"resume:{sub.id}:{uuid.uuid4().hex}", "resume", None, {"user": user.id})
        self._commit()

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
        payment.error = None
        sub = self.repo.subscription_for_user(payment.user_id)
        if (payment.kind != "card_change" and sub and sub.id == payment.subscription_id
                and sub.status in ("active", "past_due")):
            sub.status = "expired"
            if (user := self.repo.user(payment.user_id)) is not None:
                user.plan = FREE
        self.repo.log_event(f"refund:{payment.id}", "refund", payment.id)
        self._commit()

    # ---------- background (billing worker / scripts/billing_tick.py) ----------
    def tick(self) -> dict:
        now = self._now()
        counts = {"checked": 0, "renewed": 0, "renew_failed": 0, "waiting": 0, "ended": 0, "reminded": 0}
        outcome = {"paid": "renewed", "failed": "renew_failed", "waiting": "waiting"}
        if self.provider is None:
            return counts

        for payment in self.repo.pending_initial_payments(now - PENDING_CHECK_AFTER):
            try:
                self.sync_payment(payment)
            except PaymentProviderError as exc:
                log.warning("tick: payment %s check failed: %s", payment.id, exc)
                self._rollback()
                continue
            counts["checked"] += 1
            if payment.status == "pending" and payment.created_at and payment.created_at <= now - PENDING_GIVE_UP_AFTER:
                payment.status, payment.error = "canceled", "Վճարումը չավարտվեց"
                self._commit()

        for payment in self.repo.pending_renewals(now - PENDING_CHECK_AFTER):  # before any new charge
            counts[outcome[self._resolve_renewal(payment)]] += 1

        for sub in self.repo.ended_cancellations(now):
            sub.status = "canceled"
            if (user := self.repo.user(sub.user_id)) is not None and user.plan == sub.plan_code:
                user.plan = FREE
            if sub.card_holder_id:
                self._forget_card(sub.card_holder_id)
            self._commit()
            counts["ended"] += 1

        for sub in self.repo.upcoming_renewals(now, now + timedelta(days=self.reminder_days)):
            if self._remind(sub):
                counts["reminded"] += 1

        for sub in self.repo.due_renewals(now):
            if self.repo.has_pending_renewal(sub.id):
                continue  # counted above (or just being charged by another process)
            result = self.renew(sub)
            if result in outcome:
                counts[outcome[result]] += 1
        return counts

    def _remind(self, sub: Subscription) -> bool:
        """One email per period, reminder_days before the automatic charge: no surprise charges."""
        key = f"remind:{sub.id}:{sub.current_period_end:%Y%m%d%H%M%S}"
        if not self.repo.claim_event(key, "reminder"):
            return False
        plan = self.repo.plan(sub.plan_code)
        if plan is not None:
            self._user_mail(sub.user_id, lambda u: billing_emails.renewal_reminder(
                u.email, u.name, plan=plan.name, amount=plan.price_amd, charge_at=sub.current_period_end,
                card_mask=sub.card_mask))
        self._commit()
        return True

    def renew(self, sub: Subscription) -> str:
        """Monthly charge from the saved card. Returns paid / failed / waiting (outcome unknown) / skipped."""
        provider = self._provider()
        if self.repo.has_pending_renewal(sub.id):
            return "skipped"  # never a second charge while the first one's outcome is unknown
        now = self._now()
        plan = self.repo.plan(sub.plan_code)
        attempt = sub.failed_attempts + 1
        key = f"renew:{sub.id}:{sub.current_period_end:%Y%m%d%H%M%S}:{attempt}"
        if not self.repo.claim_event(key, "renewal"):
            return "skipped"  # this attempt was made already (another process)
        if plan is None or not sub.card_holder_id:
            self._renewal_failed(sub, now, plan)
            self._commit()
            return "failed"

        user = self.repo.user(sub.user_id)
        payment = Payment(user_id=sub.user_id, user_email=user.email if user else None, subscription_id=sub.id,
                          plan_code=plan.code, kind="renewal",
                          amount=plan.price_amd, currency="AMD", status="pending", provider=provider.name,
                          card_holder_id=sub.card_holder_id, card_mask=sub.card_mask)
        self.repo.add(payment)
        self.repo.flush()
        payment.provider_order_id = self.order_id_start + payment.id
        self._commit()

        try:
            details = provider.make_binding_payment(order_id=payment.provider_order_id, amount=plan.price_amd,
                                                    description=self._description(plan), back_url=self.back_url,
                                                    card_holder_id=sub.card_holder_id)
            payment.provider_payment_id = details.payment_id
            self._apply(payment, details)
        except PaymentOutcomeUnknown as exc:  # maybe charged: stays pending, the worker asks the bank
            log.warning("renewal payment %s: outcome unknown: %s", payment.id, exc)
            payment.provider_payment_id = payment.provider_payment_id or exc.payment_id
        except PaymentProviderError as exc:
            log.warning("renewal of subscription %s failed: %s", sub.id, exc)
            payment.status, payment.error = "failed", str(exc)[:255]
        return self._finish_renewal(payment, now)

    def _resolve_renewal(self, payment: Payment) -> str:
        """Ask the bank what happened to a monthly charge we got no clear answer for. Never charges.
        Returns paid / failed / waiting (still unknown: ask again on the next round)."""
        provider, now = self._provider(), self._now()
        payment_id, overdue = payment.id, payment.created_at <= now - RENEWAL_GIVE_UP_AFTER
        try:
            if not payment.provider_payment_id:
                payment.provider_payment_id = provider.find_payment_id(payment.provider_order_id)
            if not payment.provider_payment_id:  # the request never reached the bank
                payment.status, payment.error = "failed", "Կապը բանկի հետ ընդհատվեց, գումար չի գանձվել"
            else:
                details = provider.get_payment_details(payment.provider_payment_id)
                self._apply(payment, details)
                if details.status == "pending" and overdue:
                    payment.status, payment.error = "failed", "Բանկը չհաստատեց"
        except PaymentProviderError as exc:
            log.warning("renewal payment %s: still unknown: %s", payment_id, exc)
            self._rollback()
        if payment.status == "pending" and overdue and self.repo.claim_event(
                f"renewal_stuck:{payment_id}", "renewal_stuck", payment_id):
            log.error("renewal payment %s: no clear answer from the bank for a day, check it by hand", payment_id)
        return self._finish_renewal(payment, now)

    def _finish_renewal(self, payment: Payment, now: datetime) -> str:
        if payment.status == "pending":
            self._commit()
            return "waiting"
        if payment.status == "paid":
            self._commit()
            return "paid"
        sub = self.repo.subscription_for_user(payment.user_id)
        # The user may have canceled or bought another plan while we were waiting: then nothing to retry.
        if (sub is not None and sub.status in ("active", "past_due") and not sub.cancel_at_period_end
                and sub.current_period_end <= now
                and self.repo.claim_event(f"renewal_failed:{payment.id}", "renewal_failed", payment.id)):
            self._renewal_failed(sub, now, self.repo.plan(payment.plan_code))
        self._commit()
        return "failed"

    def _renewal_failed(self, sub: Subscription, now: datetime, plan: Plan | None) -> None:
        sub.failed_attempts += 1
        if sub.failed_attempts >= self.max_attempts:
            sub.status, sub.next_retry_at = "expired", None
            if (user := self.repo.user(sub.user_id)) is not None:
                user.plan = FREE
        else:  # grace: the plan stays on while we retry
            sub.status, sub.next_retry_at = "past_due", now + timedelta(days=self.retry_days)
        if plan is not None:
            self._user_mail(sub.user_id, lambda u: billing_emails.payment_failed(
                u.email, u.name, plan=plan.name, amount=plan.price_amd, card_mask=sub.card_mask,
                next_retry=sub.next_retry_at))
