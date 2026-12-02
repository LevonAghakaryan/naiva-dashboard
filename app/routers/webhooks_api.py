"""Meta → us. GET: subscription check; POST: events (signed with the app secret).
Configure in Meta: Use cases → Instagram API → API setup with Unified login → Configure webhooks."""
import json
import logging
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

from app.repositories.engine_repository import EngineRepository
from app.services import webhook_service
from core.config import settings
from core.database import SessionLocal

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)


@router.get("/webhooks/instagram")
def verify(request: Request):
    q = request.query_params
    expected = settings.meta_webhook_verify_token
    if q.get("hub.mode") == "subscribe" and expected and secrets.compare_digest(q.get("hub.verify_token") or "", expected):
        return PlainTextResponse(q.get("hub.challenge") or "")
    return Response(status_code=403)


def _store(body: dict) -> int:
    with SessionLocal() as db:
        return webhook_service.store_events(EngineRepository(db), body)


@router.post("/webhooks/instagram")
async def receive(request: Request):
    raw = await request.body()
    if not webhook_service.signature_ok(raw, request.headers.get("x-hub-signature-256")):
        log.warning("webhook with a wrong signature rejected")
        return Response(status_code=403)
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return Response(status_code=400)
    await run_in_threadpool(_store, body)
    webhook_service.wake()  # the worker processes it right away
    return Response(status_code=200)
