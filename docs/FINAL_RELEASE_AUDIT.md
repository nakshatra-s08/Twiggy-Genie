# Twiggy Genie — Final Release Audit

**Audit date:** 2026-12-26
**Audited checkout:** `release/final-submission`, based on `19a8eba2aaf5649f89545ef06cc16ea0eea065f7`
**Audit mode:** source/configuration review plus isolated automated checks. No deploy, live payment, webhook registration, or main/staging database operation was performed.

## Executive verdict

**READY WITH MINOR LIMITATIONS** for a controlled Render/Vercel staging release after the environment checklist below is completed. Core backend and frontend verification ran successfully; the first backend test invocation used the host Python 3.14 environment and failed during collection because project packages were missing. The complete suite was then run with the repository's Python 3.12 virtual environment against the separately identified PostgreSQL test database.

The release branch includes two targeted fixes found during this audit: PostgreSQL rate-limit checks now serialize each bucket/client check across workers, and Render no longer applies Alembic migrations automatically during web startup. The latter makes migration application an explicit, separately reviewed operation.

This is a code/configuration readiness verdict, not evidence that the current Render or Vercel dashboards have been configured or that this branch has been deployed. Set the required dashboard variables and perform the documented staging smoke checks before public demo use. The checked-out deployment docs say the existing staging deployment is Railway; the Render/Vercel configuration here has not been deployed from this branch.

## Repository state and scope

- Remote: `https://github.com/nakshatra-s08/Twiggy-Genie.git`
- Starting branch/HEAD: `phase10/security-remediation` / `19a8eba2aaf5649f89545ef06cc16ea0eea065f7`, tracking its matching remote branch.
- Release branch: `release/final-submission`, created locally from that HEAD.
- Existing work preserved: modified `frontend/.env.example`; untracked `remediation.diff` remains untracked and was not staged or committed.
- Main, staging, and test DB identities were compared without printing connection values. The test target was PostgreSQL and matched neither the configured main nor staging identity.
- Reviewed authentication, ownership/scoping, commerce and confirmation, MCP, Gemini orchestration, payments/refunds, operations, delivery/tracking, SSE, models/migrations, frontend API/build configuration, and Render/Vercel configuration.

## Finding-by-finding assessment

| Finding / area | Assessment | Evidence and remaining limits |
|---|---|---|
| H1: captured payments without refunds after cancellation/rejection | **FIXED** | Cancellation/rejection lock order and payment attempts, persist one obligation per verified captured payment, then dispatch after commit. Late captures and duplicate captures create obligations too. Recovery leases and retries reconcile before resubmitting. Completion waits for a verified signed `refund.processed` webhook or authoritative gateway reconciliation. See `backend/app/payments/service.py` and `backend/tests/test_refunds.py`. External gateway/database atomicity is impossible; durable obligations plus reconciliation cover the ambiguous-call window. |
| H2: public evaluation account creation | **FIXED** | Disabled by default; constant-time API-key check; PostgreSQL advisory quota lock; database-backed per-IP rate limiting; expiring accounts; cleanup deletes accounts without order/payment history and deactivates accounts with retained history. Legacy null expirations are backfilled and treated as expired. |
| H3: published demo operator credentials | **FIXED IN TRACKED SOURCE** | Known retired passwords are absent from the tracked-source scan; production seeding rejects their hashes and requires strong explicit values for new/rotated accounts. Previously existing DB rows are not changed unless `--rotate-existing` is run; verify/rotate any historical operator accounts separately before demo access. |
| M1: GPS source metadata not persistent | **FIXED** | Source, accuracy, and update timestamp are stored; client claims of hardware GPS are normalized to operator-reported. Stale locations are labelled stale and not represented as live. Legacy rows default to simulated. |
| M2: unsafe migration downgrade | **FIXED** | 0005 blocks destructive status downgrade; 0006 refuses to remove refund, location provenance, or evaluation expiry records. Upgrade backfill is exercised by migration tests. Do not use downgrade as a production rollback plan. |
| M3: in-process SSE bus | **PARTIALLY FIXED / ACCEPTED LIMITATION** | Local bus provides fast same-worker wakeups; each stream polls authoritative DB state at `SSE_DB_POLL_SECONDS` for cross-worker changes and reauthorizes the owner before stream setup. Polling load grows roughly with open streams divided by the poll interval. This is not shared pub/sub; use Redis or PostgreSQL `LISTEN/NOTIFY` at higher scale. |
| L1: delivery pagination | **FIXED** | API bounds `limit` to 1–100 and `offset` to nonnegative values, orders deterministically, and returns totals/has-more. Large offsets can still become less efficient as history grows. |
| L2: weak production configuration validation | **FIXED, WITH DEPLOYMENT INPUTS REQUIRED** | Production rejects SQLite, weak JWT secrets, wildcard/non-HTTPS/local CORS, incomplete Razorpay key pairs, missing webhook secret when payments are configured, and short eval keys when eval is enabled. Vercel still requires `VITE_API_BASE_URL`; Render requires its `sync:false` secrets/settings. |
| Authentication rate limit across workers | **FIXED IN THIS RELEASE BRANCH** | The original database count/insert sequence could race. A transaction-scoped PostgreSQL advisory lock now serializes a normalized bucket/client key before counting and inserting. SQLite uses a local process mutex only and remains prohibited for production. |
| Render migration target safety | **FIXED IN THIS RELEASE BRANCH** | Removed `alembic upgrade head` from the web service start command. A human must verify DB identity and run the migration as a separate operation. This prevents an accidental or mistyped Render `DATABASE_URL` from triggering schema changes at startup. |

## Confirmed implementation notes

### Payments and refunds

- Checkout signatures are checked with the Razorpay key secret; payment verification fetches the gateway payment and validates order, amount, currency, and transaction linkage.
- Webhooks verify HMAC over the raw body before parsing. Duplicate event IDs are stored under a unique constraint. Refund events require refund ID, payment ID, amount, and currency to match the captured payment.
- `create_refund` acceptance only marks a refund `PROCESSING`. A validated processed webhook or authoritative gateway GET is required for `COMPLETED`; payment state is not marked refunded merely because the POST was accepted.
- Canonical PostgreSQL lock order is order → ordered payments → refund. External gateway calls occur outside row locks; the refund lease prevents concurrent workers from dispatching the same obligation. After a timeout/ambiguous response, the next attempt reconciles before any new POST.
- Manual retries are limited to the payment owner or an operator scoped to that order's restaurant; delivery operators have no global refund authority.
- Remaining operational edge: retry work stops automatically at the configured attempt ceiling and requires an authorized manual retry or operator reconciliation. Monitor failed/unresolved refund rows; a scheduled recovery job is required for unattended recovery.

### Database and migrations

- Migration chain is linear: `0001_initial_phase1` → `0002_phase2_commerce` → `0003_phase3_conversations` → `0004_phase6_payments` → `0005_phase7_ops_delivery` → `0006_phase10_audit_remediation`.
- 0006 creates unique per-payment and idempotency constraints, refund/audit indexes, expiry and location metadata, and rate-limit storage. Historical verified captures on cancelled/rejected orders receive pending refund obligations; legacy evaluation users receive an expiry timestamp.
- PostgreSQL uses native UUID and transaction advisory locks. SQLite uses batch table alteration for migration tests and process-local mutexes for test/dev rate limiting. SQLite behavior does not establish production concurrency safety; PostgreSQL tests are the relevant release gate.
- Refund obligation rows use restrictive payment/order/user foreign keys; audit rows cascade with their refund. Evaluation cleanup preserves users that own orders or payments by deactivating them instead of deleting them.
- No migration was run against main or staging as part of this audit.

### MCP, ownership, and ordering

- MCP declares and registers exactly eight tools; the Streamable HTTP endpoint uses Bearer JWT identity in request context. Tool schemas reject extra arguments, and tool implementations derive user identity from the authenticated context rather than accepting a caller-supplied `user_id`.
- Customer order, payment, and tracking paths scope access to the authenticated owner. Restaurant operations scope by the operator's assigned restaurant; delivery operations require delivery-operator role and active assigned deliveries.
- The order flow keeps server-side diet/allergen checks, single-use confirmation binding, high-value confirmation above ₹2,000, same-turn guard, and payment gate. Full tests below include MCP isolation, order, payment, and operations coverage.

### GPS, SSE, pagination, and frontend

- GPS provenance is server controlled and persisted beside coordinates. UI/API copy discloses operator-reported coordinates as unattested; freshness controls whether a location is presented as live.
- Tracking SSE authorizes before streaming, re-reads only customer-safe snapshots, checks disconnects, unsubscribes in `finally`, and terminates on terminal order states. Cross-worker DB polling provides eventual update detection but costs periodic reads for each active stream.
- `frontend/vercel.json` uses Vite build output `dist` and an SPA fallback. Vercel's project **Root Directory must be set to `frontend`**. Set `VITE_API_BASE_URL` to the HTTPS backend URL; with an empty value, Vercel's catch-all rewrite would return the SPA for `/api/*` requests.
- Tracking SSE closes its initial request session before streaming. Each poll uses a fresh short-lived session so open streams do not pin one database connection for their full lifetime.
- Vite's `localhost:8000` proxy is dev-server-only. The client reads only `VITE_API_BASE_URL` (and a dev-only diagnostics toggle); Razorpay secrets, Gemini key, JWT secret, and webhook secret are not client configuration. The public Razorpay key ID is returned by the backend when a payment is created.
- The built JS chunk is 700.61 kB minified (200.64 kB gzip), above Vite's 500 kB advisory threshold. This is not a build failure, but code splitting would improve initial load time.
- The current [Gemini 3.5 Flash-Lite model documentation](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite) lists this model as stable and function calling as supported. The configured model string is therefore current-documentation compatible; actual project/key entitlement and live response behavior were not tested.

## Hosting configuration review

### Render

- `render.yaml` points services to `backend`, Python 3.12.13, installs `requirements.txt`, binds Uvicorn to `0.0.0.0:$PORT`, and health-checks `/health`.
- Web service uses one worker. Refund recovery runs every 5 minutes (bounded to 50 rows and 5 tries); evaluation cleanup runs hourly. Both cron services must receive the same intended staging/production `DATABASE_URL` as the web service, plus only the secrets they need.
- The web service does not declare a local persistent disk; PostgreSQL is the durable state store.
- `TRUSTED_PROXY_IPS` is declared as a dashboard-supplied value. If omitted or wrong, the app will ignore `X-Forwarded-For`; requests can collapse to a shared proxy peer for rate limiting. Confirm the immediate proxy peer behavior and set only the platform's verified proxy addresses/CIDRs. Never trust all forwarded addresses.
- The Render blueprint is named for staging. Do not repurpose its database or secrets for production without a reviewed environment-specific service configuration.

### Vercel

- Build: `npm run build`; output: `dist`; SPA route fallback is present.
- Set project root to `frontend`, set `VITE_API_BASE_URL` to the deployed HTTPS backend origin, and allow that exact Vercel origin in backend `CORS_ORIGINS`.
- No API rewrite/proxy is configured in Vercel; the public backend URL is required.

## Authoritative environment variable checklist

Set backend values on the Render web service and the corresponding scheduled services as noted. Never copy backend secrets to Vercel. “Required for demo” distinguishes core ordering from optional payment/evaluation/development features.

| Variable | Location | Required / secret | Purpose and production value |
|---|---|---|---|
| `APP_ENV` | Backend | Required; no | Set `production` on Render. |
| `DATABASE_URL` | Backend web + both cron jobs | Required; **secret** | PostgreSQL URL for that environment only. Verify identity before applying migrations or seed scripts. |
| `TEST_DATABASE_URL` | Backend tests only | Required for the release suite; **secret** | Dedicated isolated PostgreSQL test database. Test fixtures migrate/truncate it; never point it at main or staging. |
| `REQUIRE_TEST_DATABASE_URL` | Backend tests only | Required for the release suite; no | Set to `1` so tests fail closed instead of falling back to SQLite. |
| `JWT_SECRET_KEY` | Backend web + cron jobs that load Settings | Required; **secret** | Random, non-placeholder secret, at least 32 characters in production. |
| `JWT_ALGORITHM` | Backend | Optional; no | Defaults to `HS256`; retain unless deliberately changing token compatibility. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Backend | Optional; no | Defaults to 60. |
| `CORS_ORIGINS` | Backend web | Required; no | Exact comma-separated HTTPS frontend origins; no wildcard, localhost, or insecure origin. |
| `TRUSTED_PROXY_IPS` | Backend web | Operationally required when behind a forwarding proxy; no | Verified immediate proxy IPs/CIDRs only. Empty means ignore forwarded headers. |
| `GEMINI_API_KEY` | Backend web | Required for AI demo; **secret** | Server-side Gemini credential. Never use a `VITE_` name. |
| `GEMINI_MODEL` | Backend web | Optional; no | Configured compatible Gemini model; code default is `gemini-3.5-flash-lite`. Verify availability with the provider/account before demo. |
| `GEMINI_MAX_RETRIES` | Backend web | Optional; no | Defaults to 3; bounded 0–5. |
| `GEMINI_RETRY_BASE_SECONDS` | Backend web | Optional; no | Defaults to 1 second. |
| `GEMINI_RETRY_MAX_SECONDS` | Backend web | Optional; no | Defaults to 12 seconds. |
| `GEMINI_REQUEST_TIMEOUT_SECONDS` | Backend web | Optional; no | Defaults to 45 seconds. |
| `AGENT_MAX_TOOL_STEPS` | Backend web | Optional; no | Defaults to 6; bounded 1–12. |
| `AGENT_HISTORY_LIMIT` | Backend web | Optional; no | Defaults to 20; bounded 2–50. |
| `AGENT_TIMEOUT_SECONDS` | Backend web | Optional; no | Defaults to 45 seconds. |
| `EVAL_TOKEN_ENABLED` | Backend web | Optional; no | Keep `false` unless evaluation provisioning is required. |
| `EVAL_API_KEY` | Backend web | Required only when eval enabled; **secret** | At least 16 characters in production; deliver via `X-Eval-Key` to trusted evaluators only. |
| `EVAL_MAX_ACCOUNTS` | Backend web | Optional; no | Defaults to 500 active evaluation accounts. |
| `EVAL_RATE_LIMIT_PER_MINUTE` | Backend web | Optional; no | Defaults to 10 provisioning requests per client/minute. |
| `EVAL_ACCOUNT_TTL_MINUTES` | Backend web | Optional; no | Defaults to 120 minutes. |
| `EVAL_TOKEN_EXPIRE_MINUTES` | Backend web | Optional; no | JWT expiry for evaluation tokens; defaults to 120. |
| `AUTH_RATE_LIMIT_ENABLED` | Backend web | Optional; no | Defaults to true. Keep enabled. |
| `SIGNUP_RATE_LIMIT_PER_MINUTE` | Backend web | Optional; no | Defaults to 10. |
| `LOGIN_RATE_LIMIT_PER_MINUTE` | Backend web | Optional; no | Defaults to 20. |
| `SSE_DB_POLL_SECONDS` | Backend web | Optional; no | Defaults to 2 seconds; cross-worker tracking fallback. Set 0 only for a verified single-worker setup. |
| `GPS_FRESHNESS_SECONDS` | Backend web | Optional; no | Defaults to 60 seconds; bounds live operator-reported location disclosure. |
| `RAZORPAY_KEY_ID` | Backend web + refund cron | Optional unless payments enabled; key ID is not a private secret | Use Test Mode `rzp_test_...` for competition staging. |
| `RAZORPAY_KEY_SECRET` | Backend web + refund cron | Required with key ID; **secret** | Razorpay Test Mode secret; never frontend. |
| `RAZORPAY_WEBHOOK_SECRET` | Backend web + refund cron | Required with configured Razorpay pair; **secret** | Must match the Razorpay webhook configuration. |
| `RAZORPAY_API_BASE_URL` | Backend web + refund cron | Optional; no | Defaults to `https://api.razorpay.com/v1`; do not point to an untrusted host. |
| `RAZORPAY_TIMEOUT_SECONDS` | Backend web + refund cron | Optional; no | Defaults to 15 seconds. |
| `VITE_API_BASE_URL` | Vercel frontend build | Required for hosted frontend; public config | HTTPS backend origin, no trailing slash. Not a secret. |
| `VITE_SHOW_DEV_DIAGNOSTICS` | Local frontend only | Optional; no | Dev-only diagnostics toggle; do not enable for production. |
| `DEMO_OPERATOR_R001_PASSWORD` | Backend only when seeding/rotating operator | Required for new/rotated account; **secret** | Unique strong password; at least 12 chars in production. Do not place in Vercel or Git. |
| `DEMO_OPERATOR_R002_PASSWORD` | Backend only when seeding/rotating operator | Required for new/rotated account; **secret** | Unique strong password; at least 12 chars in production. |
| `DEMO_DELIVERY_OPERATOR_PASSWORD` | Backend only when seeding/rotating operator | Required for new/rotated account; **secret** | Unique strong password; at least 12 chars in production. |
| `DATASET_DIR` | Backend web / seed scripts | Optional; no | Defaults to `backend/data`. |
| `ASSUMED_DELIVERY_SPEED_KMH` | Backend web | Optional; no | Defaults to 22 km/h. |
| `DELIVERY_FEE_INR` | Backend web | Optional; no | Defaults to 0.00 INR. |
| `CONFIRMATION_TTL_SECONDS` | Backend web | Optional; no | Defaults to 300 seconds. |
| `HIGH_VALUE_THRESHOLD_INR` | Backend web | Optional; no | Defaults to ₹2,000. |
| `MCP_ENABLE_DNS_REBINDING_PROTECTION` | Backend web | Optional; no | Defaults to false; set according to MCP transport/network deployment. |
| `PYTHON_VERSION` | Render | Required by blueprint; no | Blueprint pins 3.12.13. |
| `PORT` | Render runtime | Platform-provided; no | Uvicorn binds to this value. Do not manually hardcode. |

## Verification evidence

| Check | Result |
|---|---|
| Python compile (`python3 -m compileall -q app scripts`) | **Passed** using host Python 3.14; syntax-only, not runtime compatibility proof. |
| Full backend PostgreSQL suite using `backend/.venv` Python 3.12.13 and `REQUIRE_TEST_DATABASE_URL=1` | **Passed: 115 tests** in 12m 20s. The target identity was checked as PostgreSQL and distinct from configured main/staging identities before execution. |
| Initial full-suite attempt with system Python 3.14 | **Did not run tests** — collection stopped due missing project dependencies. It made no database connection. |
| `npx tsc -b --noEmit` | **Passed**. |
| `npm run build` | **Passed**; Vite reported a 700.61 kB minified JS chunk advisory. |
| Migration upgrade/backfill/downgrade tests | Included in the full backend suite; no production migration was run. Two SQLite datetime-adapter deprecation warnings were emitted by the migration tests. |
| Secret source scan | A tracked-source pattern review found no private key values or retired demo password literals. Test fixtures and `.env.example` placeholders are not production credentials. No dedicated `gitleaks` binary was installed. `remediation.diff` was excluded and remains untracked. |
| Frontend bundle scan | No `localhost:8000`, Gemini key marker, JWT secret marker, Razorpay private-secret marker, webhook secret marker, or live Razorpay key pattern was present in the built output. |
| Localhost/hardcoded API review | Only Vite development proxy uses `localhost:8000`; production API origin is supplied through `VITE_API_BASE_URL`. |
| Live Render/Vercel/browser checks | Not run; no deployment action was authorized. |

## Files changed in this release branch

- `backend/app/auth/rate_limit.py` — cross-worker PostgreSQL per-key locking for rate-limit enforcement.
- `backend/app/api/orders.py` — releases the initial DB session before a long-running tracking stream.
- `render.yaml` — removed migration execution from web startup.
- `README.md` — corrected current phase and linked this audit.
- `DEPLOYMENT.md` — updated rate-limit and manual migration guidance.
- `docs/PHASE_11_STAGING_VALIDATION_REPORT.md` and `docs/FINAL_DEPLOYMENT_REPORT.md` — marked earlier deployment reports as historical snapshots to resolve status contradictions.
- `backend/tests/test_phase10_security.py` — added concurrent per-key rate-limit regression coverage.
- `docs/FINAL_RELEASE_AUDIT.md` — this report and environment checklist.
- `frontend/.env.example` is pre-existing user work and was preserved unchanged by this audit.

## Deployment steps

1. Configure Render's backend root as defined in `render.yaml`; populate each `sync:false` setting with environment-specific values. Set `APP_ENV=production`, exact `CORS_ORIGINS`, verified `TRUSTED_PROXY_IPS`, strong JWT secret, Gemini server key, and Razorpay **Test Mode** credentials if demonstrating payments.
2. Before any schema change, independently verify the Render `DATABASE_URL` identifies the intended staging database and take a backup/snapshot. From a controlled release environment using that verified URL, run `cd backend && alembic upgrade head`. Do not run this against the main database as part of the competition staging release.
3. Deploy the Render web service using its Uvicorn-only start command. Confirm `/health`, application startup, and that web and cron services point at the same intended environment database.
4. Configure the Razorpay Test Mode webhook URL/secret only after the backend URL exists; subscribe to the payment/refund events documented in `README.md`. No live Razorpay operations are part of this audit.
5. In Vercel set Root Directory to `frontend`, configure `VITE_API_BASE_URL` as the Render HTTPS origin, and verify that exact Vercel origin is allowed by backend CORS. Build and smoke-test signup/login, restaurant search, cart, preview/confirmation, order tracking, and the high-value confirmation flow.
6. For operator dashboards, create or rotate credentials through the controlled seeding path against the verified staging database. Do not use demo default credentials; do not put passwords into docs or frontend settings.

## Remaining limitations and priorities

1. Verify Render proxy peer addresses and set `TRUSTED_PROXY_IPS` correctly before opening public auth/evaluation routes; this cannot be inferred safely from the repository.
2. Configure staging/production secrets and Vercel's backend URL, then perform live staging smoke checks. Those account-side settings are not evidenced by this local code audit.
3. Retain a monitored refund recovery schedule and investigate rows at the retry ceiling. The gateway and PostgreSQL cannot share a transaction; the durable obligation/reconcile design is the mitigation.
4. Consider chunking the frontend bundle before a broader launch. Current build succeeds but emits a size warning.
5. For higher SSE concurrency, replace periodic per-stream DB polling with a shared event transport and measure DB load.

No code was pushed, merged, deployed, or run against main/staging databases during this audit.
