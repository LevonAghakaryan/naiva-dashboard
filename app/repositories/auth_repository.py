from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.models import BackupCode, EmailToken, Passkey, RefreshToken, User


class AuthRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_user(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def get_by_username(self, username: str) -> User | None:
        return self.db.scalar(select(User).where(User.username == username))

    def get_by_email(self, email: str) -> User | None:
        return self.db.scalar(select(User).where(User.email == email))

    def get_by_google_sub(self, sub: str) -> User | None:
        return self.db.scalar(select(User).where(User.google_sub == sub))

    def taken(self, username: str, email: str) -> bool:
        return self.db.scalar(
            select(User.id).where(or_(User.username == username, User.email == email)).limit(1)
        ) is not None

    def add_user(self, user: User) -> None:
        self.db.add(user)
        self.db.flush()

    # ---------- backup codes
    def unused_backup_codes(self, user_id: int) -> list[BackupCode]:
        return list(self.db.scalars(
            select(BackupCode).where(BackupCode.user_id == user_id, BackupCode.used_at.is_(None))
        ))

    def replace_backup_codes(self, user_id: int, hashes: list[str]) -> None:
        self.delete_backup_codes(user_id)
        self.db.add_all(BackupCode(user_id=user_id, code_hash=h) for h in hashes)

    def delete_backup_codes(self, user_id: int) -> None:
        self.db.execute(delete(BackupCode).where(BackupCode.user_id == user_id))

    def mark_used(self, code: BackupCode) -> None:
        code.used_at = datetime.now()

    # ---------- email links (only the SHA-256 of a token is stored)
    def add_email_token(self, user_id: int, purpose: str, token_hash: str, expires_at: datetime) -> None:
        self.db.add(EmailToken(user_id=user_id, purpose=purpose, token_hash=token_hash, expires_at=expires_at))

    def get_email_token(self, token_hash: str) -> EmailToken | None:
        return self.db.scalar(select(EmailToken).where(EmailToken.token_hash == token_hash))

    def spend_email_tokens(self, user_id: int, purpose: str) -> None:
        """Every unused link of this kind stops working (a newer one replaces it, or one was used)."""
        self.db.execute(update(EmailToken).where(
            EmailToken.user_id == user_id, EmailToken.purpose == purpose, EmailToken.used_at.is_(None),
        ).values(used_at=datetime.now()))

    # ---------- refresh tokens (rotation; only the SHA-256 of the jti is stored)
    def add_refresh(self, row: RefreshToken) -> None:
        self.db.add(row)

    def get_refresh(self, jti_hash: str) -> RefreshToken | None:
        return self.db.scalar(select(RefreshToken).where(RefreshToken.jti_hash == jti_hash))

    def revoke_family(self, family: str) -> None:
        self.db.execute(update(RefreshToken).where(
            RefreshToken.family == family, RefreshToken.revoked_at.is_(None)).values(revoked_at=datetime.now()))

    def revoke_all_refresh(self, user_id: int) -> None:
        self.db.execute(update(RefreshToken).where(
            RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=datetime.now()))

    def delete_expired_refresh(self, user_id: int) -> None:
        self.db.execute(delete(RefreshToken).where(
            RefreshToken.user_id == user_id, RefreshToken.expires_at < datetime.now()))

    # ---------- passkeys
    def passkeys(self, user_id: int) -> list[Passkey]:
        return list(self.db.scalars(select(Passkey).where(Passkey.user_id == user_id).order_by(Passkey.id)))

    def get_passkey(self, user_id: int, passkey_id: int) -> Passkey | None:
        return self.db.scalar(select(Passkey).where(Passkey.user_id == user_id, Passkey.id == passkey_id))

    def passkey_by_credential(self, credential_id: str) -> Passkey | None:
        return self.db.scalar(select(Passkey).where(Passkey.credential_id == credential_id))

    def add_passkey(self, passkey: Passkey) -> None:
        self.db.add(passkey)

    def delete(self, obj) -> None:
        self.db.delete(obj)

    def commit(self) -> None:
        self.db.commit()
