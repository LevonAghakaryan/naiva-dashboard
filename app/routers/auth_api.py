"""User accounts: registration, login (username or email), JWT, TOTP 2FA. Flow: README «Auth».

Instagram OAuth (/auth/instagram/*) is a different thing and lives in instagram_api.py.
"""
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm

from app.auth_cookies import REFRESH_COOKIE, TWO_FA_COOKIE, clear_2fa_cookie, clear_auth_cookies, set_auth_cookies
from app.dependencies import get_auth_service, get_current_active_user
from app.models import User
from app.schemas.auth import (
    AccessToken,
    BackupCodesOut,
    CodeIn,
    EmailIn,
    Login2faIn,
    MeOut,
    OkOut,
    PasswordChangeIn,
    PasswordResetIn,
    RefreshIn,
    RegisterIn,
    RegisterOut,
    TokenIn,
    TokenPair,
    TwoFaDisableIn,
    TwoFaSetupOut,
    TwoFactorRequired,
    WebLogin2faIn,
    WebLoginIn,
    WebLoginOut,
)
from app.services.auth_service import AuthService, EmailNotVerified

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _registered(user: User) -> RegisterOut:
    return RegisterOut(id=user.id, username=user.username, email=user.email,
                       email_verified=user.email_verified_at is not None)


@router.post("/register", response_model=RegisterOut, status_code=201)
def register(request: Request, body: RegisterIn, service: AuthService = Depends(get_auth_service)):
    """Emails a verification link; /auth/login answers 403 "email not verified" until it's clicked."""
    return _registered(service.register(body.username, str(body.email), body.password, _ip(request)))


@router.post("/email/verify", response_model=OkOut)
def verify_email(body: TokenIn, service: AuthService = Depends(get_auth_service)):
    service.verify_email(body.token)
    return OkOut()


@router.post("/email/resend", response_model=OkOut)
def resend_verification(request: Request, body: EmailIn, service: AuthService = Depends(get_auth_service)):
    """Same answer whether the email is registered or not."""
    service.resend_verification(str(body.email), _ip(request))
    return OkOut()


@router.post("/password/forgot", response_model=OkOut)
def forgot_password(request: Request, body: EmailIn, service: AuthService = Depends(get_auth_service)):
    """Emails a reset link if the address is registered. Same answer either way."""
    service.forgot_password(str(body.email), _ip(request))
    return OkOut()


@router.post("/password/reset", response_model=OkOut)
def reset_password(body: PasswordResetIn, service: AuthService = Depends(get_auth_service)):
    """Logs out every device; log in again with the new password."""
    service.reset_password(body.token, body.new_password)
    return OkOut()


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
    """Rotation: answers a new refresh_token too, and the one sent stops working. Sending a spent one
    again (a stolen copy) ends that login session for everyone holding it."""
    return service.refresh(body.refresh_token)


@router.post("/logout", response_model=OkOut)
def logout(body: RefreshIn, service: AuthService = Depends(get_auth_service)):
    """API clients: ends this login session on the server (the refresh token and its successors)."""
    service.logout(body.refresh_token)
    return OkOut()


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


@web_router.post("/register", response_model=RegisterOut, status_code=201)
def web_register(request: Request, body: RegisterIn, response: Response,
                 service: AuthService = Depends(get_auth_service)):
    """Registers and emails the verification link; the link (GET /verify-email) logs in.
    With REQUIRE_EMAIL_VERIFICATION=false it logs in right away instead."""
    user = service.register(body.username, str(body.email), body.password, _ip(request))
    if user.email_verified_at is not None:
        set_auth_cookies(response, service.issue_tokens(user))
    return _registered(user)


@web_router.post("/login", response_model=WebLoginOut)
def web_login(request: Request, body: WebLoginIn, response: Response,
              service: AuthService = Depends(get_auth_service)):
    try:
        result = service.login(body.login, body.password, _ip(request))
    except EmailNotVerified as e:  # the page shows «check your inbox» + «send again» to this address
        return JSONResponse({"detail": str(e), "email": e.email}, status_code=e.status)
    if result.get("requires_2fa"):
        return WebLoginOut(ok=False, requires_2fa=True, temp_token=result["temp_token"])
    set_auth_cookies(response, result)
    return WebLoginOut(ok=True)


@web_router.post("/login/2fa", response_model=WebLoginOut)
def web_login_2fa(request: Request, body: WebLogin2faIn, response: Response,
                  service: AuthService = Depends(get_auth_service)):
    temp_token = body.temp_token or request.cookies.get(TWO_FA_COOKIE) or ""
    set_auth_cookies(response, service.login_2fa(temp_token, body.code, _ip(request)))
    clear_2fa_cookie(response)
    return WebLoginOut(ok=True)


@web_router.post("/logout", response_model=OkOut)
def web_logout(request: Request, response: Response, service: AuthService = Depends(get_auth_service)):
    """Revoked on the server too: a copied refresh cookie stops working."""
    service.logout(request.cookies.get(REFRESH_COOKIE))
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
