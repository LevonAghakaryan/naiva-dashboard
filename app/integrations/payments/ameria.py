"""Ameriabank vPOS (REST API v3.x) client.

The method list is public (https://servicestest.ameriabank.am/VPOS/help); the field names and codes
below follow it and the open-source SDKs built on it. Not verified against the bank yet: when the
bank's test credentials arrive, check InitPayment / GetPaymentDetails / MakeBindingPayment answers
here first (only this file should need changes).

Flow: InitPayment → user pays on {base}/Payments/Pay?id=… → the bank sends the browser to BackURL
(?orderID=&resposneCode=&paymentID=&opaque= — "resposne" is the bank's spelling) → we ask
GetPaymentDetails ourselves (the bank has no webhook; the redirect's parameters are not trusted).
Monthly charges: MakeBindingPayment with the CardHolderID given at the first payment (saved card).
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from app.integrations.payments.base import InitResult, PaymentDetails, PaymentProviderError, PaymentStatus

log = logging.getLogger(__name__)

CURRENCY_CODES = {"AMD": "051", "USD": "840", "EUR": "978", "RUB": "643"}
CURRENCY_LETTERS = {v: k for k, v in CURRENCY_CODES.items()}
BINDING_PAYMENT_TYPE = 6  # «binding» payments: card saved at the bank under CardHolderID

# PaymentState strings first, OrderStatus numbers as the fallback.
_STATES: dict[str, PaymentStatus] = {
    "payment_started": "pending", "payment_declined": "failed", "payment_approved": "approved",
    "payment_deposited": "paid", "payment_void": "canceled", "payment_refunded": "refunded",
    "payment_autoauthorized": "approved",
}
_ORDER_STATUSES: dict[str, PaymentStatus] = {
    "0": "pending", "1": "approved", "2": "paid", "3": "canceled", "4": "refunded", "5": "pending", "6": "failed",
}

PostJson = Callable[[str, dict], dict]


def _urllib_post(url: str, body: dict, timeout: float = 30) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https/http base url)
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise PaymentProviderError(f"bank answered HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise PaymentProviderError(f"bank unreachable: {exc.__class__.__name__}") from None


def _decimal(value) -> Decimal:
    try:
        return Decimal(str(value if value is not None else 0))
    except InvalidOperation:
        return Decimal(0)


class AmeriaProvider:
    name = "ameria"

    def __init__(self, base_url: str, client_id: str, username: str, password: str, *, lang: str = "am",
                 post: PostJson | None = None):
        self.base_url = base_url.rstrip("/")
        self.client_id, self.username, self.password = client_id, username, password
        self.lang = lang
        self._post = post or _urllib_post

    # ---------- low level ----------
    def _call(self, method: str, body: dict) -> dict:
        data = self._post(f"{self.base_url}/api/VPOS/{method}", {"Username": self.username, "Password": self.password,
                                                                  **body})
        if not isinstance(data, dict):
            raise PaymentProviderError(f"{method}: unexpected answer")
        return data

    def _with_client(self, body: dict) -> dict:
        return {"ClientID": self.client_id, **body}

    @staticmethod
    def _ok(data: dict) -> bool:
        return str(data.get("ResponseCode", "")).strip() in ("00", "0")

    # ---------- PaymentProvider ----------
    def init_payment(self, *, order_id: int, amount: Decimal, description: str, back_url: str,
                     card_holder_id: str | None) -> InitResult:
        body = self._with_client({
            "Amount": float(amount), "OrderID": order_id, "Description": description[:120],
            "Currency": CURRENCY_CODES["AMD"], "BackURL": back_url, "Opaque": str(order_id),
        })
        if card_holder_id:
            body["CardHolderID"] = card_holder_id  # the bank saves the card under this id
        data = self._call("InitPayment", body)
        payment_id = data.get("PaymentID")
        if str(data.get("ResponseCode")) != "1" or not payment_id:
            raise PaymentProviderError(f"InitPayment: {data.get('ResponseMessage') or data.get('ResponseCode')}")
        url = f"{self.base_url}/Payments/Pay?{urlencode({'id': payment_id, 'lang': self.lang})}"
        return InitResult(payment_id=str(payment_id), redirect_url=url)

    def get_payment_details(self, payment_id: str) -> PaymentDetails:
        data = self._call("GetPaymentDetails", {"PaymentID": payment_id})
        return self._details(payment_id, data)

    def confirm_payment(self, payment_id: str, amount: Decimal) -> None:
        data = self._call("ConfirmPayment", {"PaymentID": payment_id, "Amount": float(amount)})
        if not self._ok(data):
            raise PaymentProviderError(f"ConfirmPayment: {data.get('ResponseMessage') or data.get('ResponseCode')}")

    def make_binding_payment(self, *, order_id: int, amount: Decimal, description: str, back_url: str,
                             card_holder_id: str) -> PaymentDetails:
        data = self._call("MakeBindingPayment", self._with_client({
            "Amount": float(amount), "OrderID": order_id, "Description": description[:120],
            "Currency": CURRENCY_CODES["AMD"], "BackURL": back_url, "Opaque": str(order_id),
            "CardHolderID": card_holder_id, "PaymentType": BINDING_PAYMENT_TYPE,
        }))
        payment_id = data.get("PaymentID")
        if payment_id:  # the details call is the source of truth (status, amount, card)
            return self.get_payment_details(str(payment_id))
        raise PaymentProviderError(f"MakeBindingPayment: {data.get('ResponseMessage') or data.get('ResponseCode')}")

    def refund(self, payment_id: str, amount: Decimal) -> None:
        data = self._call("RefundPayment", {"PaymentID": payment_id, "Amount": float(amount)})
        if not self._ok(data):
            raise PaymentProviderError(f"RefundPayment: {data.get('ResponseMessage') or data.get('ResponseCode')}")

    def deactivate_binding(self, card_holder_id: str) -> None:
        data = self._call("DeactivateBinding", self._with_client({
            "CardHolderID": card_holder_id, "PaymentType": BINDING_PAYMENT_TYPE}))
        if not self._ok(data):
            raise PaymentProviderError(f"DeactivateBinding: {data.get('ResponseMessage') or data.get('ResponseCode')}")

    # ---------- parsing ----------
    @staticmethod
    def _details(payment_id: str, data: dict) -> PaymentDetails:
        state = str(data.get("PaymentState") or "").strip().lower()
        status = _STATES.get(state) or _ORDER_STATUSES.get(str(data.get("OrderStatus", "")).strip(), "pending")
        order_id = data.get("OrderID")
        try:
            order_id = int(order_id) if order_id not in (None, "") else None
        except (TypeError, ValueError):
            order_id = None
        currency = str(data.get("Currency") or "").strip()
        amount = data.get("DepositedAmount") if status in ("paid", "refunded") else data.get("Amount")
        if not amount:
            amount = data.get("Amount")
        return PaymentDetails(
            payment_id=str(payment_id),
            status=status,
            order_id=order_id,
            amount=_decimal(amount),
            currency=CURRENCY_LETTERS.get(currency, currency.upper() or "AMD"),
            card_mask=(data.get("CardNumber") or None),
            card_holder_id=(data.get("CardHolderID") or None),
            message=(data.get("Description") or data.get("ResponseMessage") or None) if status == "failed" else None,
        )
