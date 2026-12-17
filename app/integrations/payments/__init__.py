"""Payment providers. The billing service only sees PaymentProvider (base.py); the bank is chosen here.

Today: Ameriabank vPOS (ameria.py). With AMERIA_FAKE=true the same client talks to the fake Ameria
inside this app (app/routers/fake_ameria.py), so the whole flow works locally without the bank.
"""
from __future__ import annotations

from app.integrations.payments.ameria import AmeriaProvider
from app.integrations.payments.base import PaymentDetails, PaymentOutcomeUnknown, PaymentProvider, PaymentProviderError
from core.config import settings

FAKE_CREDENTIALS = ("fake-client", "fake-user", "fake-pass")


def get_payment_provider() -> PaymentProvider | None:
    """None = billing isn't set up (the page shows plans, checkout answers 503)."""
    if not settings.billing_configured:
        return None
    client_id, username, password = settings.ameria_client_id, settings.ameria_username, settings.ameria_password
    if settings.ameria_fake and not (client_id and username and password):
        client_id, username, password = FAKE_CREDENTIALS
    return AmeriaProvider(settings.ameria_url, client_id, username, password, lang=settings.ameria_lang)


__all__ = ["AmeriaProvider", "PaymentDetails", "PaymentOutcomeUnknown", "PaymentProvider", "PaymentProviderError",
           "get_payment_provider"]
