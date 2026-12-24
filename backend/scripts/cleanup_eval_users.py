"""CLI helper to remove or deactivate expired evaluation accounts safely.

Deletes expired eval users that have no orders or payments; deactivates expired eval
users that retain order/payment history so FK RESTRICT integrity is preserved.
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.auth.service import cleanup_expired_eval_accounts  # noqa: E402
from app.database.connection import get_session_factory  # noqa: E402


def main() -> None:
    session_factory = get_session_factory()
    with session_factory() as session:
        stats = cleanup_expired_eval_accounts(session)
    print("=== TWIGGY GENIE EVAL CLEANUP REPORT ===")
    print(f"Scanned expired eval users: {stats['scanned']}")
    print(f"Deleted (no orders/payments): {stats['deleted']}")
    print(f"Deactivated (history preserved): {stats['deactivated']}")


if __name__ == "__main__":
    main()
