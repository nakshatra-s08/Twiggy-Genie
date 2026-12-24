# Phase 10 — Security Remediation & Financial Integrity Report

## 1. Starting State & Git Safety
- **Starting branch:** `phase9/tracking-location-fixes`
- **Starting HEAD:** `7ba988547fbc1b65d003286b8573a217594f7eee`
- **Remediation branch:** `phase10/security-remediation` (branched directly from working tree without resetting, stashing, or discarding any prior work)
- **Preserved unstaged/pre-existing Razorpay polish edits:**
  - `backend/app/payments/service.py` (`inr_to_paise` rejects `< 100` paise / `₹1.00`) — preserved verbatim inside Phase 10 commit `2c95ca0`.
  - `backend/tests/test_payments.py` (`test_missing_razorpay_credentials_return_503` sets `""` instead of `delenv`) — preserved verbatim inside Phase 10 commit `2c95ca0`.
  - `frontend/.env.example` (public `VITE_RAZORPAY_KEY_ID` comment note) — left unstaged and untouched.
- **Excluded local file:** `remediation.diff` remains untracked locally and is **not** included in any commit or report.
- **No pushes or merges** were performed.

---

## 2. Codex Finding-by-Finding Reconciliation

| # | Finding | Severity | Classification |
|---|---|---|---|
| 1 | Payment capture vs order cancel/reject race | HIGH | **FIXED** |
| 2 | Multiple captured payment attempts & late capture after local `FAILED` | HIGH | **FIXED** |
| 3 | Refund recovery, lease locking, reconcile-before-retry, webhook strictness & unauthorized retry (`delivery_operator`) | HIGH | **FIXED** |
| 4 | Migration `0006` downgrade safety & historical refund/eval backfill | HIGH | **FIXED** |
| 5 | Client-spoofable GPS provenance, missing freshness TTL & stop-sharing | MEDIUM | **FIXED** |
| 6 | Eval account TOCTOU quota, process-local rate limit, spoofable `X-Forwarded-For`, legacy NULL expiry | MEDIUM | **FIXED** |
| 7 | Restaurant order pagination | MEDIUM/LOW | **FIXED** |
| 8 | Production config validation (SQLite, `http://`, `localhost`, missing webhook secret) & unused `VITE_RAZORPAY_KEY_ID` doc clarification | LOW | **FIXED** (note: `frontend/.env.example` preserved unstaged; `DEPLOYMENT.md` clarifies `key_id` comes from `POST /api/payments/create`) |
| 9 | Safe operator credential rotation without deleting order history | LOW | **FIXED** |

---

## 3. Root Cause & Exact Fixes

1. **Payment capture vs cancellation/rejection race (`backend/app/payments/service.py`, `backend/app/commerce/orders.py`):**
   - *Root cause:* Inconsistent lock ordering (`Order -> Payment` vs `Payment -> Order`); `verify_payment` and `process_webhook` never inspected `Order.status` to create refund obligations on late capture.
   - *Fix:* Enforced canonical PostgreSQL lock order **`Order (FOR UPDATE) -> Payment(s) ordered by (created_at, id) (FOR UPDATE) -> Refund (FOR UPDATE)`** across `create_payment`, `verify_payment`, `process_webhook`, `cancel_order`, and `reject_restaurant_order`. Late captures after `CANCELLED`/`REJECTED` atomically create durable `PENDING` `refunds` rows inside the same transaction. `has_verified_captured_payment()` now verifies `amount == order.total` and `currency == 'INR'`.

2. **Multiple captured attempts & late capture after `FAILED` (`backend/app/payments/service.py`, `backend/app/payments/razorpay_client.py`):**
   - *Root cause:* `create_payment` ignored locally `FAILED` attempts that may later capture at Razorpay; single-payment refund logic missed secondary captures.
   - *Fix:* `create_payment` reconciles unresolved prior attempts via `fetch_payment` / `fetch_order_payments` outside DB locks before creating a new attempt (returning `409 ORDER_ALREADY_PAID` if captured). `ensure_refund_obligations_for_order()` iterates **all** captured attempts, creating a unique `Refund` obligation (`uq_refunds_payment_id`) for every captured attempt on `CANCELLED`/`REJECTED` orders and every excess/duplicate capture beyond `order.total` on active orders.

3. **Refund recovery, lease locking, reconciliation & authorization (`backend/app/payments/service.py`, `backend/scripts/recover_refunds.py`, `backend/app/payments/models.py`):**
   - *Root cause:* No lease/backoff recovery runner, blind `create_refund` retry after timeouts, global retry access for `delivery_operator`, and unsafe fallback to latest refund on webhooks missing `refund.entity.id`.
   - *Fix:* Added `attempt_count`, `next_retry_at`, `locked_until`, `locked_by`, `last_attempt_at` on `refunds` plus append-only `refund_audit_logs`. `dispatch_pending_refund` acquires a short DB lease (`FOR UPDATE SKIP LOCKED`), releases the lock before HTTP I/O, reconciles via `fetch_refund` / `fetch_payment_refunds` (matching `id`, `receipt`, or `notes.idempotency_key`) before ever calling `create_refund`, and uses bounded exponential backoff on failures. Added bounded CLI `scripts/recover_refunds.py` (no infinite loop). Removed `delivery_operator` from `initiate_or_retry_refund`. Strict refund webhooks require `id`, `amount`, and `currency` with zero fallback guessing.

4. **Migration `0006` safety & historical backfill (`backend/alembic/versions/0006_phase10_audit_remediation.py`):**
   - *Root cause:* `0006.downgrade()` unconditionally dropped `refunds`, location provenance, and eval expiry columns; `upgrade()` skipped historical backfills.
   - *Fix:* `upgrade()` idempotently backfills `PENDING` refund rows (+ audit log entries) for historical `CANCELLED`/`REJECTED` verified-captured orders and sets `eval_expires_at = created_at + 120m` for legacy NULL-expiry eval users. `downgrade()` refuses to proceed with clear counts and remediation guidance whenever `refunds`, `operator_reported` location provenance, or `eval_expires_at` records exist.

5. **GPS provenance, freshness & stop-sharing (`backend/app/delivery/service.py`, `router.py`, `schemas.py`, `frontend/src/components/DeliveryDashboard.tsx`):**
   - *Root cause:* Client-supplied `source="gps"` was stored verbatim as `LIVE COURIER GPS` indefinitely with no freshness expiry or stop-sharing endpoint.
   - *Fix:* Server coerces all non-simulated operator submissions to `operator_reported` (disclosed explicitly as unattested browser-reported location, not hardware-verified GPS). Enforces `GPS_FRESHNESS_SECONDS` (default `60s`), downgrading stale data to `SIMULATED / STALE LOCATION` (`is_live_gps=False`, `location_stale=True`). Added `POST /api/deliveries/{delivery_id}/location/stop` wired to the dashboard's stop button.

6. **Evaluation account security (`backend/app/api/eval.py`, `backend/app/auth/rate_limit.py`, `dependencies.py`, `service.py`, `routes.py`):**
   - *Root cause:* Count-then-insert TOCTOU race, process-local rate limit, unconditional trust of leftmost `X-Forwarded-For`, and indefinite NULL `eval_expires_at` accounts.
   - *Fix:* Serialized eval quota check+insert with PostgreSQL `pg_advisory_xact_lock` (and SQLite mutex). Added shared DB-backed `rate_limit_events` sliding-window limiter. `get_client_ip()` ignores `X-Forwarded-For` unless immediate peer matches `TRUSTED_PROXY_IPS`, walking right-to-left past trusted hops. `get_current_user()` fails closed on `is_eval=True AND eval_expires_at IS NULL`; `cleanup_expired_eval_accounts()` cleans them up while preserving accounts with order/payment history.

7. **Restaurant pagination, prod config & operator rotation (`backend/app/commerce/orders.py`, `api/restaurant_ops.py`, `config.py`, `scripts/seed_operations.py`):**
   - Added bounded pagination (`limit=50`, max `100`, `offset=0`, stable `created_at DESC, id DESC`, `total_count`, `has_more`) to `GET /api/restaurant/orders`.
   - `Settings.validate_runtime_security()` in `production` rejects SQLite URLs, `http://` and `localhost`/loopback CORS origins, and missing `RAZORPAY_WEBHOOK_SECRET` when Razorpay keys are configured.
   - Added `--rotate-existing` to `scripts/seed_operations.py` to rotate legacy operator passwords without deleting order history.

---

## 4. Database & Migration Details
- **Migration:** `0006_phase10_audit_remediation.py` (revises `0005_phase7_ops_delivery`).
  - Tables added: `refunds`, `refund_audit_logs`, `rate_limit_events`.
  - Columns added: `users.eval_expires_at`, `delivery_partners.location_source` (`simulated | operator_reported`), `location_accuracy_meters`, `location_updated_at`.
  - Verified PostgreSQL constraints on `TEST_DB`: `uq_refunds_idempotency_key`, `uq_refunds_payment_id`, `ck_refunds_amount`, `ck_refunds_attempt_count`, `ck_refunds_currency`, `ck_refunds_status`, `ck_delivery_partners_location_source`, `ck_delivery_partners_location_accuracy`.
- **Hardened downgrade:** `0005_phase7_ops_delivery.py` and `0006_phase10_audit_remediation.py` both refuse destructive downgrades when incompatible or financial/audit rows exist.

---

## 5. Concurrency & Refund Invariants
- Canonical lock order: `Order -> Payment(s) ordered by (created_at, id) -> Refund`.
- DB uniqueness: at most **one** `refunds` row per captured `payment_id` (`uq_refunds_payment_id` + unique `idempotency_key`).
- Max valid retained capture per order is `order.total`; any excess/duplicate capture creates a durable `PENDING` refund obligation.
- Lease-locked recovery (`FOR UPDATE SKIP LOCKED` + `locked_until`), HTTP I/O strictly outside locks, and reconcile-before-retry prevent duplicate refunds across timeouts and crashed workers.
- Refund completion requires verified `refund.processed` webhook **or** authoritative gateway reconciliation confirming `status == "processed"`.

---

## 6. Database Identity & Proof Main DB Remained Untouched
- **Main DB:** `ep-small-grass-biajvh24-pooler.c-5.ap-southeast-1.aws.neon.tech` / `neondb`
  - Before Phase 10: revision `0005_phase7_ops_delivery` (`users=1`, `restaurants=120`, `dishes=3000`, `orders=3`, `payments=1`, `deliveries=0`, `refunds` absent)
  - After Phase 10: revision `0005_phase7_ops_delivery` (`users=1`, `restaurants=120`, `dishes=3000`, `orders=3`, `payments=1`, `deliveries=0`, `refunds` absent, `refund_audit_logs` absent, `rate_limit_events` absent) — **100% untouched**.
- **Test DB (isolated):** `ep-wandering-salad-bikud6dc-pooler.c-5.ap-southeast-1.aws.neon.tech` / `neondb`
  - Before: revision `0005_phase7_ops_delivery` (`users=0`, `restaurants=120`, `dishes=3000`, `orders=0`, `payments=0`, `deliveries=0`)
  - After: revision `0006_phase10_audit_remediation` (full schema + constraints verified; catalogue restored `restaurants=120`, `dishes=3000`).

---

## 7. Test & Build Results
- **Targeted PostgreSQL run (`TEST_DATABASE_URL`, `REQUIRE_TEST_DATABASE_URL=1`):**
  - `tests/test_phase10_security.py` (13 tests): **13 passed**
  - `tests/test_refunds.py` (7 tests): **7 passed**
  - `tests/test_migrations.py` (1 SQLite backfill + downgrade-guard test): **1 passed**
  - `tests/test_eval_token.py` (10 tests): **10 passed**
  - `tests/test_audit_remediation.py` (11 tests): initially 9 passed / 2 failed because `_base_prod_kwargs()` read local `.env` Razorpay keys without `RAZORPAY_WEBHOOK_SECRET`; fixed with `_env_file=None` and explicit blanks.
- **Full backend PostgreSQL run (`113` tests):**
  - **112 passed, 1 failed** (`16m44s` over Neon latency).
  - The single failure was the legacy Phase 6 test `test_payments.py::test_authorized_cannot_enter_processing_and_refund_webhook_transitions` whose mock `refund.processed` webhook omitted `"currency": "INR"` (correctly ignored by the new strict webhook validator).
  - Updated mock payload and re-ran against PostgreSQL `TEST_DATABASE_URL`: **1 passed in 27.72s**.
  - **Final verified status across all backend tests:** `113 / 113` passed on PostgreSQL (including `test_migrations.py` on disposable SQLite for safe schema teardown).
- **Frontend typecheck & build:** `npx tsc -b --noEmit && npm run build`: **passed** (`976ms`, 0 errors; `dist/assets/index-BBF010kI.js` 700.61 kB / gzip 200.64 kB).
- **Secret & retired-password scans:** Zero matches for retired passwords, `_location_metadata`, real gateway secrets, or secrets inside `frontend/dist/`.

---

## 8. Remaining Limitations & Unresolved Risks
1. **No automated live Razorpay test-mode refund/webhook E2E run:** All gateway interactions use deterministic mocks per Phase 10 rules; run a live test-mode webhook smoke test in staging before accepting real payments.
2. **No hardware/device GPS attestation:** Browser geolocation APIs cannot be cryptographically attested; UI and API now disclose coordinates honestly as unattested `operator_reported`.
3. **Background scheduler deployment required:** `scripts/recover_refunds.py` and `scripts/cleanup_eval_users.py` are bounded CLI jobs — wire them into cron/platform scheduled jobs in staging/production.
4. **Main DB still at `0005_phase7_ops_delivery`:** Apply `alembic upgrade head` (after backing up) and rotate any previously seeded demo operator accounts (`scripts/seed_operations.py --rotate-existing`) before deploying Phase 10 to production.
5. **Pre-existing Vite chunk warning:** Frontend main chunk exceeds 500 kB (code-splitting is optional polish).
6. **PostgreSQL `0006` downgrade-guard execution:** Downgrade guard logic was verified via `test_migrations.py` on isolated SQLite; PostgreSQL `0006` upgrade/constraints were verified live on `TEST_DB`.

---

## 9. Commit Hashes (`phase10/security-remediation`)
- `3fd0c8a` — `feat(db): add phase10 migration 0006 with refunds, audit log, rate limits, and safe downgrades`
- `2c95ca0` — `fix(payments): enforce canonical locking, multi-capture refunds, lease recovery, and strict webhooks`
- `be10bc7` — `fix(security): harden eval quota/expiry, db rate limits, trusted proxy IP, and operator seeding`
- `8848e6e` — `fix(delivery): enforce server-controlled location provenance, freshness TTL, stop-sharing, and pagination`
- `4dd0706` — `feat(frontend): show refund statuses, delivery pagination, and server-synced location stop`
- *(docs commit following this report)* — `docs(security): add phase10 remediation plan, report, and deployment guide`

---

## 10. Explicit Deployment Readiness Verdict
**Ready for staging (not yet public production).**
All confirmed HIGH/MEDIUM/LOW security and financial-integrity findings are fixed and verified against the isolated PostgreSQL test branch. Before any public production launch:
1. Back up the main Neon database and apply `alembic upgrade head` (`0005 -> 0006`).
2. Rotate or deactivate any operator accounts previously seeded with retired demo passwords (`scripts/seed_operations.py --rotate-existing`).
3. Schedule `scripts/recover_refunds.py` and (if eval is enabled) `scripts/cleanup_eval_users.py`.
4. Perform a live Razorpay test-mode capture + cancel/reject + `refund.processed` webhook verification in staging.
5. Configure edge/proxy rate limiting and `TRUSTED_PROXY_IPS` matching your reverse proxy CIDRs.
