"""Background thread (started in the app lifespan when BILLING_WORKER=true): every few minutes runs
BillingService.tick() — unfinished payments, monthly charges, cancellations that reached their end."""
from __future__ import annotations

import logging
import threading

from core.database import SessionLocal

log = logging.getLogger(__name__)
_stop = threading.Event()


def run_once() -> dict:
    from app.dependencies import billing_service_for
    from app.integrations.payments import get_payment_provider

    with SessionLocal() as db:
        return billing_service_for(db, get_payment_provider()).tick()


def _loop(interval: float) -> None:
    log.info("billing worker started")
    _stop.wait(15)  # let the server start listening first (the fake bank lives in this same app)
    while not _stop.is_set():
        try:
            counts = run_once()
            if any(counts.values()):
                log.info("billing tick: %s", counts)
        except Exception:  # noqa: BLE001 — e.g. DB down; try again next round
            log.exception("billing tick failed")
        _stop.wait(interval)


def start_worker(interval: float) -> threading.Thread:
    _stop.clear()
    t = threading.Thread(target=_loop, args=(interval,), name="billing-worker", daemon=True)
    t.start()
    return t


def stop_worker() -> None:
    _stop.set()
