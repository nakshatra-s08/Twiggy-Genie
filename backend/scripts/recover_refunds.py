"""Bounded CLI worker to recover due PENDING/FAILED/stale-PROCESSING refund obligations.

Run via cron/systemd/scheduler (never an uncontrolled infinite loop):
    cd backend && .venv/bin/python -m scripts.recover_refunds --max-items 50
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import get_settings  # noqa: E402
from app.database.connection import get_session_factory  # noqa: E402
from app.payments.service import recover_pending_refunds  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Recover and reconcile outstanding refunds.")
    parser.add_argument("--max-items", type=int, default=50)
    parser.add_argument("--max-attempts", type=int, default=5)
    parser.add_argument(
        "--worker-id",
        type=str,
        default=f"recover-{socket.gethostname()[:24]}-{os.getpid()}",
    )
    args = parser.parse_args()

    settings = get_settings()
    session_factory = get_session_factory()
    with session_factory() as session:
        stats = recover_pending_refunds(
            session,
            settings,
            max_items=args.max_items,
            max_attempts=args.max_attempts,
            worker_id=args.worker_id,
        )

    print("=== TWIGGY GENIE REFUND RECOVERY REPORT ===")
    print(f"Scanned due refunds: {stats['scanned']}")
    print(f"Completed: {stats['completed']}")
    print(f"Processing: {stats['processing']}")
    print(f"Failed (scheduled for retry): {stats['failed']}")
    print(f"Skipped (locked/missing): {stats['skipped']}")


if __name__ == "__main__":
    main()
