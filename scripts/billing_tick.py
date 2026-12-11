"""Run one billing round now (the same as the background worker), optionally "fast-forwarding" a user's
subscription to the end of its month first, to try the monthly charge locally without waiting.

Usage (run.py must be running when AMERIA_FAKE=true: the fake bank lives in the app):
  .venv\\Scripts\\python.exe scripts\\billing_tick.py
  .venv\\Scripts\\python.exe scripts\\billing_tick.py --end-period you@example.com

--end-period works only with AMERIA_FAKE=true (never moves dates of real subscriptions).
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.models import Subscription, User  # noqa: E402
from app.services import billing_worker  # noqa: E402
from core.config import settings  # noqa: E402
from core.database import SessionLocal  # noqa: E402


def end_period(email: str) -> bool:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.lower()))
        sub = db.scalar(select(Subscription).where(Subscription.user_id == user.id)) if user else None
        if sub is None:
            print(f"{email}: no subscription")
            return False
        now = datetime.now().replace(microsecond=0)
        sub.current_period_end = now - timedelta(seconds=1)
        if sub.next_retry_at:
            sub.next_retry_at = now - timedelta(seconds=1)
        db.commit()
        print(f"{email}: {sub.plan_code} period now ends {sub.current_period_end} (status {sub.status})")
        return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--end-period", metavar="EMAIL", help="move this user's period end (or retry time) to now")
    args = parser.parse_args()
    if not settings.billing_configured:
        print("Billing is not configured (AMERIA_FAKE or AMERIA_* in .env)")
        return 1
    if args.end_period:
        if not settings.ameria_fake:
            print("--end-period is only allowed with AMERIA_FAKE=true")
            return 1
        if not end_period(args.end_period):
            return 1
    print(billing_worker.run_once())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
