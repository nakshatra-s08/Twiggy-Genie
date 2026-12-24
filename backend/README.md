# Twiggy Genie Backend — Phases 1 & 2

## Requirements
- Python 3.12+
- PostgreSQL (Neon recommended)
- `uv` (recommended) or `pip`

## 1. Setup Environment

```bash
cd backend
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r requirements.txt
cp .env.example .env
```

Required variables in `backend/.env` (never commit `.env`):
```env
DATABASE_URL=postgresql://USER:PASSWORD@HOST/DBNAME?sslmode=require
TEST_DATABASE_URL=postgresql://USER:PASSWORD@TEST_HOST/DBNAME?sslmode=require
JWT_SECRET_KEY=<generate with: python -c "import secrets; print(secrets.token_urlsafe(32))">
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=60
EVAL_TOKEN_EXPIRE_MINUTES=120
APP_ENV=development
CORS_ORIGINS=http://localhost:5173
```

Optional commerce variables:
- `ASSUMED_DELIVERY_SPEED_KMH=22.0`
- `DELIVERY_FEE_INR=0.00`
- `CONFIRMATION_TTL_SECONDS=300`
- `HIGH_VALUE_THRESHOLD_INR=2000.00`
- `MCP_ENABLE_DNS_REBINDING_PROTECTION=false`

## 2. Inspect Dataset, Migrate, and Seed

```bash
python -m scripts.inspect_dataset --dataset-dir ../twiggy_genie_v1
alembic upgrade head
python -m scripts.seed_database --data-dir data
```

## 3. Run Backend (REST + `/mcp`)

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Health check: `http://localhost:8000/health`
- Swagger UI: `http://localhost:8000/docs`
- MCP Streamable HTTP endpoint: `http://localhost:8000/mcp`

## 4. REST Endpoints

### Auth & Profile
- `POST /api/auth/signup`
- `POST /api/auth/login`
- `GET /api/auth/me`
- `GET /api/profile`, `PUT /api/profile`
- `POST /api/eval/token` → `{"token": "..."}` (supports `veg`, `jain`, `eggetarian`, `nonveg`)

### Commerce
- `GET /api/restaurants` (filters: `city`, `cuisine`, `query`, `diet`, `vegetarian_only`, `exclude_allergens`, `max_price`, `max_price_band`, `min_rating`, `max_eta_minutes`, `open_only`, `limit`)
- `GET /api/restaurants/{restaurant_id}/menu` (filters: `diet`, `exclude_allergens`, `max_price`, `min_rating`, `min_spice`, `max_spice`, `query`, `include_ineligible`)
- `GET /api/cart`
- `POST /api/cart/items` (`{"dish_id": "D0001", "quantity": 1, "replace_cart": false}`)
- `PATCH /api/cart/items/{item_id}` (`{"quantity": 2}`)
- `DELETE /api/cart/items/{item_id}`
- `POST /api/orders/preview` (optional `{"max_budget": 500}`)
- `POST /api/orders/confirm-high-value` (`{"confirmation_id": "...", "approved_total": "2500.00"}` — explicit user approval for orders `> ₹2,000`)
- `POST /api/orders` (`{"confirmation_id": "...", "high_value_confirmation_id": "..."}`)
- `GET /api/orders`
- `GET /api/orders/{order_id}`
- `POST /api/orders/{order_id}/cancel` (`{"reason": "..."}`)
- `POST /api/orders/{order_id}/advance` (deterministic simulator: one lifecycle step forward)

## 5. Connecting MCP Inspector (or any MCP client)

1. Generate a bearer token:
```bash
curl -s -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

2. Launch MCP Inspector:
```bash
npx @modelcontextprotocol/inspector
```
- Transport: **Streamable HTTP**
- URL: `http://localhost:8000/mcp`
- Custom Header: `Authorization: Bearer <TOKEN_FROM_STEP_1>`

3. The 8 registered tools:
`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## 6. High-Value Confirmation Flow (`> ₹2,000`)

The MCP server keeps **exactly 8 tools** (no 9th approval tool). For orders exceeding `₹2,000.00`:
1. `preview_order` returns `requires_high_value_confirmation: true` and `confirmation_id`, and does **NOT** issue or return `high_value_confirmation_id`.
2. Calling `place_order` with only `confirmation_id` returns `HIGH_VALUE_CONFIRMATION_REQUIRED` **without consuming** the confirmation.
3. Only after an explicit user approval interaction showing the exact total, the frontend calls authenticated `POST /api/orders/confirm-high-value` with `{"confirmation_id": "...", "approved_total": "..."}` (verifies ownership, expiry, unused/uninvalidated state, unchanged cart version/snapshot hash, live price/total `> ₹2,000`, and optional `approved_total`).
4. The server issues a distinct 192-bit `high_value_confirmation_id` bound to the same confirmation row.
5. Calling `place_order` with **both** `confirmation_id` and `high_value_confirmation_id` atomically consumes both and creates the order.
Orders at or below `₹2,000.00` (including **exactly `₹2,000.00`**) use the normal single-confirmation flow.

## 7. Run Automated Tests

Always use the **separate** test database (`TEST_DATABASE_URL`):
```bash
TEST_DATABASE_URL="postgresql+psycopg://..." pytest -v
```

Never point `TEST_DATABASE_URL` at your main seeded database.

## 8. Genie Agent & SSE API (Phase 3)

Set in `backend/.env` (server-side only — never expose to the frontend):
```env
GEMINI_API_KEY=<your Gemini API key>
GEMINI_MODEL=gemini-3.5-flash-lite
AGENT_MAX_TOOL_STEPS=6
AGENT_HISTORY_LIMIT=20
AGENT_TIMEOUT_SECONDS=45
```

Endpoints (all require Bearer JWT):
- `POST /api/agent/conversations`
- `GET /api/agent/conversations`
- `GET /api/agent/conversations/{id}`
- `DELETE /api/agent/conversations/{id}`
- `POST /api/agent/conversations/{id}/messages/stream` (`text/event-stream`)

## 9. Razorpay Payment Integration (Phase 6 — Test Mode)

Uses the project's existing `httpx` dependency plus stdlib `hmac`/`hashlib` (no redundant SDK dependency). Payment state stays strictly separate from food-order lifecycle state in the `payments` and `payment_webhook_events` tables (`0004_phase6_payments`).

Environment variables in `backend/.env` (server-side ONLY — never expose secret/webhook secret to the frontend):
```env
RAZORPAY_KEY_ID=rzp_test_...
RAZORPAY_KEY_SECRET=...
RAZORPAY_WEBHOOK_SECRET=...
# Optional overrides:
# RAZORPAY_API_BASE_URL=https://api.razorpay.com/v1
# RAZORPAY_TIMEOUT_SECONDS=15
```

Endpoints:
- `POST /api/payments/create` (JWT) — body `{"order_id": "<uuid>"}`. Server sources amount from `orders.total`, converts INR→paise via exact `Decimal`, reuses an active unpaid `CREATED`/`PENDING` attempt if present, and returns only the public `key_id` and `gateway_order_id`.
- `POST /api/payments/verify` (JWT) — body `{"payment_id": "<uuid>", "razorpay_order_id": "...", "razorpay_payment_id": "...", "razorpay_signature": "..."}`. Verifies HMAC-SHA256 of `order_id|payment_id` using `RAZORPAY_KEY_SECRET`, fetches authoritative payment details from Razorpay to verify amount/currency/order/status, and updates payment status idempotently with row-level locking.
- `GET /api/payments/{payment_id}` (JWT) — strictly user-scoped payment lookup.
- `POST /api/payments/webhook` — verifies `X-Razorpay-Signature` against the **unmodified raw HTTP request body** using `RAZORPAY_WEBHOOK_SECRET` (separate mechanism from Checkout verification). Deduplicates via `payment_webhook_events.event_id` (`X-Razorpay-Event-Id` or raw-body SHA-256 fallback). Never regresses `CAPTURED` to `FAILED` on out-of-order events.

Order-processing gate:
- `place_order` continues to enforce all Phase 2/3 confirmation, high-value approval, diet, allergen, budget, and open-restaurant rules, creating the order in `PLACED`.
- Transitioning `PLACED → ACCEPTED` (restaurant processing) is blocked with `409 PAYMENT_REQUIRED` until a signature-verified `CAPTURED` payment exists for the order.
- Failed/dismissed payments preserve the `PLACED` order so retrying creates a new payment attempt without creating duplicate food orders.

## 10. Restaurant Operations & Delivery Engine (Phase 7)

Seed 12 deterministic demo delivery partners (2 per city across Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune) and 3 demo operator accounts using explicit environment passwords (or `--dev-random` in local development only):
```bash
DEMO_OPERATOR_R001_PASSWORD="..." \
DEMO_OPERATOR_R002_PASSWORD="..." \
DEMO_DELIVERY_OPERATOR_PASSWORD="..." \
.venv/bin/python -m scripts.seed_operations
# Or in local development only:
.venv/bin/python -m scripts.seed_operations --dev-random
# Reset demo partners to AVAILABLE at initial coordinates:
.venv/bin/python -m scripts.seed_operations --reset-partners
```

Lifecycle:
- `PLACED → ACCEPTED → PREPARING → READY_FOR_PICKUP → OUT_FOR_DELIVERY → DELIVERED` (plus terminal `REJECTED`, `CANCELLED`).
- Phase 6 payment gate remains strictly enforced: `PLACED → ACCEPTED` requires a verified `CAPTURED` payment.

Restaurant endpoints (require `restaurant_operator` JWT, strictly scoped to `user.restaurant_id`):
- `GET /api/restaurant/orders` (`?category=new|preparing|ready|completed|rejected`)
- `GET /api/restaurant/orders/{order_id}`
- `POST /api/restaurant/orders/{order_id}/accept`
- `POST /api/restaurant/orders/{order_id}/reject` (`{"reason": "..."}`)
- `POST /api/restaurant/orders/{order_id}/prepare`
- `POST /api/restaurant/orders/{order_id}/ready` (transitions to `READY_FOR_PICKUP` and triggers nearest-partner Haversine assignment using `FOR UPDATE SKIP LOCKED`)

Delivery endpoints:
- `GET /api/deliveries`, `GET /api/deliveries/partners` (`delivery_operator`, paginated via `?limit=50&offset=0`, max `limit=100`)
- `GET /api/deliveries/{delivery_id}`, `GET /api/deliveries/{delivery_id}/tracking` (owning customer, owning restaurant operator, or `delivery_operator`)
- `POST /api/deliveries/{delivery_id}/assign` (`delivery_operator`, optional `{"partner_id": "DP001"}`)
- `POST /api/deliveries/{delivery_id}/pickup` (`delivery_operator`)
- `POST /api/deliveries/{delivery_id}/start` (`delivery_operator` — moves order to `OUT_FOR_DELIVERY`)
- `POST /api/deliveries/{delivery_id}/complete` (`delivery_operator` — moves order to `DELIVERED`, restores partner to `AVAILABLE`)

## 11. Customer Delivery Tracking, SSE & Safe Reorder (Phase 8)

- `GET /api/orders/{order_id}/tracking` (JWT — owning customer, owning restaurant operator, or delivery operator): returns the full 8-stage timeline, delivery partner info (no personal phone exposed to customers), pickup/destination/simulated coordinates, route progress %, and dynamic non-negative simulated ETA range (`is_demo: true`).
- `GET /api/orders/{order_id}/events` (Bearer JWT SSE stream): verifies ownership before subscribing, sends authoritative `snapshot` immediately, pushes live `tracking` updates on order/delivery/location mutations, closes automatically on terminal states (`DELIVERED`/`CANCELLED`/`REJECTED`), and cleans up disconnected subscribers.
- `POST /api/deliveries/{delivery_id}/advance-location` (`delivery_operator`): deterministically advances an `IN_TRANSIT` partner forward (`25% → 50% → 75% → 90%`; `complete` places them at `100%` destination).
- `POST /api/orders/{order_id}/reorder` (owning customer JWT): rebuilds a fresh cart through `add_to_cart`, enforcing live dietary, allergen, open-restaurant, and pricing guardrails. Skipped ineligible items are reported explicitly.

## 12. Known Limitations
- Live Gemini generation requires configuring `GEMINI_API_KEY` in `backend/.env`; without it, Genie returns a clean `AGENT_NOT_CONFIGURED` SSE error (automated tests use a deterministic mocked LLM provider).
- Live Razorpay test-mode checkout requires configuring `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET` in `backend/.env`; automated tests use a deterministic mocked gateway client.
- `order_lifecycle` simulation is advanced via explicit service calls or `POST /api/orders/{order_id}/advance` (no background timer daemon yet).
- Paid `PLACED` order cancellations and restaurant rejections initiate an idempotent Razorpay refund (`PENDING → PROCESSING`) atomically; final completion (`COMPLETED` / `Payment.REFUNDED`) requires the validated `refund.processed` webhook. Failed gateway dispatches persist `FAILED` for retry via `POST /api/payments/{payment_id}/refund`.
- `POST /api/eval/token` is disabled by default in production (`EVAL_TOKEN_ENABLED=false`) and requires `X-Eval-Key` matching `EVAL_API_KEY`, rate limiting, and active-account quota when enabled. Run `.venv/bin/python -m scripts.cleanup_eval_users` to purge/deactivate expired eval accounts.
- Process-local SSE and rate limiters are designed for single-worker deployments; configure `SSE_DB_POLL_SECONDS` for DB-change polling fallback or Redis Pub/Sub for large multi-worker scale (see `DEPLOYMENT.md`).
- Single-restaurant active cart only (`DIFFERENT_RESTAURANT` returned unless `replace_cart=true`).
- Interactive MCP Inspector browser UI check is left for manual verification.
