"""DB queries for the finance page. Only SQL here — no percentages, labels or formatting.

Every query is scoped to one user. Date ranges are inclusive: start <= occurred_at <= end.
Status in the DB is 'paid' (done) or 'pending'.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import extract, func, select, update
from sqlalchemy.orm import Session, joinedload

from app.models import Category, Contact, Conversation, Deal, IgAccount, Transaction


class FinanceRepository:
    def __init__(self, db: Session):
        self.db = db

    # ---------- transactions ----------

    def month_transactions(self, user_id: int, start: date, end: date) -> list[Transaction]:
        """All transactions (done + pending) in the range, newest first."""
        return list(self.db.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category), joinedload(Transaction.deal))
            .where(Transaction.user_id == user_id, Transaction.occurred_at.between(start, end))
            .order_by(Transaction.occurred_at.desc(), Transaction.created_at.desc(), Transaction.id.desc())
        ))

    def sum_paid(self, user_id: int, type_: str, start: date, end: date) -> Decimal:
        return self.db.scalar(
            select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                Transaction.user_id == user_id,
                Transaction.type == type_,
                Transaction.status == "paid",
                Transaction.occurred_at.between(start, end),
            )
        ) or Decimal("0")

    def first_paid_date(self, user_id: int) -> date | None:
        return self.db.scalar(
            select(func.min(Transaction.occurred_at)).where(
                Transaction.user_id == user_id, Transaction.status == "paid")
        )

    def monthly_paid(self, user_id: int, start: date, end: date) -> list[tuple[int, int, str, Decimal]]:
        """(year, month, type, sum) for done transactions in the range."""
        year = extract("year", Transaction.occurred_at)
        month = extract("month", Transaction.occurred_at)
        rows = self.db.execute(
            select(year, month, Transaction.type, func.sum(Transaction.amount))
            .where(
                Transaction.user_id == user_id,
                Transaction.status == "paid",
                Transaction.occurred_at.between(start, end),
            )
            .group_by(year, month, Transaction.type)
        ).all()
        return [(int(r[0]), int(r[1]), r[2], r[3] or Decimal("0")) for r in rows]

    def get_transaction(self, user_id: int, tx_id: int) -> Transaction | None:
        return self.db.scalar(
            select(Transaction)
            .options(joinedload(Transaction.category), joinedload(Transaction.deal))
            .where(Transaction.id == tx_id, Transaction.user_id == user_id)
        )

    # ---------- chat contacts (a transaction is linked to a contact through a deal) ----------

    def get_contact(self, user_id: int, contact_id: int) -> Contact | None:
        """A contact of one of the user's Instagram accounts."""
        return self.db.scalar(
            select(Contact).join(IgAccount, IgAccount.id == Contact.ig_account_id)
            .where(Contact.id == contact_id, IgAccount.user_id == user_id)
        )

    def contact_deal(self, user_id: int, contact_id: int) -> Deal | None:
        return self.db.scalar(
            select(Deal).where(Deal.user_id == user_id, Deal.contact_id == contact_id).order_by(Deal.id.desc()).limit(1)
        )

    def contact_transactions(self, user_id: int, contact_id: int) -> list[Transaction]:
        """Every transaction (done + pending) linked to the contact, newest first."""
        deal_ids = select(Deal.id).where(Deal.user_id == user_id, Deal.contact_id == contact_id)
        return list(self.db.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category), joinedload(Transaction.deal))
            .where(Transaction.user_id == user_id, Transaction.deal_id.in_(deal_ids))
            .order_by(Transaction.occurred_at.desc(), Transaction.created_at.desc(), Transaction.id.desc())
        ))

    def contacts_with_conversation(self, contact_ids: set[int]) -> dict[int, tuple[Contact, int | None]]:
        """contact id → (contact, its conversation id) for the finance list's «@username» link."""
        if not contact_ids:
            return {}
        rows = self.db.execute(
            select(Contact, Conversation.id)
            .outerjoin(Conversation, Conversation.contact_id == Contact.id)
            .where(Contact.id.in_(contact_ids))
        ).all()
        return {ct.id: (ct, conv_id) for ct, conv_id in rows}

    # ---------- categories ----------

    def own_categories(self, user_id: int) -> list[Category]:
        return list(self.db.scalars(
            select(Category).where(Category.user_id == user_id).order_by(Category.id)
        ))

    def shared_categories(self) -> list[Category]:
        """Old default categories (user_id NULL) from db/schema.sql."""
        return list(self.db.scalars(select(Category).where(Category.user_id.is_(None))))

    def move_category(self, user_id: int, from_ids: list[int | None], type_: str, to_id: int) -> None:
        """Re-point the user's transactions of one type from some categories (None = no category) to another."""
        ids = [i for i in from_ids if i is not None]
        cond = Transaction.category_id.in_(ids) if ids else None
        if None in from_ids:
            cond = Transaction.category_id.is_(None) if cond is None else (cond | Transaction.category_id.is_(None))
        if cond is None:
            return
        self.db.execute(
            update(Transaction)
            .where(Transaction.user_id == user_id, Transaction.type == type_, cond)
            .values(category_id=to_id)
            .execution_options(synchronize_session=False)
        )

    # ---------- writes ----------

    def add(self, obj: Category | Deal | Transaction) -> None:
        self.db.add(obj)
        self.db.flush()

    def delete(self, obj: Category | Transaction) -> None:
        self.db.delete(obj)
        self.db.flush()

    def commit(self) -> None:
        self.db.commit()
