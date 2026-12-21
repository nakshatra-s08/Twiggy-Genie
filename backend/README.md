# Twiggy Genie Backend — Phase 1

## Requirements
- Python 3.12+
- PostgreSQL (Neon recommended, or local PostgreSQL)
- `uv` (recommended) or `pip`

## 1. Setup Environment

```bash
cd backend
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r requirements.txt
cp .env.example .env
```

Edit `backend/.env` and set:

```env
DATABASE_URL=postgresql://USER:PASSWORD@HOST/DBNAME?sslmode=require
JWT_SECRET_KEY=<generate with: python -c "import secrets; print(secrets.token_urlsafe(32))">
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=60
APP_ENV=development
```

Both `postgresql://` and `postgresql+psycopg://` URLs are accepted; the app automatically normalizes them to `psycopg` v3.

## 2. Inspect Dataset

```bash
python -m scripts.inspect_dataset --dataset-dir ../twiggy_genie_v1
```

## 3. Run Alembic Migrations

```bash
alembic upgrade head
```

To verify rollback/re-apply locally on an empty database:
```bash
alembic downgrade base && alembic upgrade head
```

## 4. Seed Dataset (Idempotent)

```bash
python -m scripts.seed_database --data-dir data
```

Safe to re-run multiple times — performs transactional upserts on original `R001`–`R120` and `D0001`–`D3000` IDs without creating duplicates.

## 5. Run the Backend

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Health check: `http://localhost:8000/health`
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

## 6. Run Automated Tests

Against an isolated PostgreSQL test database:
```bash
TEST_DATABASE_URL="postgresql+psycopg://..." pytest -v
```

Without `TEST_DATABASE_URL`, pytest uses an isolated temporary SQLite file in a temp directory (never touching production data).
