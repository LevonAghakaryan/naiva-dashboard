from typing import get_args

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.dependencies import get_competitor_service, require_connected_ig
from app.schemas.competitor import CollabIn, CompetitorIn, CompetitorsPageOut, Period
from app.services.competitor_service import CompetitorService

router = APIRouter(prefix="/api/competitors", tags=["competitors"])


@router.get("/page", response_model=CompetitorsPageOut)
def page(
    days: int = Query(30, description="7, 30 or 90"),
    quick: bool = Query(False, description="After an edit: no live Instagram call, answers at once"),
    service: CompetitorService = Depends(get_competitor_service),
):
    """You + competitors with the 6 compared metrics, and competitors' posts of the period."""
    if days not in get_args(Period):
        raise HTTPException(status_code=422, detail="days-ը պետք է լինի 7, 30 կամ 90")
    return service.page(days, quick)


@router.post("", status_code=201, dependencies=[Depends(require_connected_ig)])
def add(body: CompetitorIn, service: CompetitorService = Depends(get_competitor_service)):
    comp = service.add(body.username)
    return {"id": comp.id, "username": comp.username}


@router.put("/posts/{post_id}/collab", status_code=204, dependencies=[Depends(require_connected_ig)])
def set_collab(post_id: int, body: CollabIn, service: CompetitorService = Depends(get_competitor_service)):
    """Mark a competitor's post as a collab; optionally type its likes, comments and collaborators."""
    service.set_collab(post_id, body)
    return Response(status_code=204)


@router.delete("/{competitor_id}", status_code=204, dependencies=[Depends(require_connected_ig)])
def remove(competitor_id: int, service: CompetitorService = Depends(get_competitor_service)):
    service.remove(competitor_id)
    return Response(status_code=204)
