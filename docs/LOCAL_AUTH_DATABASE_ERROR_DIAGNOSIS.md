# Local Auth Internal Database Error — Diagnosis Report

## 1. Exact Root Cause
The running local backend (`uvicorn app.main:app --reload --host 127.0.0.1 --port 8010`, PID `6076` / worker `17265`) auto-reloaded onto **Phase 10** code (branch `phase10/security-remediation`, HEAD `3c4f5fa`), which expects Alembic schema revision **`0006_phase10_audit_remediation`**.

However, `backend/.env` points `DATABASE_URL` at the **main Neon database**, which is still at Alembic revision **`0005_phase7_ops_delivery`** (intentionally left untouched during Phases 10 and 11).

Because of this schema-behind-code mismatch, **two separate queries executed by `POST /api/auth/login` fail with `ProgrammingError`**:
1. **Before user lookup:** `check_db_rate_limit()` queries/deletes `rate_limit_events` — **table does not exist**.
2. **During user lookup:** `login_user()` selects `User` including `users.eval_expires_at` — **column does not exist**.

Additionally, `sqlalchemy_exception_handler` in `backend/app/main.py` catches all `SQLAlchemyError` exceptions and returns a generic HTTP 500 (`"An internal database error occurred"`) **without logging the exception class or message server-side**, which hid the real `UndefinedTable` / `UndefinedColumn` errors from Uvicorn's logs.

---

## 2. Relevant Backend Errors (Redacted)

From live Uvicorn daemon log (`task-1255`, port `8010`):
```text
INFO:     Started server process [17265]
INFO:     Application startup complete.
INFO:     127.0.0.1:50708 - "OPTIONS /api/auth/login HTTP/1.1" 200 OK
INFO:     127.0.0.1:50708 - "POST /api/auth/login HTTP/1.1" 500 Internal Server Error
INFO:     127.0.0.1:50903 - "OPTIONS /api/auth/login HTTP/1.1" 200 OK
INFO:     127.0.0.1:50903 - "POST /api/auth/login HTTP/1.1" 500 Internal Server Error
```

From safe read-only SQLAlchemy probes against the exact same `DATABASE_URL`:
```text
=== PROBE 1: rate_limit_events (called FIRST in /api/auth/login) ===
EXC_TYPE: ProgrammingError
ORIG_TYPE: UndefinedTable
MESSAGE: relation "rate_limit_events" does not exist

=== PROBE 2: users.eval_expires_at (called SECOND in login_user) ===
EXC_TYPE: ProgrammingError
ORIG_TYPE: UndefinedColumn
MESSAGE: column users.eval_expires_at does not exist
```

---

## 3. Actual Database Identity (Redacted)
- **Provider:** Neon PostgreSQL (`postgresql` / `psycopg`)
- **Hostname:** `ep-small-grass-biajvh24-pooler.c-5.ap-southeast-1.aws.neon.tech`
- **Database name:** `neondb`
- **`APP_ENV`:** `development`
- **`AUTH_RATE_LIMIT_ENABLED`:** `True` (default)
- **Actual Alembic revision:** `0005_phase7_ops_delivery`
- **Expected Alembic revision:** `0006_phase10_audit_remediation`

*(Note: No credentials or full connection strings were printed or exposed.)*

---

## 4. Missing / Incompatible Schema Elements (`0005` vs `0006`)

| Entity | Expected by Phase 10 (`0006`) | Actual on Main DB (`0005`) | Impact |
|---|---|---|---|
| `rate_limit_events` | Table (`id`, `bucket`, `client_key`, `created_at`) | **MISSING** | Breaks `POST /api/auth/login`, `POST /api/auth/signup`, `POST /api/eval/token` immediately |
| `users.eval_expires_at` | Nullable indexed `TIMESTAMPTZ` column | **MISSING** | Breaks **every** ORM `select(User)` query (`/login`, `/signup`, `/me`, JWT dependency) |
| `refunds` | Table (+ unique/check/lease columns) | **MISSING** | Breaks order tracking, order list, cancel, reject, and payment endpoints |
| `refund_audit_logs` | Table | **MISSING** | Breaks refund obligation creation/dispatch |
| `delivery_partners.location_source`, `location_accuracy_meters`, `location_updated_at` | Columns + CHECK constraints | **MISSING** | Breaks delivery dashboard and tracking snapshots |

*(No other schema mismatches exist on `user_profiles`, `orders`, `payments`, or `deliveries`.)*

---

## 5. Exact Files / Functions Responsible
- `backend/app/auth/routes.py` (`login`, line ~54) — invokes `check_db_rate_limit(db, bucket="auth_login", ...)` **before** user lookup.
- `backend/app/auth/rate_limit.py` (`check_db_rate_limit`) — queries/deletes `rate_limit_events` (missing table).
- `backend/app/auth/service.py` (`login_user`) — runs `select(User).where(User.email == ...)` selecting `users.eval_expires_at` (missing column).
- `backend/app/main.py` (`sqlalchemy_exception_handler`, line ~116) — swallows the exception detail without server-side logging and returns generic `"An internal database error occurred"`.
- `backend/alembic/versions/0006_phase10_audit_remediation.py` — unapplied migration on the main Neon database.

---

## 6. Proposed Minimal Fix (Awaiting Approval)
1. **Back up / confirm a Neon restore point** for `ep-small-grass-biajvh24-pooler` / `neondb`.
2. **Apply the missing migration** to the main Neon database:
   ```bash
   cd backend
   .venv/bin/alembic upgrade head
   ```
   *(Target: `ep-small-grass-biajvh24-pooler` / `neondb`, upgrading `0005_phase7_ops_delivery -> 0006_phase10_audit_remediation`.)*
3. **Optional small observability improvement (recommended):** Log sanitized exception class + SQLAlchemy/orig error name (never credentials, SQL parameter values, or user passwords) inside `sqlalchemy_exception_handler` in `backend/app/main.py` so future schema mismatches print clearly in server logs while keeping the generic customer-facing message.
4. **Restart the local backend cleanly** (`port 8010`) and verify `/health`, login with the existing customer account, `/api/auth/me`, profile, order history, and invalid-credentials `401`.

**Why NOT disable `AUTH_RATE_LIMIT_ENABLED` as a workaround:** Even if rate limiting were turned off, login still crashes immediately on `users.eval_expires_at` (and orders/payments/delivery crash on `refunds` / `delivery_partners.location_source`).

---

## 7. Does the Fix Require a Migration?
- **Yes** — migration `0006_phase10_audit_remediation` is required to align the database with the Phase 10 code.
- **Affected database:** Main Neon DB (`ep-small-grass-biajvh24-pooler.c-5.ap-southeast-1.aws.neon.tech` / `neondb`).
- **Alternative (if you do NOT want to migrate the main DB yet):** Switch the local working tree back to `phase9/tracking-location-fixes` (`7ba9885`), which matches `0005_phase7_ops_delivery`.

**Status:** Diagnosis complete. **No code or database modifications have been made yet.** Waiting for your explicit approval before applying migration `0006` to the main Neon database (or switching branches).
