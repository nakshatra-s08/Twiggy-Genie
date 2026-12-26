# Twiggy Genie

AI-powered food ordering platform built for **India AI Open 2026 — Round 2 | AI Engineer (Build)**.

Repository: https://github.com/nakshatra-s08/Twiggy-Genie

## Current Status: Phase 10 Complete (Security Remediation & Deployment Preparation)

Implemented:
- **Phase 1:** FastAPI modular monolith, SQLAlchemy 2.x + Alembic on Neon PostgreSQL, dataset validation & idempotent seeding (`R001`–`R120`, `D0001`–`D3000`), Argon2id + JWT auth, user profiles, `POST /api/eval/token`.
- **Phase 2:** Shared commerce service layer (`restaurants`, `menu`, Haversine ETA + city-centre fallback, strict dietary/allergen guardrails, single-restaurant cart, cryptographic single-use 5-min confirmations, separate `> ₹2,000` explicit high-value approval endpoint `POST /api/orders/confirm-high-value`, atomic `SELECT ... FOR UPDATE` order placement, immutable order snapshots, deterministic lifecycle simulator & cancellation), REST commerce endpoints (`/api/restaurants`, `/api/cart`, `/api/orders`), and official MCP Python SDK v2 **Streamable HTTP server at `/mcp`** exposing the **exact 8 tools** with Bearer JWT auth.
- **Phase 3:** Gemini-powered Genie agent orchestrator (`google-genai`, configurable `GEMINI_API_KEY` & `GEMINI_MODEL`), persisted multi-turn conversations (`conversations`, `conversation_messages`), real-time SSE streaming (`/api/agent/conversations/{id}/messages/stream`), shared 8-tool adapter, order-independent same-turn `place_order` code guard, dish-level ETA, customer-friendly activity timeline, and responsive React 19 + TypeScript + Tailwind CSS v4 frontend.
- **Phase 4–5:** Live 40-intent Gemini & security evaluation audit, bounded transient backoff (`429/503`), dish-name search & tool-less final synthesis, strict `extra="forbid"` MCP argument validation, and safe PostgreSQL test fixture restoration.
- **Phase 6 (`phase6/razorpay-payments`):** Separate Razorpay test-mode payment layer (`payments` & `payment_webhook_events`, `0004_phase6_payments`), REST API (`/api/payments/create`, `/api/payments/verify`, `/api/payments/{id}`, `/api/payments/webhook`), exact Decimal INR→paise conversion, separate HMAC-SHA256 verification for Checkout callbacks and raw-body webhooks, monotonic state machine, and `PLACED → ACCEPTED` payment gate.
- **Phase 7 (`phase7/restaurant-delivery-engine`):** Role-scoped restaurant operations & simulated delivery engine (`0005_phase7_ops_delivery`), extended lifecycle (`PLACED → ACCEPTED → PREPARING → READY_FOR_PICKUP → OUT_FOR_DELIVERY → DELIVERED`, plus `REJECTED`/`CANCELLED`), `delivery_partners` (12 seeded demo partners across all 6 cities) & `deliveries` (unique order FK + partial unique active-partner index), Haversine nearest-partner assignment with `FOR UPDATE SKIP LOCKED`, honest pending-assignment state when no partner is available, deterministic pickup/transit/complete simulator, and dedicated `/restaurant/dashboard` & `/delivery/dashboard` views.
- **Phase 8 (branch `phase8/customer-tracking-realtime`):** Customer tracking page (`/orders/:orderId/tracking`) with **Leaflet + OpenStreetMap** map (restaurant, destination, simulated delivery partner, dashed simplified route line), deterministic monotonic transit movement (`25% → 50% → 75% → 90% → 100%` via `POST /api/deliveries/{id}/advance-location`), dynamic non-negative simulated ETA range, authenticated SSE real-time updates (`GET /api/orders/{id}/events`) with automatic reconnect & deduplication, complete 8-stage timeline, and safe `Reorder` (`POST /api/orders/{id}/reorder`) enforcing live dietary/allergen guardrails on a fresh cart.
- **Phases 9–10:** Persisted and disclosed delivery-location provenance and freshness; bounded delivery pagination; expiring, quota-limited evaluation accounts; shared PostgreSQL rate limits; durable refund obligations and recovery with reconciliation; and guarded migration downgrade behavior.

## Local setup

Use Python 3.12 and PostgreSQL. Keep `backend/.env` local and untracked:

```bash
cd backend
if [ ! -x .venv/bin/python ]; then python3.12 -m venv .venv; fi
.venv/bin/pip install -r requirements.txt
if [ ! -f .env ]; then cp .env.example .env; fi
# Set DATABASE_URL and a random JWT_SECRET_KEY in backend/.env if not already configured.
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

In a second terminal:

```bash
cd frontend
npm ci
if [ ! -f .env ]; then cp .env.example .env; fi
# Leave VITE_API_BASE_URL blank for the local Vite proxy to localhost:8000.
npm run dev
```

The authenticated MCP Streamable HTTP endpoint is `/mcp`; connect with a user's Bearer JWT. It exposes exactly eight tools and derives user scope from that token. For automated evaluation, enable `EVAL_TOKEN_ENABLED` only in the intended environment and set a private `EVAL_API_KEY`; request `POST /api/eval/token` with `X-Eval-Key`. Keep evaluation disabled for a public production environment unless explicitly required. Full variable definitions and hosted deployment steps are in [DEPLOYMENT.md](DEPLOYMENT.md) and [the final release audit](docs/FINAL_RELEASE_AUDIT.md).

### Demo Operations Accounts (Local/Test Only)

Operator passwords are **never** hardcoded in the repository. Supply unique strong passwords via environment variables (`DEMO_OPERATOR_R001_PASSWORD`, `DEMO_OPERATOR_R002_PASSWORD`, `DEMO_DELIVERY_OPERATOR_PASSWORD`), or use `--dev-random` in non-production to print one-time generated passwords:

```bash
cd backend
# Option A: explicit environment variables (required in production)
DEMO_OPERATOR_R001_PASSWORD="..." \
DEMO_OPERATOR_R002_PASSWORD="..." \
DEMO_DELIVERY_OPERATOR_PASSWORD="..." \
.venv/bin/python -m scripts.seed_operations

# Option B: local development only (generates one-time random passwords)
.venv/bin/python -m scripts.seed_operations --dev-random
```

| Role | Email | Scope |
|---|---|---|
| Restaurant operator | `operator.r001@twiggy-demo.example.com` | `R001` (Bengaluru) |
| Restaurant operator | `operator.r002@twiggy-demo.example.com` | `R002` (Mumbai) |
| Delivery operator | `delivery.ops@twiggy-demo.example.com` | Demo simulator (`/delivery/dashboard`) |

> **Security note:** If you previously seeded an environment using legacy default demo passwords, rotate those accounts immediately or remove them before any staging or public deployment. See [DEPLOYMENT.md](DEPLOYMENT.md).

### Razorpay Test-Mode Setup

1. Create a Razorpay account and switch the dashboard to **Test Mode**.
2. Generate test API keys (`rzp_test_...`) and set a webhook secret in `backend/.env` (never expose secrets to the frontend):
   ```env
   RAZORPAY_KEY_ID=rzp_test_...
   RAZORPAY_KEY_SECRET=...
   RAZORPAY_WEBHOOK_SECRET=...
   ```
3. Configure a webhook in the Razorpay Dashboard pointing to `https://<your-public-url>/api/payments/webhook` (or an ngrok/Cloudflare tunnel locally) using the same `RAZORPAY_WEBHOOK_SECRET` and subscribe to: `payment.authorized`, `payment.captured`, `payment.failed`, `order.paid`, `refund.processed`.
4. Test locally with Razorpay's official test payment methods documented at https://razorpay.com/docs/payments/payments/test-card-details/ (for example, UPI `success@razorpay` / `failure@razorpay`, or official test card numbers from Razorpay docs — never use real card details).
5. Run payment & regression tests (uses mocked Razorpay client — zero live charges):
   ```bash
   cd backend
   REQUIRE_TEST_DATABASE_URL=1 TEST_DATABASE_URL="postgresql+psycopg://..." .venv/bin/pytest -v
   ```

See:
- [docs/FINAL_RELEASE_AUDIT.md](docs/FINAL_RELEASE_AUDIT.md) — verified release findings, environment checklist, test evidence, and deployment steps.
- [ARCHITECTURE.md](ARCHITECTURE.md) — system architecture, schema, guardrails, SSE protocol, confirmation flow, and MCP tool reference.
- [backend/README.md](backend/README.md) — backend setup, migrations, seeding, REST/SSE/MCP docs, and tests.
- [frontend/README.md](frontend/README.md) — frontend local dev and production build instructions.
