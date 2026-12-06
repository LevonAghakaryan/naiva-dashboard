from collections.abc import Callable, Iterator

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.auth_cookies import ACCESS_COOKIE, REFRESH_COOKIE
from app.models import IgAccount, User
from app.repositories.analytics_repository import AnalyticsRepository
from app.repositories.auth_repository import AuthRepository
from app.repositories.bots_repository import BotsRepository
from app.repositories.competitor_repository import CompetitorRepository
from app.repositories.finance_repository import FinanceRepository
from app.repositories.inbox_repository import InboxRepository
from app.services.analytics_service import AnalyticsService
from app.services.auth_service import AuthError, AuthService
from app.services.bots_service import BotsService
from app.services.competitor_service import CompetitorService
from app.services.finance_service import FinanceService
from app.services.home_service import HomeService
from app.services.inbox_service import InboxService
from core import security
from core.database import SessionLocal

NO_ACCOUNT_MESSAGE = "Բազայում Instagram հաշիվ չկա։ Գործարկեք scripts/seed.py-ը դեմո տվյալների համար։"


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


def get_auth_service(db: Session = Depends(get_db)) -> AuthService:
    return AuthService(AuthRepository(db))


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
    payload = _access_payload(request.cookies.get(ACCESS_COOKIE))
    if payload is None and (refresh := request.cookies.get(REFRESH_COOKIE)):
        try:
            token = AuthService(AuthRepository(db)).refresh(refresh)["access_token"]
        except AuthError:
            return None
        request.state.renewed_access_token = token
        payload = _access_payload(token)
    return payload


def get_current_token_payload(request: Request, bearer: str | None = Depends(oauth2_scheme),
                              db: Session = Depends(get_db)) -> dict:
    payload = _resolve_payload(request, bearer, db)
    if payload is None:
        raise HTTPException(401, "invalid or expired token", headers=_UNAUTHORIZED)
    return payload


def get_current_user(payload: dict = Depends(get_current_token_payload), db: Session = Depends(get_db)) -> User:
    """Fresh from the DB on every request (role, is_active, 2FA state)."""
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise HTTPException(401, "invalid or expired token", headers=_UNAUTHORIZED)
    return user


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """For HTML pages: the logged-in, active user or None (never raises)."""
    payload = _resolve_payload(request, None, db)
    user = db.get(User, int(payload["sub"])) if payload else None
    return user if user is not None and user.is_active else None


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


def get_optional_ig_account(db: Session = Depends(get_db)) -> IgAccount | None:
    """Until auth exists, the current account is the first one in the DB."""
    return AnalyticsRepository(db).get_current_account()


def get_current_ig_account(account: IgAccount | None = Depends(get_optional_ig_account)) -> IgAccount:
    if account is None:
        raise HTTPException(status_code=404, detail=NO_ACCOUNT_MESSAGE)
    return account


def get_analytics_service(
    db: Session = Depends(get_db),
    account: IgAccount = Depends(get_current_ig_account),
) -> AnalyticsService:
    return AnalyticsService(AnalyticsRepository(db), account)


def get_finance_service(
    db: Session = Depends(get_db),
    account: IgAccount = Depends(get_current_ig_account),
) -> FinanceService:
    # Finance belongs to the user, not to one Instagram account.
    return FinanceService(FinanceRepository(db), account.user_id)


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
        FinanceService(FinanceRepository(db), account.user_id),
        CompetitorService(CompetitorRepository(db), AnalyticsRepository(db), account),
        FinanceRepository(db),
    )
