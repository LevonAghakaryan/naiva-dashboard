from fastapi import APIRouter, Depends, Request, Response

from app.dependencies import get_billing_service, get_current_active_user, require_role
from app.models import User
from app.schemas.billing import BillingPageOut, CardChangeIn, CheckoutIn, CheckoutOut
from app.services.billing_service import BillingService

router = APIRouter(prefix="/api/billing", tags=["billing"])


@router.get("/page", response_model=BillingPageOut)
def page(user: User = Depends(get_current_active_user), service: BillingService = Depends(get_billing_service)):
    """Plans, the current subscription and the payment history."""
    return service.page(user)


@router.post("/checkout", response_model=CheckoutOut)
def checkout(data: CheckoutIn, request: Request, user: User = Depends(get_current_active_user),
             service: BillingService = Depends(get_billing_service)):
    """Starts the first payment; the browser goes to redirect_url (the bank's card page).
    accept_recurring must be true (the consent checkbox); its text, time and IP are stored."""
    ip = request.client.host if request.client else None
    return service.checkout(user, data.plan_code, accept_recurring=data.accept_recurring, ip=ip)


@router.post("/card", response_model=CheckoutOut)
def change_card(data: CardChangeIn, request: Request, user: User = Depends(get_current_active_user),
                service: BillingService = Depends(get_billing_service)):
    """«Փոխել քարտը»: a small check payment on the bank's page saves the new card; it is refunded at once.
    accept_recurring must be true (consent to charge the new card)."""
    ip = request.client.host if request.client else None
    return service.start_card_change(user, accept_recurring=data.accept_recurring, ip=ip)


@router.post("/cancel", status_code=204)
def cancel(user: User = Depends(get_current_active_user), service: BillingService = Depends(get_billing_service)):
    """No more monthly charges; the plan stays until the paid period ends."""
    service.cancel(user)
    return Response(status_code=204)


@router.post("/resume", status_code=204)
def resume(user: User = Depends(get_current_active_user), service: BillingService = Depends(get_billing_service)):
    """Undo the cancellation while the period is still running."""
    service.resume(user)
    return Response(status_code=204)


@router.post("/payments/{payment_id}/refund", status_code=204, dependencies=[Depends(require_role("admin"))])
def refund(payment_id: int, service: BillingService = Depends(get_billing_service)):
    """Admin only: money back to the card, the subscription ends."""
    service.refund(payment_id)
    return Response(status_code=204)
