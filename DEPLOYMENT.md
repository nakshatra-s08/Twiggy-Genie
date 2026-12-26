# Twiggy Genie — Deployment Guide

This guide covers safe staging and production deployment of the Twiggy Genie modular monolith.

## 1. Required Environment Variables

### Backend (`backend/.env` or platform secrets)
- `APP_ENV=production`
- `DATABASE_URL` — PostgreSQL connection string (`postgresql://` or `postgresql+psycopg://`). SQLite is **rejected** in production.
- `JWT_SECRET_KEY` — cryptographically random secret, **at least 32 characters** (non-placeholder). Startup fails in production otherwise.
- `CORS_ORIGINS` — explicit comma-separated `https://` frontend origins (e.g. `https://app.example.com`). Wildcards (`*`), `http://`, and `localhost`/loopback origins are rejected in production.
- `GEMINI_API_KEY` — server-side only Gemini API key.
- `GEMINI_MODEL` — e.g. `gemini-3.5-flash-lite` (or desired compatible model).
- `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, & `RAZORPAY_WEBHOOK_SECRET` — `KEY_ID` and `KEY_SECRET` must be set together (or both omitted), and `WEBHOOK_SECRET` is required in production whenever Razorpay keys are configured. Never expose secrets to the frontend.

### Security & Scaling Controls
- `EVAL_TOKEN_ENABLED=false` (default in production). If explicitly enabled for automated grading/staging, `EVAL_API_KEY` (**at least 16 characters**) is mandatory; callers must pass `X-Eval-Key`.
- `EVAL_MAX_ACCOUNTS=500`, `EVAL_RATE_LIMIT_PER_MINUTE=10`, `EVAL_ACCOUNT_TTL_MINUTES=120`.
- `AUTH_RATE_LIMIT_ENABLED=true`, `SIGNUP_RATE_LIMIT_PER_MINUTE=10`, `LOGIN_RATE_LIMIT_PER_MINUTE=20`.
- `SSE_DB_POLL_SECONDS=2.0` — enables cross-worker DB-change polling fallback on SSE streams (set `0` to disable on strict single-worker deployments).
- `GPS_FRESHNESS_SECONDS=60` — operator-reported browser locations older than this threshold automatically downgrade to stale/simulated disclosure.
- `TRUSTED_PROXY_IPS` — comma-separated IPs/CIDRs of reverse proxies trusted to supply `X-Forwarded-For` (left empty by default so client headers are ignored unless a proxy is explicitly trusted).

### Frontend (`frontend/.env` or build-time env)
- `VITE_API_BASE_URL` — public backend HTTPS URL (no trailing slash).
- Note: Razorpay's public `key_id` is delivered dynamically by `POST /api/payments/create`; `VITE_RAZORPAY_KEY_ID` is **not** read by the frontend code.

## 2. Database Migrations

Apply migrations before starting the new backend version:

```bash
cd backend
.venv/bin/alembic upgrade head
```

The Render web start command does **not** run migrations. Verify the target database identity and take a backup/snapshot first, then run this command as a separate reviewed release operation with the intended `DATABASE_URL`. Do not use the main database for staging or test migrations.

Notes:
- Always back up or snapshot the database before running migrations on production.
- Downgrading `0005_phase7_ops_delivery` is intentionally blocked if orders exist in `READY_FOR_PICKUP` or `REJECTED`; transition or archive them first.
- Migration `0006_phase10_audit_remediation` adds `refunds`, `users.eval_expires_at`, and persisted GPS columns on `delivery_partners`.

## 3. Running Backend & Frontend

### Backend start command
Single-worker default (lowest latency for in-process SSE & rate limiters):

```bash
cd backend
uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1
```

If running multiple workers, keep `SSE_DB_POLL_SECONDS=2.0` (default) so SSE order-tracking streams pick up updates written by other workers. For high scale, swap `TrackingEventBus` for Redis Pub/Sub or PostgreSQL `LISTEN/NOTIFY`.

### Frontend build command
```bash
cd frontend
npm ci
npm run build
```

Deploy `frontend/dist/` to your static host with an **SPA fallback** routing unknown paths (e.g. `/orders/:id/tracking`, `/restaurant/dashboard`, `/delivery/dashboard`) to `/index.html`.

## 4. Reverse Proxy & SSE Requirements

For `/api/orders/{order_id}/events` and `/api/agent/conversations/{id}/messages/stream`:
- Disable response buffering (`X-Accel-Buffering: no` is already sent by the backend; ensure Nginx/proxy respects it or set `proxy_buffering off;`).
- Increase read timeouts (e.g. `proxy_read_timeout 300s;`).
- Preserve HTTP `Connection: keep-alive` and avoid aggressive gzip buffering on `text/event-stream`.

## 5. Edge Rate Limiting

PostgreSQL-backed sliding-window rate limits protect `/api/auth/signup`, `/api/auth/login`, and `/api/eval/token` across workers. PostgreSQL checks serialize each client/bucket key; SQLite is for non-production use only. For public deployments, also configure rate limiting at the reverse proxy, CDN, or API gateway (and ensure your proxy overwrites/strips spoofed `X-Forwarded-For` headers).

## 6. Demo Operator Rotation & Removal

Default demo passwords have been retired and removed from the codebase and docs.
- To seed operator accounts securely, supply unique strong passwords (`>= 12` chars in production) via:
  - `DEMO_OPERATOR_R001_PASSWORD`
  - `DEMO_OPERATOR_R002_PASSWORD`
  - `DEMO_DELIVERY_OPERATOR_PASSWORD`
- Startup validation rejects retired legacy passwords in production.
- Before public launch, either rotate all previously seeded operator accounts with strong secrets or deactivate/remove demo operator rows and demo delivery partners.

## 7. Scheduled Eval Cleanup & Refund Recovery

If `EVAL_TOKEN_ENABLED=true` is used in staging/eval environments, run periodically:

```bash
cd backend
.venv/bin/python -m scripts.cleanup_eval_users
```

This deletes expired (or legacy NULL-expiry) eval accounts with no orders/payments and deactivates those that retain order/payment history so foreign-key integrity is preserved.

To recover due `PENDING`/`FAILED`/stale-`PROCESSING` refund obligations (bounded, lease-locked, reconcile-before-retry; never an infinite loop):

```bash
cd backend
.venv/bin/python -m scripts.recover_refunds --max-items 50
```

To safely rotate passwords on previously seeded demo operator accounts without deleting historical orders:

```bash
cd backend
DEMO_OPERATOR_R001_PASSWORD="..." \
DEMO_OPERATOR_R002_PASSWORD="..." \
DEMO_DELIVERY_OPERATOR_PASSWORD="..." \
.venv/bin/python -m scripts.seed_operations --rotate-existing
```
