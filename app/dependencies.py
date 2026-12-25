from collections.abc import Callable, Iterator

import jwt
from fastapi import BackgroundTasks, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.auth_cookies import ACCESS_COOKIE, REFRESH_COOKIE
from app.integrations import email_sender
from app.integrations.payments import PaymentProvider, get_payment_provider
from app.models import IgAccount, User
from app.repositories.analytics_repository import AnalyticsRepository
from app.repositories.auth_repository import AuthRepository
from app.repositories.billing_repository import BillingRepository
from app.repositories.bots_repository import BotsRepository
from app.repositories.competitor_repository import CompetitorRepository
from app.repositories.finance_repository import FinanceRepository
from app.repositories.inbox_repository import InboxRepository
from app.services.analytics_service import AnalyticsService
from app.services.auth_service import AuthError, AuthService
from app.services.billing_service import BillingService
from app.services.bots_service import BotsService
from app.services.competitor_service import CompetitorService
from app.services.finance_service import FinanceService
from app.services.home_service import HomeService
from app.services.inbox_service import InboxService
from core import security
from core.config import settings
from core.database import SessionLocal

NO_ACCOUNT_MESSAGE = "Instagram-ը միացված չէ։ Միացրու այն, որ օգտվես այս հնարավորությունից։"
# Stand-in account of a user without Instagram (see empty_ig_account). "demo_" = never sent to Instagram.
EMPTY_PREFIX = "demo_noaccount_"


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- auth (README «Auth»)
# tokenUrl makes Swagger's «Authorize» button log in through /auth/login. auto_error=False: web pages
# send no header, their token comes from the httpOnly cookie (app/auth_cookies.py).
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)
_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}


def client_ip(request: Request) -> str:
    """The real client IP (uvicorn takes it from X-Forwarded-For only when the proxy is trusted)."""
    return request.client.host if request.client else "unknown"


def get_auth_service(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)) -> AuthService:
    # Emails go out after the response, so a slow mail server never delays the page.
    return AuthService(AuthRepository(db), mailer=lambda mail: background.add_task(email_sender.send, mail),
                       ip=client_ip(request), user_agent=request.headers.get("user-agent"))


def _access_payload(token: str | None) -> dict | None:
    """Only access tokens: refresh and 2fa tokens are refused here."""
    if not token:
        return None
    try:
        payload = security.decode_jwt(token)
    except jwt.PyJWTError:
        return None
    return payload if payload.get("type") == security.ACCESS else None


def _resolve_payload(request: Request, bearer: str | None, db: Session) -> dict | None:
    """Bearer header (API clients, Swagger) or the access cookie (web pages). When the cookie's
    access token has expired, the refresh cookie silently issues a new one; the middleware in
    main.py writes it back as a cookie."""
    if bearer:
        return _access_payload(bearer)
    if hasattr(request.state, "auth_payload"):  # several dependencies in one request: rotate only once
        return request.state.auth_payload
    payload = _access_payload(request.cookies.get(ACCESS_COOKIE))
    if payload is None and (refresh := request.cookies.get(REFRESH_COOKIE)):
        try:
            result = AuthService(AuthRepository(db), ip=client_ip(request),
                                 user_agent=request.headers.get("user-agent")).refresh(refresh)
        except AuthError:
            result = None
        if result is not None:
            request.state.renewed_access_token = result["access_token"]
            if result.get("refresh_token"):  # rotated: the browser must keep the new one
                request.state.renewed_refresh_token = result["refresh_token"]
            payload = _access_payload(result["access_token"])
    request.state.auth_payload = payload
    return payload


def get_current_token_payload(request: Request, bearer: str | None = Depends(oauth2_scheme),
                              db: Session = Depends(get_db)) -> dict:
    payload = _resolve_payload(request, bearer, db)
    if payload is None:
        raise HTTPException(401, "invalid or expired token", headers=_UNAUTHORIZED)
    return payload


def get_current_user(payload: dict = Depends(get_current_token_payload), db: Session = Depends(get_db)) -> User:
    """Fresh from the DB on every request (role, is_active, 2FA state). An access token issued before
    «log out everywhere» / a password change (older token_version) stops working at once."""
    user = db.get(User, int(payload["sub"]))
    if user is None or not _version_ok(payload, user):
        raise HTTPException(401, "invalid or expired token", headers=_UNAUTHORIZED)
    return user


def _version_ok(payload: dict, user: User) -> bool:
    return payload.get("ver", user.token_version) == user.token_version


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """For HTML pages: the logged-in, active user or None (never raises)."""
    payload = _resolve_payload(request, None, db)
    user = db.get(User, int(payload["sub"])) if payload else None
    return user if user is not None and user.is_active and _version_ok(payload, user) else None


def get_current_active_user(user: User = Depends(get_current_user)) -> User:
    if not user.is_active:
        raise HTTPException(403, "account is disabled")
    return user


def require_role(*roles: str) -> Callable[..., User]:
    """Depends(require_role("admin")): the role is read from the DB user, not trusted from the token."""
    def checker(user: User = Depends(get_current_active_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "not allowed")
        return user
    return checker


def user_ig_account(db: Session, user: User) -> IgAccount | None:
    """The user's Instagram account (one per user for now; plans with more come later)."""
    return db.scalar(select(IgAccount).where(IgAccount.user_id == user.id).order_by(IgAccount.id).limit(1))


def get_optional_ig_account(user: User = Depends(get_current_active_user),
                            db: Session = Depends(get_db)) -> IgAccount | None:
    return user_ig_account(db, user)


def empty_ig_account(user: User) -> IgAccount:
    """Stands in for a user who hasn't connected Instagram: pages render with zeros, so they can
    see what's there. Never saved (id 0 matches no rows); the "demo_" prefix keeps every code path
    away from the Instagram API. Writes are refused by get_connected_ig_account."""
    account = IgAccount(id=0, user_id=user.id, ig_user_id=f"{EMPTY_PREFIX}{user.id}", username=user.username,
                        access_token="", followers_count=0, media_count=0)
    # Services read account.user (the plan). A plain account.user = user would also add the stand-in to
    # user.ig_accounts, and the next commit would save it.
    set_committed_value(account, "user", user)
    return account


def get_current_ig_account(user: User = Depends(get_current_active_user),
                           account: IgAccount | None = Depends(get_optional_ig_account)) -> IgAccount:
    """Reading pages: the user's account, or the empty stand-in (zeros) when none is connected."""
    return account if account is not None else empty_ig_account(user)


def get_connected_ig_account(account: IgAccount | None = Depends(get_optional_ig_account)) -> IgAccount:
    """Anything that changes Instagram-side data (bots, replies, competitors, sync) needs a real account."""
    if account is None:
        raise HTTPException(status_code=409, detail=NO_ACCOUNT_MESSAGE)
    return account


def require_connected_ig(_: IgAccount = Depends(get_connected_ig_account)) -> None:
    """Route-level guard: dependencies=[Depends(require_connected_ig)]."""


def get_analytics_service(
    db: Session = Depends(get_db),
    account: IgAccount = Depends(get_current_ig_account),
) -> AnalyticsService:
    return AnalyticsService(AnalyticsRepository(db), account)


def get_finance_service(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
) -> FinanceService:
    # Finance belongs to the user, not to an Instagram account: it works without Instagram.
    return FinanceService(FinanceRepository(db), user.id)


def get_competitor_service(
    db: Session = Depends(get_db),
    account: IgAccount = Depends(get_current_ig_account),
) -> CompetitorService:
    return CompetitorService(CompetitorRepository(db), AnalyticsRepository(db), account)


def get_bots_service(
    db: Session = Depends(get_db),
    account: IgAccount = Depends(get_current_ig_account),
) -> BotsService:
    return BotsService(BotsRepository(db), account)


def get_inbox_service(
    db: Session = Depends(get_db),
    account: IgAccount = Depends(get_current_ig_account),
) -> InboxService:
    return InboxService(InboxRepository(db), account)


def get_home_service(
    db: Session = Depends(get_db),
    account: IgAccount = Depends(get_current_ig_account),
) -> HomeService:
    return HomeService(
        AnalyticsService(AnalyticsRepository(db), account),
        FinanceService(FinanceRepository(db), account.user_id),  # = the logged-in user
        CompetitorService(CompetitorRepository(db), AnalyticsRepository(db), account),
        FinanceRepository(db),
    )


def billing_mode() -> str | None:
    """fake = the in-app fake bank, test = the bank's test server, live = real money."""
    if not settings.billing_configured:
        return None
    if settings.ameria_fake and not settings.ameria_base_url.strip():
        return "fake"
    return "test" if "servicestest" in settings.ameria_url else "live"


def billing_service_for(db: Session, provider: PaymentProvider | None, mailer=email_sender.send) -> BillingService:
    """Also used by the billing worker and scripts/billing_tick.py (they send emails directly)."""
    return BillingService(BillingRepository(db), provider, public_base_url=settings.public_base_url,
                          order_id_start=settings.ameria_order_id_start, retry_days=settings.billing_retry_days,
                          max_attempts=settings.billing_max_attempts, reminder_days=settings.billing_reminder_days,
                          card_check_amount=settings.billing_card_check_amount, mode=billing_mode(), mailer=mailer)


def get_billing_service(background: BackgroundTasks, db: Session = Depends(get_db),
                        provider: PaymentProvider | None = Depends(get_payment_provider)) -> BillingService:
    # requests send emails after the response, like the auth emails
    return billing_service_for(db, provider, mailer=lambda mail: background.add_task(email_sender.send, mail))
