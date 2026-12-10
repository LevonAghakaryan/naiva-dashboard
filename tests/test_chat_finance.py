"""Chat ↔ finance link: the inbox chat's «Ֆինանսներ» modal adds transactions that land in /finance.

A transaction is tied to a chat contact through the contact's deal (transactions.deal_id → deals.contact_id).
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.dependencies import get_db
from app.main import app
from app.models import Contact, Conversation, Deal, IgAccount, User
from scripts.seed import seed
from tests.conftest import act_as


@pytest.fixture
def client(db):
    seed(db, date.today())
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    act_as(app, db)
    yield TestClient(app)
    app.dependency_overrides.clear()


def contact(db, name) -> tuple[int, int]:
    conv = next(c for c in db.scalars(select(Conversation)) if c.contact.name == name)
    return conv.contact_id, conv.id


def add(client, cid, **kw):
    body = {"type": "income", "amount": 150000, "date": date.today().isoformat(), "status": "pending",
            "contact_id": cid} | kw
    r = client.post("/api/finance/transactions", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_add_from_chat_shows_in_modal_and_finance_page(client, db):
    cid, conv = contact(db, "Sona Travel")
    empty = client.get(f"/api/finance/contacts/{cid}").json()
    assert empty["contact"]["name"] == "Sona Travel" and empty["pending"] == [] and empty["transactions"] == []
    assert empty["totals"] == {"income": 0, "expense": 0, "pending_income": 0, "pending_expense": 0}
    assert any(c["is_system"] for c in empty["categories"])

    tx = add(client, cid, title="2 stories")
    assert tx["contact"] == {"id": cid, "name": "Sona Travel", "username": tx["contact"]["username"],
                             "conversation_id": conv}
    add(client, cid, type="expense", amount=20000, status="done", title="Տաքսի")

    m = client.get(f"/api/finance/contacts/{cid}").json()
    assert m["totals"] == {"income": 0, "expense": 20000, "pending_income": 150000, "pending_expense": 0}
    assert [t["title"] for t in m["pending"]] == ["2 stories"]
    assert [t["amount"] for t in m["transactions"]] == [-20000]

    page = client.get("/api/finance/page").json()
    linked = [t for t in page["pending"]["items"] if t["contact"]]
    assert [t["contact"]["conversation_id"] for t in linked] == [conv]
    # one deal per contact, reused
    assert len(db.scalars(select(Deal).where(Deal.contact_id == cid)).all()) == 1


def test_confirm_and_edit_keep_the_link(client, db):
    cid, _ = contact(db, "City Mall")
    tx = add(client, cid)
    done = client.post(f"/api/finance/transactions/{tx['id']}/confirm").json()
    assert done["status"] == "done" and done["contact"]["id"] == cid
    # the finance page's edit form doesn't send contact_id — the link stays
    edited = client.put(f"/api/finance/transactions/{tx['id']}", json={
        "type": "income", "amount": 200000, "date": tx["date"], "status": "done"}).json()
    assert edited["amount"] == 200000 and edited["contact"]["id"] == cid
    m = client.get(f"/api/finance/contacts/{cid}").json()
    assert m["totals"]["income"] == 200000 and m["pending"] == []


def test_other_contacts_and_unknown_contact(client, db):
    a, _ = contact(db, "Sona Travel")
    b, _ = contact(db, "City Mall")
    add(client, a)
    assert client.get(f"/api/finance/contacts/{b}").json()["pending"] == []
    assert client.get("/api/finance/contacts/999999").status_code == 404
    r = client.post("/api/finance/transactions", json={
        "type": "income", "amount": 1, "date": date.today().isoformat(), "contact_id": 999999})
    assert r.status_code == 404


def test_contact_of_another_user_is_hidden(client, db, monkeypatch):
    from core.config import settings
    mine = db.scalars(select(IgAccount)).first()
    monkeypatch.setattr(settings, "instagram_account_id", mine.ig_user_id)  # keep the demo account current
    other = User(email="other@example.com", name="Other", password_hash="x")
    db.add(other)
    db.flush()
    acc = IgAccount(user_id=other.id, ig_user_id="999", username="other.acc", access_token="x")
    db.add(acc)
    db.flush()
    ct = Contact(ig_account_id=acc.id, ig_scoped_id="x1", name="Stranger")
    db.add(ct)
    db.commit()
    assert client.get(f"/api/finance/contacts/{ct.id}").status_code == 404


def test_deleting_contact_keeps_the_transaction(client, db):
    cid, _ = contact(db, "Sona Travel")
    tx = add(client, cid, status="done")
    deal = db.scalar(select(Deal).where(Deal.contact_id == cid))
    deal.contact_id = None  # what ON DELETE SET NULL does in MySQL
    db.commit()
    page = client.get("/api/finance/page").json()
    row = next(t for t in page["transactions"] if t["id"] == tx["id"])
    assert row["contact"] is None and row["amount"] == 150000
