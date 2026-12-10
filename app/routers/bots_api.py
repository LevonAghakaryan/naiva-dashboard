"""«Բոտեր» API (creatorly-namakner-boter.md §7). No user auth yet: acts for the current account,
and every automation is looked up within that account."""
from typing import Literal

from fastapi import APIRouter, Depends, Response

from app.dependencies import get_bots_service, require_connected_ig
from app.schemas.bots import (
    ActivateOut,
    AiSettingsIO,
    AiTestIn,
    AiTestOut,
    MediaPage,
    MetaOut,
    RuleCreate,
    RuleIn,
    RuleOut,
    RulesList,
    StatsOut,
)
from app.services.bots_service import BotsService

router = APIRouter(prefix="/api/bots", tags=["bots"])


@router.get("/meta", response_model=MetaOut)
def meta(svc: BotsService = Depends(get_bots_service)):
    return svc.meta()


@router.get("/rules", response_model=RulesList)
def rules(status: Literal["active", "off"] | None = None, svc: BotsService = Depends(get_bots_service)):
    return svc.rules(status)


@router.post("/rules", response_model=RuleOut, status_code=201, dependencies=[Depends(require_connected_ig)])
def create(body: RuleCreate, svc: BotsService = Depends(get_bots_service)):
    return svc.create(body.trigger_type, body.template)


@router.get("/rules/{rule_id}", response_model=RuleOut)
def rule(rule_id: int, svc: BotsService = Depends(get_bots_service)):
    return svc.rule(rule_id)


@router.put("/rules/{rule_id}", response_model=RuleOut, dependencies=[Depends(require_connected_ig)])
def update(rule_id: int, body: RuleIn, svc: BotsService = Depends(get_bots_service)):
    return svc.update(rule_id, body)


@router.post("/rules/{rule_id}/activate", response_model=ActivateOut, dependencies=[Depends(require_connected_ig)])
def activate(rule_id: int, svc: BotsService = Depends(get_bots_service)):
    return svc.activate(rule_id)


@router.post("/rules/{rule_id}/pause", response_model=RuleOut, dependencies=[Depends(require_connected_ig)])
def pause(rule_id: int, svc: BotsService = Depends(get_bots_service)):
    return svc.pause(rule_id)


@router.post("/rules/{rule_id}/duplicate", response_model=RuleOut, status_code=201, dependencies=[Depends(require_connected_ig)])
def duplicate(rule_id: int, svc: BotsService = Depends(get_bots_service)):
    return svc.duplicate(rule_id)


@router.delete("/rules/{rule_id}", status_code=204, dependencies=[Depends(require_connected_ig)])
def delete(rule_id: int, svc: BotsService = Depends(get_bots_service)):
    svc.delete(rule_id)
    return Response(status_code=204)


@router.get("/media", response_model=MediaPage)
def media(kind: Literal["posts", "stories"] = "posts", cursor: str | None = None, limit: int = 12,
          svc: BotsService = Depends(get_bots_service)):
    return svc.media(kind, cursor, max(1, min(limit, 48)))


@router.get("/stats", response_model=StatsOut)
def stats(range: Literal["today", "7d"] = "today", svc: BotsService = Depends(get_bots_service)):
    return svc.stats(range)


@router.get("/ai-settings", response_model=AiSettingsIO)
def ai_settings(svc: BotsService = Depends(get_bots_service)):
    return svc.ai_settings()


@router.put("/ai-settings", response_model=AiSettingsIO, dependencies=[Depends(require_connected_ig)])
def save_ai_settings(body: AiSettingsIO, svc: BotsService = Depends(get_bots_service)):
    return svc.save_ai_settings(body)


@router.post("/ai-settings/test", response_model=AiTestOut, dependencies=[Depends(require_connected_ig)])
def ai_test(body: AiTestIn, svc: BotsService = Depends(get_bots_service)):
    return svc.ai_test(body.question)
