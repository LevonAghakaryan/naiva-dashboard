"""«Նամակներ» API (creatorly-namakner-boter.md §7). No user auth yet: acts for the current account,
and every conversation is looked up within that account."""
from fastapi import APIRouter, Depends, Query, Response

from app.dependencies import get_inbox_service, require_connected_ig
from app.schemas.inbox import (
    ConversationDetail,
    ConversationList,
    ConversationPatch,
    DealOut,
    Filter,
    MessageOut,
    MessagesPage,
    SendIn,
    SuggestionsOut,
    SummaryOut,
)
from app.services.inbox_service import InboxService
from core.config import settings

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


@router.get("/conversations", response_model=ConversationList)
def conversations(filter: Filter = "all", q: str | None = Query(None, max_length=100), cursor: str | None = None,
                  svc: InboxService = Depends(get_inbox_service)):
    return svc.conversations(filter, q, cursor)


@router.get("/conversations/{conv_id}/messages", response_model=MessagesPage)
def messages(conv_id: int, cursor: str | None = None, svc: InboxService = Depends(get_inbox_service)):
    return svc.messages(conv_id, cursor)


@router.post("/conversations/{conv_id}/messages", response_model=MessageOut, status_code=201, dependencies=[Depends(require_connected_ig)])
def send(conv_id: int, body: SendIn, svc: InboxService = Depends(get_inbox_service)):
    return svc.send(conv_id, body.text)


@router.patch("/conversations/{conv_id}", response_model=ConversationDetail, dependencies=[Depends(require_connected_ig)])
def update(conv_id: int, body: ConversationPatch, svc: InboxService = Depends(get_inbox_service)):
    return svc.update(conv_id, body)


@router.post("/conversations/{conv_id}/read", status_code=204, dependencies=[Depends(require_connected_ig)])
def mark_read(conv_id: int, svc: InboxService = Depends(get_inbox_service)):
    svc.mark_read(conv_id)
    return Response(status_code=204)


@router.get("/conversations/{conv_id}/ai-suggestions", response_model=SuggestionsOut)
def suggestions(conv_id: int, svc: InboxService = Depends(get_inbox_service)):
    if not settings.ai_features:  # AI is «Շուտով» for now
        return SuggestionsOut(items=[])
    return SuggestionsOut(items=svc.suggestions(conv_id))


@router.post("/conversations/{conv_id}/deal", response_model=DealOut, dependencies=[Depends(require_connected_ig)])
def create_deal(conv_id: int, svc: InboxService = Depends(get_inbox_service)):
    return svc.create_deal(conv_id)


@router.get("/summary", response_model=SummaryOut)
def summary(svc: InboxService = Depends(get_inbox_service)):
    return svc.summary()
