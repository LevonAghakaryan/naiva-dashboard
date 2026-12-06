"""User accounts: registration, login (username or email), JWT, TOTP 2FA. Flow: README «Auth».

Instagram OAuth (/auth/instagram/*) is a different thing and lives in instagram_api.py.
"""
from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import OAuth2PasswordRequestForm

from app.auth_cookies import clear_auth_cookies, set_auth_cookies
from app.dependencies import get_auth_service, get_current_active_user
from app.models import User
from app.schemas.auth import (
    AccessToken,
    BackupCodesOut,
    CodeIn,
    Login2faIn,
    MeOut,
    OkOut,
    PasswordChangeIn,
    RefreshIn,
    RegisterIn,
    TokenPair,
    TwoFaDisableIn,
    TwoFaSetupOut,
    TwoFactorRequired,
    UserOut,
    WebLogin2faIn,
    WebLoginIn,
    WebLoginOut,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/register", response_model=UserOut, status_code=201)
def register(body: RegisterIn, service: AuthService = Depends(get_auth_service)):
    return service.register(body.username, str(body.email), body.password)


@router.post("/login", response_model=TokenPair | TwoFactorRequired)
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(),
          service: AuthService = Depends(get_auth_service)):
    """`username` accepts the username or the email."""
    return service.login(form.username, form.password, _ip(request))


@router.post("/login/2fa", response_model=TokenPair)
def login_2fa(request: Request, body: Login2faIn, service: AuthService = Depends(get_auth_service)):
    return service.login_2fa(body.temp_token, body.code, _ip(request))


@router.post("/refresh", response_model=AccessToken)
def refresh(body: RefreshIn, service: AuthService = Depends(get_auth_service)):
    return service.refresh(body.refresh_token)


@router.get("/me", response_model=MeOut)
def me(user: User = Depends(get_current_active_user)):
    return user


@router.post("/password/change", response_model=OkOut)
def change_password(body: PasswordChangeIn, user: User = Depends(get_current_active_user),
                    service: AuthService = Depends(get_auth_service)):
    """Logs out every device (old refresh tokens stop working)."""
    service.change_password(user, body.old_password, body.new_password, body.code)
    return OkOut()


@router.post("/logout-all", response_model=OkOut)
def logout_all(user: User = Depends(get_current_active_user), service: AuthService = Depends(get_auth_service)):
    service.logout_all(user)
    return OkOut()


@router.post("/2fa/setup", response_model=TwoFaSetupOut)
def setup_2fa(user: User = Depends(get_current_active_user), service: AuthService = Depends(get_auth_service)):
    return service.setup_2fa(user)


@router.post("/2fa/confirm", response_model=BackupCodesOut)
def confirm_2fa(body: CodeIn, user: User = Depends(get_current_active_user),
                service: AuthService = Depends(get_auth_service)):
    """Backup codes are returned only here, once."""
    return BackupCodesOut(totp_enabled=True, backup_codes=service.confirm_2fa(user, body.code))


@router.post("/2fa/disable", response_model=OkOut)
def disable_2fa(body: TwoFaDisableIn, user: User = Depends(get_current_active_user),
                service: AuthService = Depends(get_auth_service)):
    service.disable_2fa(user, body.password, body.code)
    return OkOut()


# ---------- web pages: same logic, tokens go into httpOnly cookies (app/auth_cookies.py)
web_router = APIRouter(prefix="/auth/web", tags=["auth"], include_in_schema=False)


@web_router.post("/register", response_model=UserOut, status_code=201)
def web_register(body: RegisterIn, response: Response, service: AuthService = Depends(get_auth_service)):
    """Registers and logs in right away (2FA is offered afterwards, never required)."""
    user = service.register(body.username, str(body.email), body.password)
    set_auth_cookies(response, service.issue_tokens(user))
    return user


@web_router.post("/login", response_model=WebLoginOut)
def web_login(request: Request, body: WebLoginIn, response: Response,
              service: AuthService = Depends(get_auth_service)):
    result = service.login(body.login, body.password, _ip(request))
    if result.get("requires_2fa"):
        return WebLoginOut(ok=False, requires_2fa=True, temp_token=result["temp_token"])
    set_auth_cookies(response, result)
    return WebLoginOut(ok=True)


@web_router.post("/login/2fa", response_model=WebLoginOut)
def web_login_2fa(request: Request, body: WebLogin2faIn, response: Response,
                  service: AuthService = Depends(get_auth_service)):
    set_auth_cookies(response, service.login_2fa(body.temp_token, body.code, _ip(request)))
    return WebLoginOut(ok=True)


@web_router.post("/logout", response_model=OkOut)
def web_logout(response: Response):
    clear_auth_cookies(response)
    return OkOut()


@web_router.post("/logout-all", response_model=OkOut)
def web_logout_all(response: Response, user: User = Depends(get_current_active_user),
                   service: AuthService = Depends(get_auth_service)):
    service.logout_all(user)
    clear_auth_cookies(response)
    return OkOut()


@web_router.post("/password/change", response_model=OkOut)
def web_change_password(body: PasswordChangeIn, response: Response, user: User = Depends(get_current_active_user),
                        service: AuthService = Depends(get_auth_service)):
    """Other devices are logged out; this one gets fresh cookies."""
    service.change_password(user, body.old_password, body.new_password, body.code)
    set_auth_cookies(response, service.issue_tokens(user))
    return OkOut()


@web_router.post("/2fa/disable", response_model=OkOut)
def web_disable_2fa(body: TwoFaDisableIn, response: Response, user: User = Depends(get_current_active_user),
                    service: AuthService = Depends(get_auth_service)):
    service.disable_2fa(user, body.password, body.code)
    set_auth_cookies(response, service.issue_tokens(user))
    return OkOut()
