from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app.dependencies import get_optional_ig_account, get_optional_user
from app.models import IgAccount, User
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
        "user_name": account.user.name if account else None,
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


@router.get("/login")
def login_page(request: Request, next: str | None = None, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse(_safe_next(next), status_code=303)
    return templates.TemplateResponse(request, "auth.html", {
        "app_name": settings.app_name, "mode": "login", "next_url": _safe_next(next)})


@router.get("/register")
def register_page(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse("/home", status_code=303)
    return templates.TemplateResponse(request, "auth.html", {
        "app_name": settings.app_name, "mode": "register", "next_url": "/home"})


@router.get("/account")
def account_page(request: Request, user: User | None = Depends(get_optional_user),
                 account: IgAccount | None = Depends(get_optional_ig_account)):
    if user is None:
        return RedirectResponse("/login?next=/account", status_code=303)
    return templates.TemplateResponse(request, "account.html", _page_context(account, "account", user))


@router.get("/home")
def home_page(request: Request, account: IgAccount | None = Depends(get_optional_ig_account),
        user: User | None = Depends(get_optional_user)):
    return templates.TemplateResponse(request, "home.html", _page_context(account, "home", user))


@router.get("/analytics")
def analytics_page(request: Request, account: IgAccount | None = Depends(get_optional_ig_account),
        user: User | None = Depends(get_optional_user)):
    return templates.TemplateResponse(request, "analytics.html", _page_context(account, "analytics", user))


@router.get("/inbox")
def inbox_page(request: Request, account: IgAccount | None = Depends(get_optional_ig_account),
        user: User | None = Depends(get_optional_user)):
    """Both tabs live here; the tab is ?tab=inbox|bots (state stays in the URL)."""
    return templates.TemplateResponse(request, "inbox.html", _page_context(account, "inbox", user))


@router.get("/finance")
def finance_page(request: Request, account: IgAccount | None = Depends(get_optional_ig_account),
        user: User | None = Depends(get_optional_user)):
    return templates.TemplateResponse(request, "finance.html", _page_context(account, "finance", user))


@router.get("/competitors")
def competitors_page(request: Request, account: IgAccount | None = Depends(get_optional_ig_account),
        user: User | None = Depends(get_optional_user)):
    return templates.TemplateResponse(request, "competitors.html", _page_context(account, "competitors", user))
