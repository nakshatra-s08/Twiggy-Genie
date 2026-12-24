# Phase 10 — Security Remediation Plan

- **Starting branch:** `phase9/tracking-location-fixes`
- **Starting HEAD:** `7ba988547fbc1b65d003286b8573a217594f7eee`
- **Dedicated remediation branch:** `phase10/security-remediation`
- **Preserved unstaged Razorpay files:** `backend/app/payments/service.py`, `backend/tests/test_payments.py`, `frontend/.env.example`
- **Excluded local file:** `remediation.diff` (kept locally, never staged or committed)
- **Database baseline (read-only):**
  - Main DB (`ep-small-grass-biajvh24-pooler` / `neondb`): revision `0005_phase7_ops_delivery` (`users=1`, `restaurants=120`, `dishes=3000`, `orders=3`, `payments=1`, `deliveries=0`, `refunds` absent) — **MUST NOT BE TOUCHED**.
  - Test DB (`ep-wandering-salad-bikud6dc-pooler` / `neondb`): revision `0005_phase7_ops_delivery` (`users=0`, `restaurants=120`, `dishes=3000`, `orders=0`, `payments=0`, `deliveries=0`, `refunds` absent) — **ISOLATED**.

---

## Finding Reconciliation

### 1. [HIGH] Payment Capture vs Order Cancellation / Rejection Race
- **Files / functions:** `backend/app/commerce/orders.py` (`cancel_order`, `reject_restaurant_order`), `backend/app/payments/service.py` (`verify_payment`, `process_webhook`, `record_pending_refund_if_captured`).
- **Verdict:** **CONFIRMED.**
- **Root cause:**
  - `cancel_order` / `reject_restaurant_order` lock `Order`, check captured payments, and commit without locking `Payment` rows.
  - `verify_payment` locks `Payment` first, then reads `Order` unlocked without creating a refund if `Order.status IN ('CANCELLED', 'REJECTED')`.
  - `process_webhook` locks `Payment` only and never inspects `Order.status` or creates a refund on late capture (`payment.captured` / `order.paid`).
  - Lock acquisition order is inconsistent (`Order -> Payment` vs `Payment -> Order`), creating both a lost-refund race and potential deadlock.
- **Proposed fix:**
  - Enforce a strict canonical lock order everywhere on PostgreSQL: **`Order` (`FOR UPDATE`) → `Payment` (`FOR UPDATE`, ordered by `created_at, id`) → `Refund` (`FOR UPDATE`)**.
  - On `verify_payment` and `process_webhook` (`payment.captured`, `order.paid`), after locking `Order` then `Payment`, atomically call `ensure_refund_obligations_for_order(session, order=order, ...)` if `order.status IN ('CANCELLED', 'REJECTED')` **inside the same DB transaction**.
  - In `cancel_order` and `reject_restaurant_order`, lock `Order` then all `Payment` rows for the order, commit `CANCELLED`/`REJECTED` + durable `PENDING` refund rows atomically, then dispatch refunds post-commit.
  - Validate `has_verified_captured_payment()` checks `Payment.order_id == order_id`, `status == 'CAPTURED'`, `signature_verified IS TRUE`, `amount == order.total`, `currency == 'INR'`.
- **Migration required:** No extra table; adds `refunds` unique constraint on `payment_id` (see #2 and #4 below) via `0007_phase10_security_hardening.py` (keeping `0006` clean or hardening `0006` directly since `0006` has not yet been applied to main DB — **we will harden `0006_phase10_audit_remediation.py` directly** AND verify on isolated test DB!).
- **Tests:** Concurrent PostgreSQL thread tests for `capture vs cancel`, `capture vs reject`, late webhook capture after cancellation, and invalid-amount capture rejected by payment gate.

### 2. [HIGH] Multiple Captured Payment Attempts / Late Capture After Local FAILED
- **Files / functions:** `backend/app/payments/service.py` (`create_payment`, `record_pending_refund_if_captured`, `get_primary_payment_for_order`, `verify_payment`, `process_webhook`).
- **Verdict:** **CONFIRMED.**
- **Root cause:**
  - `create_payment` only checks local `Payment` rows (`CAPTURED` / `REFUNDED` / `CREATED` / `PENDING`). A locally `FAILED` attempt is never reconciled with Razorpay before issuing a new attempt.
  - `record_pending_refund_if_captured` calls `get_primary_payment_for_order()` (single row!), so if two attempts are genuinely `CAPTURED` for one order, the second captured attempt gets **no** refund obligation.
  - `Refund` has unique `idempotency_key` (`refund_{payment.id}`), not a DB-level unique constraint on `payment_id` (defense-in-depth).
- **Proposed fix:**
  - In `create_payment`, reconcile any unresolved local `FAILED`/`CREATED`/`PENDING`/`AUTHORIZED` attempts that already have a `gateway_payment_id` or via `client.fetch_order_payments(gateway_order_id)` **outside** long locks (best-effort; never block if gateway is temporarily unreachable on read, or fail safely with clear error when already captured at gateway). If any attempt is discovered `captured` at Razorpay (matching amount/currency/order), persist it as `CAPTURED`, reconcile excess captures, and block creating a redundant attempt with `409 ORDER_ALREADY_PAID`.
  - Replace single-payment refund logic with `ensure_refund_obligations_for_order()`:
    - On `CANCELLED` / `REJECTED` orders: **every** verified `CAPTURED` payment attempt (not yet `REFUNDED`) gets its own unique `Refund` row (`unique(payment_id)`).
    - On active orders (`PLACED` / `ACCEPTED` / etc.): keep the earliest verified `CAPTURED` payment (up to `order.total` — max valid captured amount is `order.total`); create a unique `Refund` row (`initiated_by="overpayment_duplicate_capture"`) for **every** additional/excess captured attempt!
  - Add `UniqueConstraint("payment_id", name="uq_refunds_payment_id")` on `refunds` (plus unique `idempotency_key`).
- **Migration required:** Yes (update `0006` + `payments/models.py`).
- **Tests:** Late capture after local `FAILED`, retry reconciliation blocking duplicate order creation when gateway already captured, two simultaneously captured attempts producing exactly one retained payment + one excess refund obligation, DB uniqueness constraint enforcement.

### 3. [HIGH] Refund Recovery, Crash-Safety, Lease Locking, Reconciliation & Authorization
- **Files / functions:** `backend/app/payments/service.py` (`dispatch_pending_refund`, `initiate_or_retry_refund`, `process_webhook`), `backend/app/payments/models.py` (`Refund`), `backend/app/payments/razorpay_client.py`.
- **Verdict:** **CONFIRMED.**
- **Root cause:**
  - `PENDING` refunds have no recovery worker / CLI command and no DB-backed lease (`locked_until`, `attempt_count`, `next_retry_at`, `last_error`).
  - `dispatch_pending_refund` blindly calls `client.create_refund()` on `FAILED` retry without first reconciling with Razorpay (`fetch_refund` or `fetch_payment_refunds` by `receipt`/`idempotency_key`).
  - `initiate_or_retry_refund` grants global financial retry authority to `actor.role == "delivery_operator"`.
  - `process_webhook` lines 961-966 falls back to the **latest** refund on `payment.id` when `gw_refund_id` is missing or unrecognized, risking binding a webhook to the wrong refund or mis-reconciling.
- **Proposed fix:**
  - Add recovery/audit columns to `refunds`: `attempt_count` (`Integer`, default `0`), `next_retry_at` (`DateTime(tz)` nullable), `locked_until` (`DateTime(tz)` nullable), `locked_by` (`String(64)` nullable), `last_attempt_at` (`DateTime(tz)` nullable).
  - Add `refund_events` audit table (or append-only `refund_audit_logs`: `id`, `refund_id`, `from_status`, `to_status`, `actor`, `reason`, `error_code`, `created_at`) to preserve complete attempt/transition history.
  - Add `fetch_payment_refunds(payment_id: str) -> list[GatewayRefund]` to `RazorpayClientProtocol` and `RazorpayHttpClient` (`GET /payments/{payment_id}/refunds`).
  - Rewrite `dispatch_pending_refund` with:
    1. Atomic DB lease claim (`SELECT ... FOR UPDATE SKIP LOCKED` on Postgres + `locked_until` lease expiry so crashed workers are safely recovered).
    2. **Gateway reconciliation before retrying** whenever `attempt_count > 0` or `gateway_refund_id` is set: check `fetch_refund` / `fetch_payment_refunds` matching `id == gateway_refund_id` OR `receipt == expected_receipt` OR `notes.idempotency_key == idempotency_key`. Never blindly issue a duplicate `POST /refund`!
    3. Gateway timeouts / network errors keep refund recoverable (`status="FAILED"` with incremented `attempt_count`, bounded exponential `next_retry_at`, sanitized `last_error`; never falsely mark completed).
    4. Only verified `refund.processed` webhook **or** authoritative gateway reconciliation confirming `status == "processed"` (matching `payment_id`, `amount_paise`, `currency`, `receipt`/id) marks `Refund -> COMPLETED` and `Payment -> REFUNDED`.
  - Add bounded recovery runner `recover_pending_refunds(session, settings, max_items=50, worker_id=...)` and CLI `backend/scripts/recover_refunds.py` (documented in `DEPLOYMENT.md`; no uncontrolled infinite loop).
  - **Authorization fix:** Remove `delivery_operator` from `initiate_or_retry_refund`! Strictly allow only owning customer (`payment.user_id == actor.id`) or owning restaurant operator (`actor.role == "restaurant_operator" and actor.restaurant_id == order.restaurant_id`).
  - **Webhook strictness:** For `refund.*` webhooks, require a non-empty `gw_refund_id`, `amount_paise`, and `currency` (no silent fallback to "latest refund" when `gw_refund_id` is missing; reject/ignore cleanly with warning). Also verify `refund_row.gateway_refund_id == gw_refund_id` strictly (or match only when a single unattached `PENDING`/`PROCESSING` row for that exact payment matches AND `receipt`/amount match).
- **Migration required:** Yes (update `0006` + `payments/models.py`).
- **Tests:** Crash/stale-lease recovery, ambiguous timeout followed by `fetch_payment_refunds` reconciliation (verifying zero duplicate `create_refund`), `delivery_operator` denied `404`/`403` on manual refund retry, missing/unmatched `gw_refund_id` webhook ignored, bounded retry backoff, audit log entries written.

### 4. [HIGH] Migration 0006 Downgrade Safety & Historical Refund Backfill
- **Files / functions:** `backend/alembic/versions/0006_phase10_audit_remediation.py`.
- **Verdict:** **CONFIRMED.**
- **Root cause:**
  - `0006.downgrade()` unconditionally drops `refunds`, `users.eval_expires_at`, and `delivery_partners.location_*` columns — destroying unresolved refund obligations, GPS provenance, and eval expiry metadata with zero guard.
  - `0006.upgrade()` does not backfill missing `PENDING` refund rows for historical `CANCELLED`/`REJECTED` orders with verified `CAPTURED` payments, nor backfill expiry for legacy `is_eval=true` users with `eval_expires_at IS NULL`.
- **Proposed fix:**
  - In `0006.upgrade()`:
    1. Idempotently insert `PENDING` `refunds` rows for any historical `CANCELLED`/`REJECTED` orders with verified `CAPTURED` payments missing a refund row (matching `idempotency_key = 'refund_' || payment.id` / `ON CONFLICT DO NOTHING` / existence check).
    2. Idempotently set `eval_expires_at = NOW()` (immediately expired) or configurable grace (let's use `created_at + interval` / safe `NOW()` so legacy NULL eval accounts cannot persist indefinitely while preserving accounts with order/payment history via cleanup script deactivation!). Specifically, setting `eval_expires_at = COALESCE(eval_expires_at, created_at + 120 minutes)` makes legacy eval users created long ago immediately expired while respecting the documented TTL policy.
  - In `0006.downgrade()`:
    - Count rows in `refunds` (any unresolved `PENDING`/`PROCESSING`/`FAILED` or ANY `refunds` financial history), count `delivery_partners` with `location_source = 'gps'` or non-null `location_updated_at`, and count `users` with `is_eval = true AND eval_expires_at IS NOT NULL`.
    - Raise a clear `RuntimeError` with exact counts and remediation steps (archive/export before downgrade) instead of silently destroying financial or security audit data.
- **Migration required:** Yes (editing `0006` before it is applied to any real database).
- **Tests:** Isolated PostgreSQL test verifying `0005 → 0006` upgrade with pre-existing cancelled-paid order & NULL-expiry eval user performs idempotent backfill, and `0006 → 0005` downgrade fails safely when `refunds` / GPS / eval-expiry data exists, succeeding only when empty.

### 5. [MEDIUM] Client-Spoofable GPS Provenance & Missing Freshness / Stop-Sharing
- **Files / functions:** `backend/app/delivery/service.py` (`update_operator_delivery_location`, `build_order_tracking_snapshot`, `_partner_view`), `backend/app/delivery/router.py`, `backend/app/delivery/schemas.py`, `frontend/src/components/DeliveryDashboard.tsx`.
- **Verdict:** **CONFIRMED.**
- **Root cause:**
  - `POST /api/deliveries/{delivery_id}/location` blindly copies client-supplied `source="gps"` to `partner.location_source`, causing `build_order_tracking_snapshot` to emit `LIVE COURIER GPS` (`is_live_gps=True`) indefinitely even if the coordinates are fake or stale.
  - There is no server-side freshness TTL on `location_updated_at` and no endpoint to clear live sharing when the operator stops geolocation.
  - Note: true hardware/device attestation does not exist for browser geolocation APIs; we must not claim it does!
- **Proposed fix:**
  - Replace client-controlled `"gps"` trust with honest server-controlled provenance:
    - Accept operator updates as `operator_reported` (never mark unattested browser coordinates as cryptographically verified hardware GPS).
    - Update `location_source` CHECK constraint to `('simulated', 'operator_reported')` (mapping legacy/input `"gps"` on the API schema cleanly to server-assigned `"operator_reported"` — rejecting spoofed provenance flags!).
    - Enforce freshness setting `gps_freshness_seconds: int = 60` (`GPS_FRESHNESS_SECONDS`). Compute `is_live_location = (location_source == 'operator_reported' and location_updated_at is not None and (now - location_updated_at).total_seconds() <= gps_freshness_seconds and delivery.status in ACTIVE_DELIVERY_STATUSES)`.
    - If stale, automatically fall back to `tracking_mode_label = "SIMULATED / STALE LOCATION"` (`is_live_gps = False`, `location_stale = True`, honest disclosure: `"Last operator-reported location is stale — not verified hardware GPS."`).
    - When fresh, show `tracking_mode_label = "OPERATOR-REPORTED LOCATION (UNATTESTED)"` (`is_live_gps = True`, honest disclosure: `"Browser-reported operator location (unattested, not hardware-verified GPS)."`).
    - Add `POST /api/deliveries/{delivery_id}/location/stop` (scoped to `delivery_operator` + active delivery) which clears `location_source = "simulated"`, `location_accuracy_meters = None`, `location_updated_at = now` and publishes SSE update. Wire `DeliveryDashboard.tsx` `stopGpsWatch` to call it!
    - Keep authorization strictly scoped to `delivery_operator` and active delivery; SSE emits sanitized fields only (never partner phone or internal tokens).
- **Migration required:** Yes (in `0006`: `location_source IN ('simulated', 'operator_reported')`).
- **Tests:** Spoofed `source="gps"` never produces un-disclosed hardware-GPS claim; stale `location_updated_at` expires live status; stop-sharing clears server state; completed/inactive delivery rejects updates; unauthorized customer rejected.

### 6. [MEDIUM] Evaluation Account Security (Atomic Quota, DB Rate Limit, Trusted Proxy, Legacy NULL Expiry)
- **Files / functions:** `backend/app/api/eval.py`, `backend/app/auth/rate_limit.py`, `backend/app/auth/service.py`, `backend/app/auth/dependencies.py`, `backend/app/config.py`.
- **Verdict:** **CONFIRMED.**
- **Root cause:**
  - `active_eval_count = SELECT COUNT(...)` followed by `INSERT` is a classic TOCTOU race under concurrent requests.
  - `SlidingWindowRateLimiter` is process-local (ineffective across multiple workers).
  - `get_client_ip()` blindly trusts the leftmost `X-Forwarded-For` header from any client, enabling trivial IP-spoof bypass.
  - `get_current_user()` and `eval.py` allow `is_eval=True AND eval_expires_at IS NULL` to stay active indefinitely.
- **Proposed fix:**
  - **Atomic quota enforcement:** On PostgreSQL, serialize eval-account creation inside a transaction using `pg_advisory_xact_lock(<constant_int64>)` (and a process mutex fallback on SQLite) before counting active eval accounts and inserting the new row — guaranteeing concurrent requests can **never** exceed `EVAL_MAX_ACCOUNTS`.
  - **DB-backed rate-limit option:** Add `rate_limit_events` table (`id`, `bucket`, `client_key`, `created_at` indexed on `(bucket, client_key, created_at)`) in `0006` and implement `DbRateLimiter` used across workers (falling back to single-row insert + window count + periodic pruning). Zero Redis dependency!
  - **Trusted proxy configuration:** Add `trusted_proxy_ips: str = ""` (`TRUSTED_PROXY_IPS`) setting. `get_client_ip(request, settings)` **ignores `X-Forwarded-For` completely** unless `request.client.host` is in `trusted_proxy_ips` (comma-separated IPs/CIDRs). When trusted, walk from right-to-left skipping trusted hops to select the real client IP!
  - **Legacy NULL expiry:** In `0006.upgrade()`, backfill `eval_expires_at` for all existing `is_eval=true AND eval_expires_at IS NULL`. In `get_current_user()`, reject `is_eval=True AND eval_expires_at IS NULL` (fail-closed!). In `cleanup_expired_eval_accounts()`, also scan `is_eval=True AND eval_expires_at IS NULL` and deactivate (if orders/payments exist) or delete (if none).
- **Migration required:** Yes (in `0006`: `rate_limit_events` table + legacy `eval_expires_at` backfill).
- **Tests:** Concurrent PostgreSQL eval creation hitting exact `EVAL_MAX_ACCOUNTS`, DB rate limiter enforcement across fresh instances, spoofed `X-Forwarded-For` ignored when proxy not trusted, trusted proxy extracts correct client IP right-to-left, legacy NULL `eval_expires_at` rejected and cleaned up while preserving users with orders/payments.

### 7. [MEDIUM/LOW] Restaurant Order Pagination, Production Config & Docs Cleanup
- **Files / functions:** `backend/app/commerce/orders.py` (`list_restaurant_orders`), `backend/app/commerce/schemas.py` (`OrderListResult`), `backend/app/api/restaurant_ops.py`, `backend/app/config.py`, `frontend/.env.example`, `DEPLOYMENT.md`, `README.md`.
- **Verdict:** **CONFIRMED.**
- **Root cause:**
  - `GET /api/restaurant/orders` returns all rows unbounded with no `limit`/`offset` and no tie-breaker on `created_at DESC` ordering.
  - `Settings.validate_runtime_security()` in `production` does not reject `sqlite://` URLs, `http://` CORS origins, or `localhost` / `127.0.0.1` CORS origins.
  - `frontend/.env.example` and `DEPLOYMENT.md` document `VITE_RAZORPAY_KEY_ID`, which the frontend does not actually read (it receives `key_id` from `POST /api/payments/create`). We will preserve the comment note in `frontend/.env.example` per the preservation constraint? Wait: instruction explicitly says: *"Three previously existing unstaged Razorpay polish files must be preserved: `backend/app/payments/service.py`, `backend/tests/test_payments.py`, `frontend/.env.example`"* AND *"Remove or correct the unused `VITE_RAZORPAY_KEY_ID` documentation if the frontend actually obtains the public key from the payment-create response."* So we clarify it accurately in `DEPLOYMENT.md` (and note `frontend/.env.example` stays preserved without reverting its unstaged change, clearly explaining it is unused because `key_id` comes from `POST /api/payments/create`). Wait — actually correcting the comment inside `frontend/.env.example` vs preserving it: keeping the exact unstaged `frontend/.env.example` file untouched preserves the user's explicit instruction while documenting in `DEPLOYMENT.md` and the report that the frontend fetches `key_id` dynamically from `POST /api/payments/create`!
- **Proposed fix:**
  - Add `limit: int = Query(default=50, ge=1, le=100)` and `offset: int = Query(default=0, ge=0)` to `GET /api/restaurant/orders`, stable ordering `Order.created_at.desc(), Order.id.desc()`, and backwards-compatible `total_count`, `limit`, `offset`, `has_more` on `OrderListResult`.
  - In `Settings.validate_runtime_security()` when `app_env == "production"`:
    - Reject SQLite `DATABASE_URL` (`sqlite`).
    - Require `https://` scheme and reject `localhost`, `127.0.0.1`, `::1`, or `*` in every `CORS_ORIGINS` entry.
    - Require non-empty `RAZORPAY_WEBHOOK_SECRET` if Razorpay keys are configured.
  - Add safe password rotation CLI support in `backend/scripts/seed_operations.py` (`--rotate-existing`) so previously seeded demo accounts with retired passwords can be rotated cleanly without deleting order history.
- **Migration required:** No.
- **Tests:** Restaurant pagination limits/offsets/max-cap/stable-ordering/authorization; prod config rejects SQLite, `http://`, `localhost`, missing webhook secret when Razorpay keys are set; `--rotate-existing` rotates an operator password cleanly without printing secrets.

---

## Execution Verification Checklist
- [ ] All schema changes consolidated into `0006_phase10_audit_remediation.py` + ORM models.
- [ ] Canonical locking order verified across all payment & order state transitions.
- [ ] Targeted PostgreSQL concurrency & security tests pass on `TEST_DATABASE_URL` ONLY.
- [ ] Full backend pytest suite passes on `TEST_DATABASE_URL` ONLY.
- [ ] Frontend `tsc -b --noEmit && npm run build` passes.
- [ ] Main DB (`ep-small-grass-biajvh24-pooler`) revision & row counts verified completely untouched.
- [ ] Zero secrets / retired passwords / `remediation.diff` in any staged commit.
- [ ] Logical commits created on `phase10/security-remediation` (no push/merge).
