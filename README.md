# Twiggy Genie

AI-powered food ordering platform built for **India AI Open 2026 — Round 2 | AI Engineer (Build)**.

Repository: https://github.com/nakshatra-s08/Twiggy-Genie

## Current Status: Phase 1 Implemented

Phase 1 covers:
- Modular FastAPI backend foundation
- SQLAlchemy 2.x schema (`users`, `user_profiles`, `restaurants`, `dishes`) + Alembic migrations
- Strict dataset validation and idempotent upsert seeding (`R001`–`R120`, `D0001`–`D3000`)
- Argon2id + JWT authentication (`signup`, `login`, `me`)
- User-scoped profile retrieval and updates (`GET/PUT /api/profile`)
- Automated-evaluation user provisioning (`POST /api/eval/token`)

See [backend/README.md](backend/README.md) for setup, migration, seeding, testing, and API details.
