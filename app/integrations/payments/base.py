"""What the billing service needs from a bank / payment provider. A new bank = one class with these methods."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

# pending = not paid yet (the user is still on the bank's page); approved = money held, not yet taken
# (two-stage terminals: confirm_payment takes it); paid = money taken.
PaymentStatus = Literal["pending", "approved", "paid", "failed", "canceled", "refunded"]


class PaymentProviderError(Exception):
    """The bank refused the request or could not be reached. The message never holds credentials."""


class PaymentOutcomeUnknown(PaymentProviderError):
    """No usable answer (timeout, broken connection, HTTP 5xx): the bank may or may not have done it.
    Never repeat a charge after this before asking the bank what happened to the first one."""

    def __init__(self, message: str, payment_id: str | None = None):
        super().__init__(message)
        self.payment_id = payment_id  # when the bank had already given its id


@dataclass(frozen=True)
class InitResult:
    payment_id: str  # the bank's id of this payment
    redirect_url: str  # the bank's card page the user is sent to


@dataclass(frozen=True)
class PaymentDetails:
    payment_id: str
    status: PaymentStatus
    order_id: int | None
    amount: Decimal
    currency: str  # ISO letters: AMD
    card_mask: str | None = None
    card_holder_id: str | None = None
    message: str | None = None  # the bank's text for a decline, shown in the history


class PaymentProvider(Protocol):
    name: str

    def init_payment(self, *, order_id: int, amount: Decimal, description: str, back_url: str,
                     card_holder_id: str | None) -> InitResult: ...

    def get_payment_details(self, payment_id: str) -> PaymentDetails: ...

    def find_payment_id(self, order_id: int) -> str | None:
        """The bank's id of our order. None only when the bank clearly says it has no such order;
        any doubtful answer raises PaymentProviderError."""
        ...

    def confirm_payment(self, payment_id: str, amount: Decimal) -> None: ...

    def make_binding_payment(self, *, order_id: int, amount: Decimal, description: str, back_url: str,
                             card_holder_id: str) -> PaymentDetails: ...

    def refund(self, payment_id: str, amount: Decimal) -> None: ...

    def deactivate_binding(self, card_holder_id: str) -> None: ...
