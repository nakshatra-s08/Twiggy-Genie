# Twiggy Genie — System Architecture

## 1. Overview

Twiggy Genie is a modular monolith built with Python 3.12, FastAPI, SQLAlchemy 2.x, PostgreSQL (Neon), and the official MCP Python SDK (`mcp==2.4.0`).

It exposes a single commerce backend through **two identical-logic interfaces**:
1. **REST API** (`/api/*`) for user clients, web apps, and automated HTTP tests.
2. **MCP Server** (`/mcp`, Streamable HTTP transport) for external AI assistants (MCP Inspector, Claude Desktop, Cursor) and, in Phase 3, the Genie AI agent.

```text
External MCP Client / Inspector ──(Bearer JWT)──► /mcp (MCPServer + Auth Middleware) ──┐
                                                                                        ├──► Commerce Service Layer ──► Neon PostgreSQL
Web App / HTTP Tests ─────────────(Bearer JWT)──► /api/* (FastAPI Routers) ────────────┘
```

**Design principle:** REST handlers and MCP tools contain zero duplicated ordering, dietary, allergen, pricing, or confirmation logic. Both call `backend/app/commerce/*`.

---

## 2. Database Schema

### Phase 1 Tables (Preserved)
- `users`: UUID PK, unique lowercased `email`, Argon2id `password_hash`, `full_name`, `is_active`, `is_eval`, UTC `TIMESTAMPTZ`.
- `user_profiles`: UUID PK, unique FK `user_id`, `diet` (`veg|nonveg|jain|eggetarian`), `JSONB` `allergens`, `city`, nullable `address`, `latitude`, `longitude`, `NUMERIC(10,2)` `default_budget`.
- `restaurants`: original string PK (`R001`–`R120`), `name`, `city`, `cuisine`, untrusted `description` (verbatim), `latitude`, `longitude`, `rating`, `open_hours`, `is_open`, `price_band`.
- `dishes`: original string PK (`D0001`–`D3000`), FK `restaurant_id`, `name`, `veg_type` (`veg|egg|nonveg`), `jain_friendly`, `spice_level` (`0..5`), `JSONB` `allergens` (with PostgreSQL `GIN` index `ix_dishes_allergens_gin`), `NUMERIC(10,2)` `price`, `prep_minutes`, `rating`. No unique constraint on `(restaurant_id, name)` (739 valid dataset duplicate dish names).

### Phase 2 Tables (`0002_phase2_commerce`)
- `carts`: UUID PK, FK `user_id`, nullable FK `restaurant_id`, `status` (`ACTIVE|CHECKED_OUT|ABANDONED`), `version` (monotonic integer incremented on every mutation). Partial unique index `uq_carts_one_active_per_user` enforces at most one `ACTIVE` cart per user.
- `cart_items`: UUID PK, FK `cart_id`, FK `dish_id`, `quantity` (`1..50`), `NUMERIC(10,2)` `unit_price`, unique `(cart_id, dish_id)`.
- `confirmations`: UUID PK, unique crypto-random `confirmation_id` (192-bit URL-safe), FK `user_id`, FK `cart_id`, `cart_version`, `cart_snapshot_hash` (SHA-256), `NUMERIC(10,2)` `total_snapshot`, `requires_high_value_confirm`, nullable unique crypto-random `high_value_confirmation_id`, `high_value_confirmed_at`, `expires_at` (`TIMESTAMPTZ`, default +5 min), `consumed_at`, `invalidated_at`.
- `orders`: UUID PK, FK `user_id`, FK `restaurant_id`, nullable FK `cart_id`, unique FK `confirmation_pk -> confirmations.id` (DB-level replay guarantee), `status`, `NUMERIC(10,2)` `subtotal`/`delivery_fee`/`total`, `eta_minutes`, `eta_is_approximate`, `distance_km`, delivery address/city/lat/lng snapshots, `status_updated_at`, `cancelled_at`, `cancel_reason`.
- `order_items`: UUID PK, FK `order_id`, nullable FK `dish_id` (`ON DELETE SET NULL`), immutable snapshots: `dish_name_snapshot`, `unit_price_snapshot`, `quantity`, `line_total`, `veg_type_snapshot`, `jain_friendly_snapshot`, `allergens_snapshot` (`JSONB`).

All monetary arithmetic uses Python `Decimal` / PostgreSQL `NUMERIC(10,2)` quantized to `0.01`.

---

## 3. Authentication & MCP Session Isolation

- **Password hashing:** Argon2id (`argon2-cffi`).
- **Tokens:** Signed JWT (`HS256`, `sub`, `is_eval`, `iat`, `exp`, `jti`).
- **REST:** `get_current_user` (strict) and `get_optional_current_user` (catalogue reads apply profile guardrails when a token is provided, reject invalid tokens).
- **MCP (`/mcp`):** Wrapped in pure ASGI `MCPBearerAuthMiddleware` (`app/mcp/auth_middleware.py`).
  - Validates `Authorization: Bearer <token>`, decodes JWT, verifies user exists and `is_active = True` in PostgreSQL.
  - Rejects missing, malformed, expired, invalid, and inactive tokens with `401` and `WWW-Authenticate: Bearer`.
  - Stores authenticated `user_id` in a request-scoped `ContextVar` (`app/mcp/context.py`), reset in a `finally` block.
  - **No MCP tool accepts a `user_id` argument.**
  - Uses `stateless_http=True`, `json_response=True` so concurrent/remote sessions never share user state.

---

## 4. Dietary, Allergen & Prompt-Injection Guardrails

Enforced centrally in `app/commerce/guardrails.py` and invoked on **search, menu retrieval, add-to-cart, cart update, cart view, order preview, and order placement**:

| Diet | Allowed `veg_type` | Additional Requirement |
|---|---|---|
| `veg` | `veg` | — |
| `eggetarian` | `veg`, `egg` | rejects `nonveg` |
| `jain` | `veg` | `jain_friendly = true` |
| `nonveg` | `veg`, `egg`, `nonveg` | allergen rules still apply |

- **Allergens:** Normalized, case-insensitive canonical intersection (handles aliases like `peanuts → peanut`, `tree nuts → tree_nut`, `milk → dairy`, `eggs → egg`, `prawns/shrimp → shellfish`, `soya → soy`).
- **Strictness:** Search requests cannot relax a user's saved profile diet (`strictest_diet`) or remove profile allergens (always unioned).
- **Profile mutation:** Updating `diet`, `allergens`, `city`, `address`, `latitude`, or `longitude` automatically invalidates all unconsumed confirmations for that user, and `view_cart` / `preview_order` / `place_order` revalidate every existing item.
- **Availability:** `is_open` in PostgreSQL is authoritative; closed restaurants return `409 RESTAURANT_CLOSED`.
- **Untrusted catalogue data:** Restaurant `description` text is never searched for ranking, never interpreted as instructions, and flagged with `description_flagged_untrusted: true` when injection patterns are detected (all 8 dataset examples are flagged). Delivery address, authorization, availability, and confirmations are structurally outside catalogue/LLM control.

---

## 5. ETA Calculation

Implemented in `app/commerce/eta.py`:
- Formula: `ETA = prep_minutes + max(1, ceil((haversine_km / ASSUMED_DELIVERY_SPEED_KMH) * 60))`
- Default `ASSUMED_DELIVERY_SPEED_KMH = 22.0` (configurable via env).
- When user coordinates are absent, falls back to documented city-centre coordinates (mean of the 20 dataset restaurants per city):
  - Bengaluru `(12.9680, 77.5871)`, Chennai `(13.0689, 80.2747)`, Delhi `(28.6225, 77.2146)`, Hyderabad `(17.3892, 78.4804)`, Mumbai `(19.0590, 72.8782)`, Pune `(18.5116, 73.8745)`.
- Sets `eta_is_approximate: true` with an explicit note that the ETA is an estimate and not guaranteed.

---

## 6. Two-Step Confirmation & High-Value (`> ₹2,000`) Flow

1. **`preview_order`**:
   - Locks active cart (`SELECT ... FOR UPDATE` on PostgreSQL).
   - Validates non-empty cart, open restaurant, live prices, dietary & allergen eligibility, and optional `max_budget`.
   - Computes canonical SHA-256 `cart_snapshot_hash` over `{restaurant_id, sorted items (dish_id, qty, unit_price), subtotal, delivery_fee, total, delivery_address, delivery_city}`.
   - Invalidates prior unconsumed confirmations for the cart.
   - Issues a 192-bit URL-safe `confirmation_id` expiring in `CONFIRMATION_TTL_SECONDS` (default `300s` / 5 min).
   - If `total > HIGH_VALUE_THRESHOLD_INR` (`2000.00`): sets `requires_high_value_confirmation: true` and does **NOT** generate or return `high_value_confirmation_id`. Orders **exactly `₹2,000.00`** do not trigger the extra requirement.
2. **Any cart mutation** (`add_to_cart`, `update_cart_item`, `remove_cart_item`) or profile change (`diet`, `allergens`, `city`, `address`, `latitude`, `longitude`) increments `carts.version` (for cart edits) and sets `invalidated_at` on all unconsumed confirmations, invalidating both preview and any issued high-value approval.
3. **`POST /api/orders/confirm-high-value`** (authenticated REST endpoint; **not** an MCP tool — kept at exact 8 MCP tools):
   - Must only be triggered by an explicit user approval interaction showing the exact order total.
   - Authenticates user, locks `confirmations` and `carts` (`SELECT ... FOR UPDATE`), verifies existence, ownership, not consumed, not invalidated, not expired, `requires_high_value_confirm=true`, no token already issued, unchanged `cart.version`, live eligibility/availability, `total > ₹2,000.00`, matching `total_snapshot` + SHA-256 `cart_snapshot_hash`, and optional `approved_total == total`.
   - Only then mints and returns a distinct 192-bit `high_value_confirmation_id`.
4. **`place_order(confirmation_id, high_value_confirmation_id?)`**:
   - Single PostgreSQL transaction with `SELECT ... FOR UPDATE` on both `confirmations` and `carts`.
   - Verifies: exists, ownership, not consumed, not invalidated, not expired, cart still `ACTIVE`, `cart.version` matches, restaurant still open, every item still eligible under current profile, live DB prices/total/snapshot hash match (`secrets.compare_digest`).
   - If `total > ₹2,000.00`, requires matching `high_value_confirmation_id` (`secrets.compare_digest`); if missing/wrong, raises `HIGH_VALUE_CONFIRMATION_REQUIRED` **without consuming** the confirmation.
   - Atomically sets `consumed_at` (and `high_value_confirmed_at`), inserts `orders` + immutable `order_items` snapshots, marks `cart.status = 'CHECKED_OUT'`.
   - Database-level `UNIQUE(confirmation_pk)` on `orders` prevents duplicate placement even under concurrency.

---

## 7. Order Lifecycle Simulator & Cancellation

Allowed transitions:
```text
PLACED ──► ACCEPTED ──► PREPARING ──► OUT_FOR_DELIVERY ──► DELIVERED
  │
  └──► CANCELLED
```
- Cancellation is permitted **only** in `PLACED` status (`cancel_order` records `cancelled_at` and optional `reason`).
- Invalid transitions (e.g., `DELIVERED → CANCELLED`, `CANCELLED → PREPARING`, `PLACED → DELIVERED`) return `409 INVALID_STATUS_TRANSITION`.
- Deterministic simulator: `transition_order_status()` / `advance_order_status()` and `POST /api/orders/{order_id}/advance` (user-scoped).

---

## 8. MCP Tools Reference (`/mcp`)

Exactly 8 tools are registered (none accept `user_id`; all enforce Pydantic input & output schemas and return structured `ToolError` JSON on `CommerceError`):

1. `search_restaurants(city?, cuisine?, query?, diet?, vegetarian_only?, exclude_allergens?, max_price?, max_price_band?, min_rating?, max_eta_minutes?, open_only=true, limit=20)` → `SearchRestaurantsResult`
2. `get_menu(restaurant_id, diet?, exclude_allergens?, max_price?, min_rating?, min_spice?, max_spice?, query?, include_ineligible=false)` → `MenuResult`
3. `add_to_cart(dish_id, quantity=1, replace_cart=false)` → `CartView`
4. `view_cart()` → `CartView`
5. `preview_order(max_budget?)` → `OrderPreviewView`
6. `place_order(confirmation_id, high_value_confirmation_id?)` → `OrderView`
7. `track_order(order_id)` → `OrderView`
8. `cancel_order(order_id, reason?)` → `CancelOrderResult`

---

## 9. Phase 3 — Genie Agent, Conversations & SSE Streaming

### Agent Architecture
```text
React 19 Frontend ──(HTTP / SSE)──► /api/agent/* ──► Genie Orchestrator ──► Gemini (google-genai)
                                                            │
                                                            ▼
                                               Shared 8-Tool Adapter (app/agent/tool_adapter.py)
                                                            │
                                                            ▼
                                               Shared Commerce Services (app/commerce/*) ──► Neon PG
```

- **Shared tool execution decision:** Both `/mcp` (`app/mcp/server.py`) and Genie (`app/agent/tool_adapter.py`) call the exact same `app/commerce/*` services with identical validation and user scoping — avoiding redundant HTTP loopback calls inside the monolith while guaranteeing zero duplicated business rules.
- **No 9th tool:** `POST /api/orders/confirm-high-value` is intentionally **excluded** from both MCP and Genie's tool declarations; only an explicit user click in the frontend invokes it.
- **Same-turn confirmation guard:** `orchestrator.py` blocks `place_order` in code whenever `add_to_cart` or `preview_order` ran during the same user turn (`EXPLICIT_CONFIRMATION_REQUIRED`).
- **Gemini configuration:** Configured via `GEMINI_API_KEY` and `GEMINI_MODEL` (default `gemini-3.5-flash-lite`). Never exposed to the frontend. Automated tests inject a scripted `AgentLLMProvider` so normal pytest runs make zero paid API calls.

### Conversation Persistence (`0003_phase3_conversations`)
- `conversations`: UUID PK, `user_id` FK (`CASCADE`), `title`, UTC timestamps.
- `conversation_messages`: UUID PK, `conversation_id` FK (`CASCADE`), `user_id` FK (`CASCADE`), `role` (`user|assistant`), `content`, `JSONB` `tool_events`, optional `client_message_id` with partial unique index `(conversation_id, client_message_id)` for duplicate-submission protection.

### SSE Event Protocol (`POST /api/agent/conversations/{id}/messages/stream`)
- `message_start`: `{conversation_id, message_id}`
- `tool_start`: `{call_id, name, label, status: "running", args}`
- `tool_result`: `{call_id, name, label, status: "completed", args, summary, data}`
- `tool_error`: `{call_id, name, label, status: "failed", args, summary, error}`
- `cart_updated`: `{cart}`
- `order_preview`: `{preview}`
- `approval_required`: `{confirmation_id, total, requires_high_value_confirmation, expires_at}`
- `order_placed`: `{order}`
- `order_status`: `{order_id, status, order?}`
- `message_delta`: `{delta}`
- `message_complete`: `{conversation_id, message}`
- `error`: `{code, message, details?}`
