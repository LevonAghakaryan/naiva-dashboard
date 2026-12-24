"""Fake Ameriabank vPOS for local work (AMERIA_FAKE=true): the same API paths and JSON fields as the
bank (app/integrations/payments/ameria.py talks to it unchanged), plus a card page with buttons
instead of a real card form. No money, no network.

Answers 404 unless AMERIA_FAKE=true. State lives in data/fake_ameria.json (survives restarts, so a
saved card can still be charged next "month"). Delete the file to start over.
"""
from __future__ import annotations

import html
import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from core.config import BASE_DIR, settings

router = APIRouter(prefix="/dev/ameria", include_in_schema=False)

STORE_PATH: Path = BASE_DIR / "data" / "fake_ameria.json"
_lock = threading.Lock()

TEST_CARD = "408306******7027"
# The card page's buttons: (outcome, label, ResponseCode the bank would give, message)
OUTCOMES = {
    "ok": ("Հաջող վճարում", "00", "Approved"),
    "funds": ("Մերժված. քարտում գումարը բավարար չէ", "0116", "Insufficient funds"),
    "3ds": ("3-D Secure-ը չանցավ (սխալ SMS կոդ)", "0151", "3-D Secure authentication failed"),
    "cancel": ("Չեղարկել և վերադառնալ", "0100", "Canceled by cardholder"),
}


def _enabled() -> None:
    if not settings.ameria_fake or settings.is_production:  # never on the live server
        raise HTTPException(404)


def _load() -> dict:
    try:
        return json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"payments": {}, "orders": {}, "bindings": {}}


def _save(state: dict) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STORE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def _credentials_ok(body: dict) -> bool:
    from app.integrations.payments import FAKE_CREDENTIALS
    expected = (settings.ameria_username, settings.ameria_password) if settings.ameria_username else FAKE_CREDENTIALS[1:]
    return (body.get("Username"), body.get("Password")) == expected


def _error(code: str, message: str) -> dict:
    return {"ResponseCode": code, "ResponseMessage": message}


def _details(p: dict) -> dict:
    state = p["state"]
    order_status = {"payment_started": "0", "payment_approved": "1", "payment_deposited": "2",
                    "payment_void": "3", "payment_refunded": "4", "payment_declined": "6"}[state]
    paid = state in ("payment_deposited", "payment_refunded")
    return {
        "Amount": p["amount"], "ApprovedAmount": p["amount"] if paid else 0,
        "DepositedAmount": p["amount"] if paid else 0, "Currency": p["currency"],
        "OrderID": p["order_id"], "PaymentID": p["id"], "PaymentState": state, "OrderStatus": order_status,
        "ResponseCode": p.get("response_code", "00" if paid else ""), "CardNumber": p.get("card"),
        "CardHolderID": p.get("card_holder_id"), "Description": p.get("message") or p["description"],
        "DateTime": p["created"], "Opaque": p.get("opaque"), "MerchantId": "FAKE", "TerminalId": "FAKE",
    }


def _new_payment(state: dict, body: dict, binding: bool) -> dict | str:
    """The new payment, or an error text (duplicate OrderID, bad currency)."""
    order_id = str(body.get("OrderID"))
    if order_id in state["orders"]:
        return "OrderID already used"
    if body.get("Currency") != "051":
        return "Only AMD (051) in the fake"
    p = {"id": str(uuid.uuid4()), "order_id": int(body["OrderID"]), "amount": float(body.get("Amount") or 0),
         "currency": "051", "description": str(body.get("Description") or ""), "back_url": body.get("BackURL"),
         "opaque": body.get("Opaque"), "card_holder_id": body.get("CardHolderID"), "binding": binding,
         "state": "payment_started", "created": datetime.now().isoformat(timespec="seconds")}
    state["payments"][p["id"]] = p
    state["orders"][order_id] = p["id"]
    return p


# ---------- API (same paths and fields as the bank) ----------

@router.post("/api/VPOS/InitPayment", dependencies=[Depends(_enabled)])
def init_payment(body: dict = Body(...)):
    if not _credentials_ok(body):
        return {"PaymentID": None, "ResponseCode": 0, "ResponseMessage": "Invalid credentials"}
    with _lock:
        state = _load()
        p = _new_payment(state, body, binding=False)
        if isinstance(p, str):
            return {"PaymentID": None, "ResponseCode": 0, "ResponseMessage": p}
        _save(state)
    return {"PaymentID": p["id"], "ResponseCode": 1, "ResponseMessage": "OK"}


@router.post("/api/VPOS/GetPaymentDetails", dependencies=[Depends(_enabled)])
def get_payment_details(body: dict = Body(...)):
    if not _credentials_ok(body):
        return _error("0101", "Invalid credentials")
    p = _load()["payments"].get(str(body.get("PaymentID")))
    return _details(p) if p else _error("0104", "Payment not found")


@router.post("/api/VPOS/GetPaymentId", dependencies=[Depends(_enabled)])
def get_payment_id(body: dict = Body(...)):
    if not _credentials_ok(body):
        return {"PaymentId": None, **_error("20", "Incorrect Username and Password")}
    # The real bank's answer for an unknown order is not documented; here: success without an id.
    return {"PaymentId": _load()["orders"].get(str(body.get("OrderID"))), **_error("00", "OK")}


@router.post("/api/VPOS/ConfirmPayment", dependencies=[Depends(_enabled)])
def confirm_payment(body: dict = Body(...)):
    if not _credentials_ok(body):
        return _error("0101", "Invalid credentials")
    with _lock:
        state = _load()
        p = state["payments"].get(str(body.get("PaymentID")))
        if not p or p["state"] != "payment_approved":
            return _error("0104", "Payment is not approved")
        p["state"] = "payment_deposited"
        _save(state)
    return _error("00", "OK")


@router.post("/api/VPOS/MakeBindingPayment", dependencies=[Depends(_enabled)])
def make_binding_payment(body: dict = Body(...)):
    if not _credentials_ok(body):
        return _error("0101", "Invalid credentials")
    with _lock:
        state = _load()
        binding = state["bindings"].get(str(body.get("CardHolderID")))
        if not binding or not binding.get("active"):
            return _error("0107", "Binding not found")
        p = _new_payment(state, body, binding=True)
        if isinstance(p, str):
            return _error("0108", p)
        p["card"] = binding["card"]
        if binding.get("renew") == "fail":
            p.update(state="payment_declined", response_code="0116", message="Insufficient funds")
        else:
            p.update(state="payment_deposited", response_code="00")
        _save(state)
    if binding.get("renew") == "lost":  # the money is taken, but the answer never arrives
        raise HTTPException(504)
    return {"PaymentID": p["id"], "ResponseCode": p["response_code"], "ResponseMessage": p.get("message") or "OK",
            "Amount": p["amount"], "OrderID": p["order_id"], "CardNumber": p["card"]}


@router.post("/api/VPOS/RefundPayment", dependencies=[Depends(_enabled)])
def refund_payment(body: dict = Body(...)):
    if not _credentials_ok(body):
        return _error("0101", "Invalid credentials")
    with _lock:
        state = _load()
        p = state["payments"].get(str(body.get("PaymentID")))
        if not p or p["state"] != "payment_deposited":
            return _error("0104", "Payment can't be refunded")
        p["state"] = "payment_refunded"
        _save(state)
    return _error("00", "OK")


@router.post("/api/VPOS/DeactivateBinding", dependencies=[Depends(_enabled)])
def deactivate_binding(body: dict = Body(...)):
    if not _credentials_ok(body):
        return _error("0101", "Invalid credentials")
    with _lock:
        state = _load()
        binding = state["bindings"].get(str(body.get("CardHolderID")))
        if binding:
            binding["active"] = False
            _save(state)
    return _error("00", "OK")


# ---------- the card page (stands in for the bank's form) ----------

@router.get("/Payments/Pay", dependencies=[Depends(_enabled)], response_class=HTMLResponse)
def pay_page(id: str, lang: str = "am"):  # noqa: A002 (the bank's parameter name)
    p = _load()["payments"].get(id)
    if not p or p["state"] != "payment_started":
        return HTMLResponse(_page("<p>Վճարումը չի գտնվել կամ արդեն ավարտված է։</p>"), status_code=404)
    buttons = "".join(
        f'<button name="outcome" value="{key}" class="{"ok" if key == "ok" else ""}">{html.escape(label)}</button>'
        for key, (label, _, _) in OUTCOMES.items())
    saved = ""
    if p.get("card_holder_id"):
        saved = """
        <label class="row">Ապագա ամսական գանձումները այս քարտից
          <select name="renew"><option value="ok">հաջող կլինեն</option>
          <option value="fail">կմերժվեն (գումարը բավարար չէ)</option>
          <option value="lost">կգանձվեն, բայց կապը կկտրվի</option></select>
        </label>"""
    body = f"""
      <p class="muted">Թեստային վճարման էջ · իրական գումար չի գանձվում</p>
      <h1>{p['amount']:,.0f} ֏</h1>
      <p>{html.escape(p['description'])}</p>
      <p class="muted">Պատվեր #{p['order_id']} · քարտ {TEST_CARD}</p>
      <form method="post" action="/dev/ameria/Payments/Pay">
        <input type="hidden" name="id" value="{html.escape(id)}">{saved}
        <div class="btns">{buttons}</div>
      </form>"""
    return HTMLResponse(_page(body))


@router.post("/Payments/Pay", dependencies=[Depends(_enabled)])
def pay_submit(id: str = Form(...), outcome: str = Form(...), renew: str = Form("ok")):  # noqa: A002
    if outcome not in OUTCOMES:
        raise HTTPException(422)
    _, code, message = OUTCOMES[outcome]
    with _lock:
        state = _load()
        p = state["payments"].get(id)
        if not p or p["state"] != "payment_started":
            raise HTTPException(404)
        p["response_code"] = code
        if outcome == "ok":
            p.update(state="payment_deposited", card=TEST_CARD)
            if p.get("card_holder_id"):
                state["bindings"][p["card_holder_id"]] = {"card": TEST_CARD, "active": True,
                                                          "renew": renew if renew in ("fail", "lost") else "ok"}
        else:
            p.update(state="payment_declined", message=message)
        _save(state)
    query = urlencode({"orderID": p["order_id"], "resposneCode": code, "paymentID": p["id"],
                       "opaque": p.get("opaque") or ""})
    sep = "&" if "?" in (p["back_url"] or "") else "?"
    return RedirectResponse(f"{p['back_url']}{sep}{query}", status_code=303)


def _page(body: str) -> str:
    return f"""<!doctype html><html lang="hy"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Fake Ameria vPOS</title>
<style>
 body{{font-family:system-ui,sans-serif;background:#f1f5f9;margin:0;display:grid;place-items:center;min-height:100vh}}
 main{{background:#fff;border-radius:16px;padding:28px;max-width:420px;width:calc(100% - 32px);
      box-shadow:0 10px 30px -12px rgba(0,0,0,.25)}}
 .tag{{display:inline-block;background:#fef3c7;color:#92400e;border-radius:99px;padding:4px 10px;font-size:12px;font-weight:600}}
 h1{{margin:10px 0 4px;font-size:32px}} .muted{{color:#64748b;font-size:14px}}
 .btns{{display:grid;gap:8px;margin-top:16px}}
 button{{padding:12px;border-radius:10px;border:1px solid #cbd5e1;background:#fff;font-size:15px;cursor:pointer;text-align:left}}
 button.ok{{background:#16a34a;color:#fff;border-color:#16a34a}}
 .row{{display:grid;gap:6px;margin-top:14px;font-size:14px}} select{{padding:8px;border-radius:8px}}
</style></head><body><main><span class="tag">FAKE AMERIA · TEST</span>{body}</main></body></html>"""
