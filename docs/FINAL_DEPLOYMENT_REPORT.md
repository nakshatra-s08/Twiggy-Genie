# Final Deployment Report — Twiggy Genie

> Historical deployment snapshot from commit `f621f2c` on the Phase 10 branch. It records Railway staging, not the current local `release/final-submission` branch. See [FINAL_RELEASE_AUDIT.md](FINAL_RELEASE_AUDIT.md) for the current checkout's code/configuration verdict; no current Render/Vercel deployment is claimed there.

## Final Verdict: **`DEPLOYED — PARTIALLY VERIFIED`**

Both the Twiggy Genie **frontend** and **backend** (REST API + Streamable HTTP MCP server + SSE) are deployed and live over HTTPS on **Railway**, backed by the isolated Neon PostgreSQL branch **`twiggy-staging`** at Alembic revision **`0006_phase10_audit_remediation`**.

> Render was initially attempted first, but Render blocked service creation with `HTTP 402` (card/billing required on the team workspace). Deployment switched to Railway (zero card required).

---

## 1. Live Public URLs
- **Frontend (Web App):** `https://twiggy-genie-frontend-staging-production.up.railway.app`
- **Backend API:** `https://twiggy-genie-backend-staging-production.up.railway.app`
- **Health Check:** `https://twiggy-genie-backend-staging-production.up.railway.app/health`
- **Remote MCP Endpoint (Bearer JWT):** `https://twiggy-genie-backend-staging-production.up.railway.app/mcp`
- **Railway Project:** `twiggy-genie` (`5a0cc9d5-a5cf-4a5d-980a-b3f3fe37d8a8`)
  - Backend service: `twiggy-genie-backend-staging` (`52d5e5e1-6d10-41b1-b38a-764cfcab228a`)
  - Frontend service: `twiggy-genie-frontend-staging` (`fc277191-c07b-4e47-b58f-2ff49ff0b771`)

---

## 2. Git & GitHub Status
- **Repository:** `https://github.com/nakshatra-s08/Twiggy-Genie.git`
- **Deployment branch:** **`phase10/security-remediation`** → `origin/phase10/security-remediation`
- **Deployed source commit:** **`f621f2c`** (`docs(deploy): add final deployment report and dashboard checklist`)
  - Backend deployed from clean `git archive f621f2c:backend` (93 tracked files; zero `.env`, `.venv`, or untracked files uploaded).
  - Frontend deployed from clean `git archive f621f2c:frontend` (33 tracked files; zero `.env` or `node_modules` uploaded).
- **Merged into `main`:** No (`main` remains at `5ae0281` until explicitly approved).
- **Strictly excluded / preserved locally (uncommitted):**
  - `remediation.diff`
  - `frontend/.env.example`
  - `backend/.env` and `backend/.env.main.backup`

---

## 3. Database Status (Redacted)
| Role | Host | DB Name | Alembic Revision | Status |
|---|---|---|---|---|
| **Staging (`twiggy-staging`)** | `ep-small-base-biorsz3r-pooler.c-5.ap-southeast-1.aws.neon.tech` | `neondb` | **`0006_phase10_audit_remediation`** | Connected by Railway backend (`restaurants=120`, `dishes=3000`, `operators=0`, `delivery_partners=0`) |
| **Main DB** | `ep-small-grass-biajvh24-pooler.c-5.ap-southeast-1.aws.neon.tech` | `neondb` | **`0005_phase7_ops_delivery`** | Preserved untouched |
| **Test DB** | `ep-wandering-salad-bikud6dc-pooler.c-5.ap-southeast-1.aws.neon.tech` | `neondb` | **`0006_phase10_audit_remediation`** | Isolated test suite only |

---

## 4. Live Railway Configuration (No Secret Values)
### Backend (`twiggy-genie-backend-staging`)
- **Builder:** `RAILPACK` (`RAILPACK_PYTHON_VERSION=3.12`)
- **Start Command:** `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- **Healthcheck:** `/health` (timeout `120s`)
- **Deployments:**
  - Initial deploy: `8b3108ec-e674-47f3-bca2-4453d3d00928` (`SUCCESS`)
  - CORS update redeploy: `13038594-c60d-455c-8db7-9a2e056e9cb9` (`SUCCESS`)
- **Environment variable names configured:** `APP_ENV`, `DATABASE_URL` (`twiggy-staging`), `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `CORS_ORIGINS` (exact Railway frontend URL), `EVAL_TOKEN_ENABLED=false`, `EVAL_MAX_ACCOUNTS`, `EVAL_RATE_LIMIT_PER_MINUTE`, `EVAL_ACCOUNT_TTL_MINUTES`, `AUTH_RATE_LIMIT_ENABLED=true`, `SIGNUP_RATE_LIMIT_PER_MINUTE`, `LOGIN_RATE_LIMIT_PER_MINUTE`, `SSE_DB_POLL_SECONDS`, `GPS_FRESHNESS_SECONDS`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `RAZORPAY_KEY_ID` (Test Mode), `RAZORPAY_KEY_SECRET` (Test Mode), `RAZORPAY_WEBHOOK_SECRET`, `RAILPACK_PYTHON_VERSION`.

### Frontend (`twiggy-genie-frontend-staging`)
- **Builder:** `RAILPACK` static SPA (`RAILPACK_SPA_OUTPUT_DIR=dist`)
- **Deployment:** `f4f90dbd-4eb9-4f89-8576-1d9a0c5da77b` (`SUCCESS`)
- **Environment variable names configured:** `VITE_API_BASE_URL` (exact Railway backend URL), `RAILPACK_SPA_OUTPUT_DIR=dist`.

---

## 5. Live Verification Results
| Check | Endpoint / Target | Result |
|---|---|---|
| Frontend root | `GET /` | **`HTTP 200`** (`Twiggy Genie — Food Ordering`) |
| Frontend SPA fallback | `GET /orders` | **`HTTP 200`** (`index.html`) |
| Frontend JS bundle | `GET /assets/index-dnLUxPE6.js` | **`HTTP 200`** (`700,655` bytes), references live Railway backend URL, zero `localhost` or secret strings |
| Backend health | `GET /health` | **`HTTP 200`** `{"status":"ok","database":"connected","env":"production"}` |
| Backend catalogue | `GET /api/restaurants?limit=3` | **`HTTP 200`** (3 items from `twiggy-staging`) |
| Backend menu | `GET /api/restaurants/R001/menu` | **`HTTP 200`** (25 dishes) |
| CORS (allowed origin) | `OPTIONS /api/auth/login` | **`HTTP 200`** (`access-control-allow-origin: https://twiggy-genie-frontend-staging-production.up.railway.app`) |
| CORS (disallowed origin) | `OPTIONS /api/auth/login` | **`HTTP 400`** (no allow-origin header) |
| Auth guard | `GET /api/auth/me` (unauth) | **`HTTP 401`** `UNAUTHORIZED` |
| MCP auth guard | `POST /mcp` (unauth) | **`HTTP 401`** `UNAUTHORIZED` |
| Webhook signature guard | `POST /api/payments/webhook` (unsigned) | **`HTTP 401`** `INVALID_WEBHOOK_SIGNATURE` |
| Eval token disabled | `POST /api/eval/token` | **`HTTP 403`** disabled on staging |
| Invalid login | `POST /api/auth/login` | **`HTTP 401`** `Invalid email or password` |
| Startup logs | Railway runtime logs | `alembic upgrade head` clean, StreamableHTTP MCP started, healthcheck passed |

---

## 6. Pending / Optional Items
1. **Razorpay Test Mode Webhook:** Register `https://twiggy-genie-backend-staging-production.up.railway.app/api/payments/webhook` in Razorpay Dashboard (Test Mode → Webhooks) with the `RAZORPAY_WEBHOOK_SECRET` stored in Railway Variables, subscribed to `payment.authorized`, `payment.captured`, `payment.failed`, `order.paid`, `refund.created`, `refund.processed`, `refund.failed`.
2. **Demo Operators & Delivery Partners:** `twiggy-staging` currently has `operators=0` and `delivery_partners=0`. Run `python -m scripts.seed_operations` against `twiggy-staging` with unique strong env passwords if restaurant/delivery dashboards will be demonstrated live.
3. **Scheduled Recovery / Cleanup Jobs:** `scripts/recover_refunds.py` (`*/5 * * * *`) and `scripts/cleanup_eval_users.py` (`0 * * * *`) are defined in `render.yaml` but are not yet scheduled on Railway.
4. **Live Browser E2E Checkout:** Complete a full manual signup/chat/cart/Razorpay Test Mode checkout/tracking pass against the live Railway URLs.
5. **Security Rotation Reminder:** Rotate staging secrets (`twiggy-staging` DB password, `GEMINI_API_KEY`, `RAZORPAY_KEY_SECRET`, `JWT_SECRET_KEY`, `RAZORPAY_WEBHOOK_SECRET`) after the demo, as `railway environment config --json` printed raw env values in CLI output during deployment. Remove the unused `RENDER=` entry from local `backend/.env` and delete `remediation.diff` locally once no longer needed.
