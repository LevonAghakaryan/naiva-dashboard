"""GET /api/media/{post_id}/thumb — a post's cover from our server (see media_service)."""
from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.dependencies import get_current_ig_account, get_db
from app.models import IgAccount
from app.services.media_service import MediaService

router = APIRouter(prefix="/api/media", tags=["media"])


@router.get("/contacts/{contact_id}/avatar")
def avatar(contact_id: int, db: Session = Depends(get_db), account: IgAccount = Depends(get_current_ig_account)):
    got = MediaService(db, account).avatar(contact_id)
    if got is None:
        return Response(status_code=404)
    data, ctype = got
    return Response(content=data, media_type=ctype, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{post_id}/thumb")
def thumb(post_id: int, db: Session = Depends(get_db), account: IgAccount = Depends(get_current_ig_account)):
    got = MediaService(db, account).thumbnail(post_id)
    if got is None:
        return Response(status_code=404)
    data, ctype = got
    return Response(content=data, media_type=ctype, headers={"Cache-Control": "private, max-age=86400"})
