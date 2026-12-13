from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.auth_cookies import set_auth_cookies
from app.dependencies import get_auth_service, get_billing_service, get_db, get_optional_user, user_ig_account
from app.models import IgAccount, User
from app.plan_features import PLAN_INFO
from app.repositories.billing_repository import BillingRepository
from app.services.auth_service import AuthError, AuthService
from app.services.billing_service import BillingService, BillingUnavailable
from core.config import BASE_DIR, settings

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def asset(path: str) -> str:
    """/static/<path>?v=<mtime>: a changed file gets a new URL, so browsers never use a stale copy."""
    try:
        version = int((BASE_DIR / "static" / path).stat().st_mtime)
    except OSError:
        version = 0
    return f"/static/{path}?v={version}"


templates.env.globals["asset"] = asset


def _page_context(account: IgAccount | None, active: str, user: User | None = None) -> dict:
    return {
        "app_name": settings.app_name,
        "active": active,
        "account": account,
        "current_user": user,
        "user_name": user.name if user else None,
        "ig_configured": settings.instagram_configured,
        "ai_available": settings.ai_features,
        "ig_connected": account is not None and not account.ig_user_id.startswith("demo_"),
    }


def _safe_next(url: str | None) -> str:
    """Only same-site paths, so ?next= can't send the user to another site after login."""
    return url if url and url.startswith("/") and not url.startswith("//") and "\\" not in url else "/home"


@router.get("/")
def landing(request: Request, user: User | None = Depends(get_optional_user)):
    return templates.TemplateResponse(request, "landing.html", {
        "app_name": settings.app_name,
        "enter_url": "/home" if user else "/login",
        "register_url": "/home" if user else "/register",
    })


GOOGLE_STATUSES = {"2fa", "off", "state", "denied", "error", "unverified", "disabled", "conflict"}


@router.get("/login")
def login_page(request: Request, next: str | None = None, google: str | None = None,
               user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse(_safe_next(next), status_code=303)
    return templates.TemplateResponse(request, "auth.html", {
        "app_name": settings.app_name, "mode": "login", "next_url": _safe_next(next),
        "google_on": settings.google_configured, "google": google if google in GOOGLE_STATUSES else None})


@router.get("/register")
def register_page(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse("/home", status_code=303)
    return templates.TemplateResponse(request, "auth.html", {
        "app_name": settings.app_name, "mode": "register", "next_url": "/home",
        "google_on": settings.google_configured})


def _auth_page(request: Request, mode: str, **extra):
    return templates.TemplateResponse(request, "auth.html", {
        "app_name": settings.app_name, "mode": mode, "next_url": "/home", **extra})


@router.get("/verify-email")
def verify_email_page(request: Request, token: str = "", service: AuthService = Depends(get_auth_service)):
    """The link from the registration email: verifies, then logs in (2FA users log in themselves)."""
    try:
        user = service.verify_email(token)
    except AuthError:
        return _auth_page(request, "verify_failed")
    page = _auth_page(request, "verified", logged_in=not user.totp_enabled)
    if not user.totp_enabled:
        set_auth_cookies(page, service.issue_tokens(user))
    return page


@router.get("/forgot-password")
def forgot_password_page(request: Request):
    return _auth_page(request, "forgot")


@router.get("/reset-password")
def reset_password_page(request: Request, token: str = ""):
    # The token is checked on submit (POST /auth/password/reset), so opening the page spends nothing.
    return _auth_page(request, "reset", token=token)


def _app_page(request: Request, template: str, active: str, user: User | None, db: Session):
    """Every app page needs a login. Without Instagram it still renders (zeros + «Connect Instagram»)."""
    if user is None:
        return RedirectResponse(f"/login?next={request.url.path}", status_code=303)
    return templates.TemplateResponse(request, template, _page_context(user_ig_account(db, user), active, user))


@router.get("/account")
def account_page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    return _app_page(request, "account.html", "account", user, db)


@router.get("/home")
def home_page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    return _app_page(request, "home.html", "home", user, db)


@router.get("/analytics")
def analytics_page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    return _app_page(request, "analytics.html", "analytics", user, db)


@router.get("/inbox")
def inbox_page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    """Both tabs live here; the tab is ?tab=inbox|bots (state stays in the URL)."""
    return _app_page(request, "inbox.html", "inbox", user, db)


@router.get("/finance")
def finance_page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    return _app_page(request, "finance.html", "finance", user, db)


@router.get("/competitors")
def competitors_page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    return _app_page(request, "competitors.html", "competitors", user, db)


@router.get("/billing")
def billing_page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
    return _app_page(request, "billing.html", "billing", user, db)


@router.get("/billing/return")
def billing_return(orderID: str | None = None, service: BillingService = Depends(get_billing_service)):  # noqa: N803
    """The bank sends the browser here after paying. The query is only a hint: the service asks the
    bank itself (GetPaymentDetails) before anything is activated."""
    try:
        order_id = int(orderID) if orderID and orderID.isdigit() else None
        result = service.handle_return(order_id)
    except BillingUnavailable:
        result = "unknown"
    return RedirectResponse(f"/billing?result={result}", status_code=303)


# ---------- public info pages (Ameriabank terms 4.10: about, contacts, services, refund, privacy, card security)
LEGAL_PAGES = {"about": "about", "contacts": "contacts", "terms": "terms", "refund": "refund",
               "privacy": "privacy", "payment-security": "payment_security"}
LEGAL_UPDATED = "13.12.2026"


def _legal_context(db: Session, user: User | None) -> dict:
    plans = [{
        "code": p.code, "name": p.name, "price": float(p.price_amd), "months": p.period_months,
        "title": PLAN_INFO.get(p.code, {}).get("title"), "for_": PLAN_INFO.get(p.code, {}).get("for", ""),
        "features": PLAN_INFO.get(p.code, {}).get("features", []),
    } for p in BillingRepository(db).plans()]
    return {
        "app_name": settings.app_name, "current_user": user, "plans": plans, "updated": LEGAL_UPDATED,
        "year": date.today().year,
        "c": {"name": settings.company_name, "tax_id": settings.company_tax_id, "address": settings.company_address,
              "phone": settings.company_phone, "email": settings.company_email, "hours": settings.company_hours,
              "placeholder": settings.company_placeholder},
        "reminder_days": settings.billing_reminder_days, "retry_days": settings.billing_retry_days,
        "max_attempts": settings.billing_max_attempts, "card_check": settings.billing_card_check_amount,
    }


def _legal_route(template: str):
    def page(request: Request, user: User | None = Depends(get_optional_user), db: Session = Depends(get_db)):
        return templates.TemplateResponse(request, f"legal/{template}.html", _legal_context(db, user))
    return page


for _path, _template in LEGAL_PAGES.items():  # public, no login
    router.add_api_route(f"/{_path}", _legal_route(_template), methods=["GET"], name=f"legal_{_template}")
