"""Passkeys (WebAuthn). Logic: app/services/passkey_service.py.

  GET    /auth/passkeys                      → the user's passkeys
  POST   /auth/passkeys/register/options     {password | code} → options for navigator.credentials.create
  POST   /auth/passkeys/register/verify      {credential, name} → saved
  DELETE /auth/passkeys/{id}
  POST   /auth/web/passkey/options           → options for navigator.credentials.get (login page)
  POST   /auth/web/passkey/verify            {credential} → login cookies
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth_cookies import set_auth_cookies
from app.dependencies import get_auth_service, get_current_active_user, get_db
from app.models import User
from app.repositories.auth_repository import AuthRepository
from app.services.auth_service import AuthService
from app.services.passkey_service import PasskeyService
from core.config import settings

router = APIRouter(tags=["auth"], include_in_schema=False)

CHALLENGE_COOKIE = "cr_webauthn"
COOKIE_MAX_AGE = 300


class PasskeyOut(BaseModel):
    id: int
    name: str
    created_at: datetime | None
    last_used_at: datetime | None


class ReauthIn(BaseModel):
    password: str | None = Field(default=None, max_length=128)
    code: str | None = Field(default=None, max_length=20)


class RegisterIn(BaseModel):
    credential: dict
    name: str = Field(default="Passkey", max_length=64)


class LoginIn(BaseModel):
    credential: dict


def _enabled() -> None:
    if not settings.passkeys_enabled:
        raise HTTPException(404)


def get_passkey_service(db: Session = Depends(get_db),
                        auth: AuthService = Depends(get_auth_service)) -> PasskeyService:
    return PasskeyService(AuthRepository(db), auth)


def _set_challenge(response: Response, value: str, path: str) -> None:
    response.set_cookie(CHALLENGE_COOKIE, value, max_age=COOKIE_MAX_AGE, httponly=True, samesite="strict",
                        secure=settings.cookie_secure, path=path)


def _clear_challenge(response: Response, path: str) -> None:
    response.delete_cookie(CHALLENGE_COOKIE, path=path, httponly=True, samesite="strict", secure=settings.cookie_secure)


REG_PATH, LOGIN_PATH = "/auth/passkeys/register", "/auth/web/passkey"


@router.get("/auth/passkeys", response_model=list[PasskeyOut], dependencies=[Depends(_enabled)])
def list_passkeys(user: User = Depends(get_current_active_user), service: PasskeyService = Depends(get_passkey_service)):
    return service.list(user)


@router.post("/auth/passkeys/register/options", dependencies=[Depends(_enabled)])
def register_options(body: ReauthIn, response: Response, user: User = Depends(get_current_active_user),
                     service: PasskeyService = Depends(get_passkey_service)):
    options, challenge = service.registration_options(user, body.password, body.code)
    _set_challenge(response, challenge, REG_PATH)
    return options


@router.post("/auth/passkeys/register/verify", response_model=PasskeyOut, dependencies=[Depends(_enabled)])
def register_verify(body: RegisterIn, request: Request, response: Response,
                    user: User = Depends(get_current_active_user),
                    service: PasskeyService = Depends(get_passkey_service)):
    pk = service.register(user, body.credential, body.name, request.cookies.get(CHALLENGE_COOKIE))
    _clear_challenge(response, REG_PATH)
    return pk


@router.delete("/auth/passkeys/{passkey_id}", status_code=204, dependencies=[Depends(_enabled)])
def delete_passkey(passkey_id: int, user: User = Depends(get_current_active_user),
                   service: PasskeyService = Depends(get_passkey_service)):
    service.delete(user, passkey_id)
    return Response(status_code=204)


@router.post("/auth/web/passkey/options", dependencies=[Depends(_enabled)])
def login_options(response: Response, service: PasskeyService = Depends(get_passkey_service)):
    options, challenge = service.login_options()
    _set_challenge(response, challenge, LOGIN_PATH)
    return options


@router.post("/auth/web/passkey/verify", dependencies=[Depends(_enabled)])
def login_verify(body: LoginIn, request: Request, response: Response,
                 service: PasskeyService = Depends(get_passkey_service)):
    tokens = service.login(body.credential, request.cookies.get(CHALLENGE_COOKIE))
    _clear_challenge(response, LOGIN_PATH)
    set_auth_cookies(response, tokens)
    return {"ok": True}
