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

When `total > ₹2,000.00`:
- `preview_order` returns `requires_high_value_confirmation: true`, `confirmation_id`, and a distinct `high_value_confirmation_id`.
- Calling `place_order` with only `confirmation_id` returns `HIGH_VALUE_CONFIRMATION_REQUIRED` **without consuming** the confirmation.
- Calling `place_order` with **both** `confirmation_id` and `high_value_confirmation_id` atomically consumes both and creates the order.

## 7. Run Automated Tests

Always use the **separate** test database (`TEST_DATABASE_URL`):
```bash
TEST_DATABASE_URL="postgresql+psycopg://..." pytest -v
```

Never point `TEST_DATABASE_URL` at your main seeded database.

## 8. Known Limitations
- `order_lifecycle` simulation is advanced via explicit service calls or `POST /api/orders/{order_id}/advance` (no background timer daemon yet).
- Single-restaurant active cart only (`DIFFERENT_RESTAURANT` returned unless `replace_cart=true`).
- No Genie conversational agent or Gemini integration yet (Phase 3).
- No frontend UI yet (Phase 3).
