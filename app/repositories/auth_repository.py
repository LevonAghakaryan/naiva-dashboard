from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.models import BackupCode, User


class AuthRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_user(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def get_by_username(self, username: str) -> User | None:
        return self.db.scalar(select(User).where(User.username == username))

    def get_by_email(self, email: str) -> User | None:
        return self.db.scalar(select(User).where(User.email == email))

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

    def commit(self) -> None:
        self.db.commit()
