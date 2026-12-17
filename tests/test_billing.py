"""Billing end to end against the fake Ameria (same JSON as the bank), SQLite, no network."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.dependencies import billing_service_for, get_db
from app.integrations import email_sender
from app.integrations.payments import AmeriaProvider, FAKE_CREDENTIALS, get_payment_provider
from app.integrations.payments import ameria
from app.integrations.payments.base import PaymentDetails, PaymentOutcomeUnknown, PaymentProviderError
from app.main import app
from app.models import Payment, PaymentEvent, Plan, Subscription, User
from app.routers import fake_ameria
from core.config import settings
from sqlalchemy import text
from tests.conftest import act_as

BASE = "http://testserver/dev/ameria"


@pytest.fixture
def env(db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ameria_fake", True)
    monkeypatch.setattr(settings, "ameria_username", "")
    monkeypatch.setattr(settings, "public_base_url", "http://testserver")
    monkeypatch.setattr(fake_ameria, "STORE_PATH", tmp_path / "fake_ameria.json")
    monkeypatch.setattr(settings, "email_backend", "memory")
    email_sender.outbox.clear()
    for code, name, price, order in (("start", "Start", 3000, 1), ("pro", "Pro", 6000, 2), ("business", "Business", 9000, 3)):
        db.add(Plan(code=code, name=name, price_amd=Decimal(price), period_months=1, sort_order=order))
    user = User(email="buyer@example.com", name="Գնորդ", password_hash="x")
    db.add(user)
    db.commit()

    client = TestClient(app, follow_redirects=False)

    def post(url, body):
        r = client.post(url, json=body)
        if r.status_code >= 400:  # the same as ameria._urllib_post
            raise PaymentOutcomeUnknown(f"bank answered HTTP {r.status_code}")
        return r.json()
    provider = AmeriaProvider(BASE, *FAKE_CREDENTIALS, post=post)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_payment_provider] = lambda: provider
    act_as(app, db, user)

    class Env:
        pass
    e = Env()
    e.db, e.client, e.user, e.provider = db, client, user, provider
    e.service = lambda clock=None: _service(db, provider, clock)
    yield e
    app.dependency_overrides.clear()


def _service(db, provider, clock):
    s = billing_service_for(db, provider)
    if clock:
        s.clock = clock
    return s


def _buy(env, plan="pro", outcome="ok", renew="ok"):
    """Checkout → the fake bank's page → a button → back to /billing/return. Returns the final redirect."""
    r = env.client.post("/api/billing/checkout", json={"plan_code": plan, "accept_recurring": True})
    assert r.status_code == 200, r.text
    url = urlparse(r.json()["redirect_url"])
    pay_id = parse_qs(url.query)["id"][0]
    assert env.client.get(f"{url.path}?{url.query}").status_code == 200
    back = env.client.post("/dev/ameria/Payments/Pay", data={"id": pay_id, "outcome": outcome, "renew": renew})
    assert back.status_code == 303 and "/billing/return?" in back.headers["location"]
    done = env.client.get(back.headers["location"])
    assert done.status_code == 303
    return done.headers["location"]


def test_successful_purchase_activates_plan(env):
    assert _buy(env, "pro") == "/billing?result=paid"
    env.db.refresh(env.user)
    sub = env.db.query(Subscription).one()
    pay = env.db.query(Payment).one()
    assert env.user.plan == "pro"
    assert sub.status == "active" and sub.plan_code == "pro" and sub.card_holder_id and sub.card_mask
    assert pay.status == "paid" and pay.amount == Decimal(6000) and pay.subscription_id == sub.id
    assert sub.current_period_end > datetime.now() + timedelta(days=27)

    page = env.client.get("/api/billing/page").json()
    assert page["current_plan"] == "pro" and page["mode"] == "fake"
    assert [p["price_amd"] for p in page["plans"]] == [3000, 6000, 9000]
    assert page["payments"][0]["status"] == "paid"


@pytest.mark.parametrize("outcome", ["funds", "3ds", "cancel"])
def test_declined_purchase_changes_nothing(env, outcome):
    assert _buy(env, "start", outcome=outcome) == "/billing?result=failed"
    env.db.refresh(env.user)
    assert env.user.plan == "free"
    assert env.db.query(Subscription).count() == 0
    assert env.db.query(Payment).one().status == "failed"


def test_price_comes_from_server_and_unknown_plan_refused(env):
    r = env.client.post("/api/billing/checkout", json={"plan_code": "pro", "amount": 1, "accept_recurring": True})
    assert r.status_code == 200
    assert env.db.query(Payment).one().amount == Decimal(6000)
    assert env.client.post("/api/billing/checkout", json={"plan_code": "vip", "accept_recurring": True}).status_code == 422


def test_return_page_twice_activates_once(env):
    location = _buy(env, "pro")
    assert location == "/billing?result=paid"
    pay = env.db.query(Payment).one()
    again = env.client.get(f"/billing/return?orderID={pay.provider_order_id}&resposneCode=00")
    assert again.headers["location"] == "/billing?result=paid"
    assert env.db.query(PaymentEvent).filter_by(event_key=f"paid:{pay.id}").count() == 1


def test_forged_return_without_payment_does_nothing(env):
    env.client.post("/api/billing/checkout", json={"plan_code": "business", "accept_recurring": True})  # never paid on the bank page
    pay = env.db.query(Payment).one()
    r = env.client.get(f"/billing/return?orderID={pay.provider_order_id}&resposneCode=00&paymentID=x")
    assert r.headers["location"] == "/billing?result=pending"
    env.db.refresh(env.user)
    assert env.user.plan == "free" and pay.status == "pending"


def test_amount_mismatch_is_refused(env, monkeypatch):
    env.client.post("/api/billing/checkout", json={"plan_code": "pro", "accept_recurring": True})
    pay = env.db.query(Payment).one()
    cheap = PaymentDetails(payment_id=pay.provider_payment_id, status="paid", order_id=pay.provider_order_id,
                           amount=Decimal(1), currency="AMD", card_mask="4083****7027")
    monkeypatch.setattr(env.provider, "get_payment_details", lambda pid: cheap)
    env.client.get(f"/billing/return?orderID={pay.provider_order_id}")
    env.db.refresh(env.user)
    assert pay.status == "failed" and env.user.plan == "free"


def test_already_active_plan_refused(env):
    _buy(env, "pro")
    r = env.client.post("/api/billing/checkout", json={"plan_code": "pro", "accept_recurring": True})
    assert r.status_code == 422


def test_monthly_renewal_from_saved_card(env):
    _buy(env, "pro")
    sub = env.db.query(Subscription).one()
    old_end = sub.current_period_end
    later = old_end + timedelta(minutes=5)
    counts = env.service(lambda: later).tick()
    assert counts["renewed"] == 1
    renewal = env.db.query(Payment).filter_by(kind="renewal").one()
    assert renewal.status == "paid" and renewal.amount == Decimal(6000)
    assert sub.status == "active" and sub.current_period_start == old_end and sub.current_period_end > old_end
    assert env.service(lambda: later).tick()["renewed"] == 0  # nothing due any more


def test_failed_renewals_retry_then_fall_back_to_free(env):
    _buy(env, "pro", renew="fail")
    sub = env.db.query(Subscription).one()
    now = sub.current_period_end + timedelta(minutes=1)
    for attempt in (1, 2):
        assert env.service(lambda: now).tick()["renew_failed"] == 1
        assert sub.status == "past_due" and sub.failed_attempts == attempt
        env.db.refresh(env.user)
        assert env.user.plan == "pro"  # grace while retrying
        assert env.service(lambda: now).tick()["renew_failed"] == 0  # not before next_retry_at
        now = sub.next_retry_at + timedelta(minutes=1)
    assert env.service(lambda: now).tick()["renew_failed"] == 1
    env.db.refresh(env.user)
    assert sub.status == "expired" and env.user.plan == "free"
    assert env.db.query(Payment).filter_by(kind="renewal", status="failed").count() == 3


def test_cancel_keeps_plan_until_period_end_then_resume(env):
    _buy(env, "start")
    sub = env.db.query(Subscription).one()
    assert env.client.post("/api/billing/cancel").status_code == 204
    assert sub.cancel_at_period_end and sub.status == "active"
    assert env.client.post("/api/billing/resume").status_code == 204
    assert not sub.cancel_at_period_end

    env.client.post("/api/billing/cancel")
    after = sub.current_period_end + timedelta(minutes=1)
    counts = env.service(lambda: after).tick()
    env.db.refresh(env.user)
    assert counts == {"checked": 0, "renewed": 0, "renew_failed": 0, "waiting": 0, "ended": 1, "reminded": 0}
    assert sub.status == "canceled" and env.user.plan == "free"
    assert env.db.query(Payment).filter_by(kind="renewal").count() == 0  # never charged again


def test_switching_plan_starts_new_period(env):
    _buy(env, "start")
    assert _buy(env, "business") == "/billing?result=paid"
    env.db.refresh(env.user)
    assert env.user.plan == "business" and env.db.query(Subscription).one().plan_code == "business"


def test_abandoned_payment_is_closed_by_worker(env):
    env.client.post("/api/billing/checkout", json={"plan_code": "pro", "accept_recurring": True})
    pay = env.db.query(Payment).one()
    later = datetime.now() + timedelta(hours=2)
    env.service(lambda: later).tick()
    assert pay.status == "canceled"


def test_refund_is_admin_only_and_ends_plan(env):
    _buy(env, "pro")
    pay = env.db.query(Payment).one()
    assert env.client.post(f"/api/billing/payments/{pay.id}/refund").status_code == 403
    env.user.role = "admin"
    env.db.commit()
    assert env.client.post(f"/api/billing/payments/{pay.id}/refund").status_code == 204
    env.db.refresh(env.user)
    assert pay.status == "refunded" and env.user.plan == "free"


def test_fake_bank_is_off_unless_enabled(env, monkeypatch):
    monkeypatch.setattr(settings, "ameria_fake", False)
    assert env.client.post("/dev/ameria/api/VPOS/InitPayment", json={}).status_code == 404
    assert env.client.get("/dev/ameria/Payments/Pay?id=x").status_code == 404


def test_billing_page_renders(env):
    r = env.client.get("/billing")
    assert r.status_code == 200 and 'id="bl"' in r.text


def test_checkout_needs_recurring_consent(env):
    for body in ({"plan_code": "pro"}, {"plan_code": "pro", "accept_recurring": False}):
        r = env.client.post("/api/billing/checkout", json=body)
        assert r.status_code == 422 and "համաձայն" in r.json()["detail"]
    assert env.db.query(Payment).count() == 0


def test_consent_is_stored_with_exact_text(env):
    shown = {p["code"]: p["consent_text"] for p in env.client.get("/api/billing/page").json()["plans"]}
    assert "6,000 ֏" in shown["pro"] and "ամեն ամիս" in shown["pro"] and "չեղարկ" in shown["pro"]
    _buy(env, "pro")
    pay = env.db.query(Payment).one()
    sub = env.db.query(Subscription).one()
    assert pay.consent_text == shown["pro"] and pay.consent_at and pay.consent_ip
    assert pay.user_email == "buyer@example.com"
    assert sub.consent_payment_id == pay.id  # the evidence behind every monthly charge
    later = sub.current_period_end + timedelta(minutes=1)
    env.service(lambda: later).tick()
    renewal = env.db.query(Payment).filter_by(kind="renewal").one()
    assert renewal.user_email == "buyer@example.com" and renewal.consent_text is None


def test_payments_survive_account_deletion(env):
    _buy(env, "pro")
    env.db.execute(text("PRAGMA foreign_keys=ON"))  # SQLite enforces FKs only when asked (MySQL always does)
    env.db.delete(env.user)
    env.db.commit()
    env.db.expire_all()
    pay = env.db.query(Payment).one()
    assert pay.user_id is None and pay.user_email == "buyer@example.com" and pay.status == "paid"
    assert env.db.query(Subscription).count() == 0


# ---------- monthly charge without a clear answer: never charge twice ----------
def _charges(env):
    """Monthly charges the (fake) bank really took."""
    return [p for p in fake_ameria._load()["payments"].values() if p["binding"] and p["state"] == "payment_deposited"]


def _due(env, renew="ok"):
    _buy(env, "pro", renew=renew)
    sub = env.db.query(Subscription).one()
    return sub, sub.current_period_end, sub.current_period_end + timedelta(minutes=1)


def _renewal(env):
    return env.db.query(Payment).filter_by(kind="renewal").one()


def _break(env, monkeypatch, *methods):
    """These bank methods time out before reaching the bank."""
    real = env.provider._post

    def post(url, body):
        if url.rsplit("/", 1)[1] in methods:
            raise PaymentOutcomeUnknown("timeout")
        return real(url, body)
    monkeypatch.setattr(env.provider, "_post", post)


def test_lost_answer_is_not_charged_twice(env):
    sub, old_end, now = _due(env, renew="lost")
    email_sender.outbox.clear()
    assert env.service(lambda: now).tick()["waiting"] == 1
    assert _renewal(env).status == "pending" and sub.status == "active" and sub.failed_attempts == 0
    assert _subjects() == []  # no «payment failed» email for a charge that went through

    counts = env.service(lambda: now + timedelta(minutes=5)).tick()
    assert counts["renewed"] == 1 and counts["waiting"] == 0
    assert _renewal(env).status == "paid" and sub.current_period_start == old_end and sub.current_period_end > now
    assert len(_charges(env)) == 1 and len(_subjects()) == 1  # one charge, one receipt


def test_no_new_charge_while_bank_is_silent(env, monkeypatch):
    sub, _, now = _due(env, renew="lost")
    env.service(lambda: now).tick()
    _break(env, monkeypatch, "GetPaymentId")
    for days in (0, 1, 2, 10):
        counts = env.service(lambda: now + timedelta(days=days, minutes=5)).tick()
        assert counts["waiting"] == 1 and counts["renewed"] == counts["renew_failed"] == 0
    assert len(_charges(env)) == 1 and _renewal(env).status == "pending"
    assert env.db.query(PaymentEvent).filter_by(type="renewal_stuck").count() == 1


def test_request_that_never_reached_the_bank_is_retried(env, monkeypatch):
    sub, _, now = _due(env)
    with monkeypatch.context() as m:
        _break(env, m, "MakeBindingPayment")
        assert env.service(lambda: now).tick()["waiting"] == 1
    assert env.service(lambda: now + timedelta(minutes=5)).tick()["renew_failed"] == 1
    assert _renewal(env).status == "failed" and sub.status == "past_due" and _charges(env) == []
    assert env.service(lambda: sub.next_retry_at + timedelta(minutes=1)).tick()["renewed"] == 1
    assert sub.status == "active" and len(_charges(env)) == 1


def test_wrong_credentials_do_not_mean_not_charged(env, monkeypatch):
    sub, _, now = _due(env, renew="lost")
    env.service(lambda: now).tick()
    monkeypatch.setattr(env.provider, "password", "wrong")
    with pytest.raises(PaymentProviderError):
        env.provider.find_payment_id(_renewal(env).provider_order_id)
    assert env.service(lambda: now + timedelta(days=2)).tick()["waiting"] == 1
    assert _renewal(env).status == "pending" and len(_charges(env)) == 1


def test_details_lost_after_charge_keeps_bank_id(env, monkeypatch):
    sub, _, now = _due(env)
    with monkeypatch.context() as m:
        _break(env, m, "GetPaymentDetails")
        assert env.service(lambda: now).tick()["waiting"] == 1
    assert _renewal(env).provider_payment_id
    assert env.service(lambda: now + timedelta(minutes=5)).tick()["renewed"] == 1
    assert len(_charges(env)) == 1


def test_renewal_with_wrong_amount_is_not_charged_again(env, monkeypatch):
    sub, _, now = _due(env)
    real = env.provider.get_payment_details
    monkeypatch.setattr(env.provider, "get_payment_details",
                        lambda pid: PaymentDetails(**{**real(pid).__dict__, "amount": Decimal(1)}))
    for days in (0, 1, 2):
        assert env.service(lambda: now + timedelta(days=days)).tick()["waiting"] == 1
    assert len(_charges(env)) == 1


def test_renewal_bank_never_finished_fails_after_a_day(env, monkeypatch):
    sub, _, now = _due(env)
    real = env.provider.get_payment_details
    monkeypatch.setattr(env.provider, "get_payment_details",
                        lambda pid: PaymentDetails(**{**real(pid).__dict__, "status": "pending"}))
    assert env.service(lambda: now).tick()["waiting"] == 1
    _renewal(env).created_at = now  # the DB clock is the real one, the test's is a month ahead
    env.db.commit()
    assert env.service(lambda: now + timedelta(hours=23)).tick()["waiting"] == 1
    assert sub.status == "active"
    assert env.service(lambda: now + timedelta(hours=25)).tick()["renew_failed"] == 1
    assert sub.status == "past_due"


def test_cancel_while_outcome_unknown_gives_paid_month_and_stops(env):
    sub, _, now = _due(env, renew="lost")
    env.service(lambda: now).tick()
    sub.status = "past_due"  # cancelling an unpaid month ends the plan at once
    env.db.commit()
    assert env.client.post("/api/billing/cancel").status_code == 204
    assert sub.status == "canceled"
    assert env.service(lambda: now + timedelta(minutes=5)).tick()["renewed"] == 1
    env.db.refresh(env.user)
    assert env.user.plan == "pro" and sub.cancel_at_period_end
    env.service(lambda: sub.current_period_end + timedelta(minutes=1)).tick()
    env.db.refresh(env.user)
    assert env.user.plan == "free" and len(_charges(env)) == 1


def test_return_page_does_not_settle_a_renewal(env):
    _, _, now = _due(env, renew="lost")
    env.service(lambda: now).tick()
    pay = _renewal(env)
    r = env.client.get(f"/billing/return?orderID={pay.provider_order_id}")
    assert r.headers["location"] == "/billing?result=pending" and pay.status == "pending"


def test_broken_connection_is_outcome_unknown(monkeypatch):
    import http.client
    for exc in (TimeoutError(), ConnectionResetError(), http.client.RemoteDisconnected("x")):
        def boom(*a, _exc=exc, **k):
            raise _exc
        monkeypatch.setattr(ameria.urllib.request, "urlopen", boom)
        with pytest.raises(PaymentOutcomeUnknown):
            ameria._urllib_post("https://bank.invalid/x", {})


# ---------- emails ----------
def _subjects():
    return [m.subject for m in email_sender.outbox if m.to == "buyer@example.com"]


def test_receipt_email_after_purchase_and_renewal(env):
    _buy(env, "pro")
    assert len(_subjects()) == 1 and "6,000" in email_sender.outbox[-1].text
    sub = env.db.query(Subscription).one()
    env.service(lambda: sub.current_period_end + timedelta(minutes=1)).tick()
    assert len(_subjects()) == 2


def test_no_email_for_declined_purchase(env):
    _buy(env, "pro", outcome="funds")
    assert _subjects() == []


def test_reminder_once_before_charge(env):
    _buy(env, "pro")
    sub = env.db.query(Subscription).one()
    email_sender.outbox.clear()
    early = sub.current_period_end - timedelta(days=10)
    assert env.service(lambda: early).tick()["reminded"] == 0
    soon = sub.current_period_end - timedelta(days=2)
    assert env.service(lambda: soon).tick()["reminded"] == 1
    assert env.service(lambda: soon + timedelta(hours=1)).tick()["reminded"] == 0  # once per period
    assert len(_subjects()) == 1


def test_no_reminder_after_cancel(env):
    _buy(env, "pro")
    env.client.post("/api/billing/cancel")
    sub = env.db.query(Subscription).one()
    email_sender.outbox.clear()
    assert env.service(lambda: sub.current_period_end - timedelta(days=1)).tick()["reminded"] == 0
    assert _subjects() == []


def test_failed_renewal_and_cancel_emails(env):
    _buy(env, "pro", renew="fail")
    sub = env.db.query(Subscription).one()
    email_sender.outbox.clear()
    env.service(lambda: sub.current_period_end + timedelta(minutes=1)).tick()
    assert len(_subjects()) == 1  # charge failed
    env.client.post("/api/billing/cancel")
    assert len(_subjects()) == 2  # cancellation confirmed


# ---------- card change ----------
def _change_card(env, outcome="ok", renew="ok"):
    r = env.client.post("/api/billing/card", json={"accept_recurring": True})
    assert r.status_code == 200, r.text
    url = urlparse(r.json()["redirect_url"])
    pay_id = parse_qs(url.query)["id"][0]
    back = env.client.post("/dev/ameria/Payments/Pay", data={"id": pay_id, "outcome": outcome, "renew": renew})
    return env.client.get(back.headers["location"]).headers["location"]


def test_card_change_needs_subscription_and_consent(env):
    assert env.client.post("/api/billing/card", json={"accept_recurring": True}).status_code == 422
    _buy(env, "pro")
    assert env.client.post("/api/billing/card", json={}).status_code == 422
    assert env.db.query(Payment).filter_by(kind="card_change").count() == 0


def test_card_change_saves_new_card_and_refunds_check(env, monkeypatch):
    _buy(env, "pro")
    sub = env.db.query(Subscription).one()
    old_card, old_end = sub.card_holder_id, sub.current_period_end
    forgotten = []
    real = env.provider.deactivate_binding
    monkeypatch.setattr(env.provider, "deactivate_binding", lambda cid: (forgotten.append(cid), real(cid))[1])
    email_sender.outbox.clear()

    assert _change_card(env) == "/billing?result=card"
    check = env.db.query(Payment).filter_by(kind="card_change").one()
    assert check.amount == Decimal(settings.billing_card_check_amount) and check.status == "refunded"
    assert sub.card_holder_id == check.card_holder_id != old_card
    assert sub.consent_payment_id == check.id and check.consent_text and "նոր" in check.consent_text
    assert sub.current_period_end == old_end and sub.plan_code == "pro"  # plan and dates untouched
    assert forgotten == [old_card]
    assert len(_subjects()) == 1


def test_declined_card_change_keeps_old_card(env):
    _buy(env, "pro")
    sub = env.db.query(Subscription).one()
    old_card = sub.card_holder_id
    assert _change_card(env, outcome="funds") == "/billing?result=failed"
    assert sub.card_holder_id == old_card


def test_card_change_while_past_due_retries_with_new_card(env):
    _buy(env, "pro", renew="fail")
    sub = env.db.query(Subscription).one()
    now = sub.current_period_end + timedelta(minutes=1)
    env.service(lambda: now).tick()
    assert sub.status == "past_due"
    assert _change_card(env, renew="ok") == "/billing?result=card"
    assert sub.next_retry_at is not None
    later = max(now, sub.next_retry_at) + timedelta(minutes=1)
    assert env.service(lambda: later).tick()["renewed"] == 1
    assert sub.status == "active" and sub.failed_attempts == 0


def test_legal_pages_render(env):
    for path in ("/about", "/contacts", "/terms", "/refund", "/privacy", "/payment-security"):
        r = env.client.get(path)
        assert r.status_code == 200, path
        assert "visa.svg" in r.text
    assert "6,000" in env.client.get("/terms").text or "6000" in env.client.get("/terms").text
