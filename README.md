# Twiggy Genie

AI-powered food ordering platform built for **India AI Open 2026 — Round 2 | AI Engineer (Build)**.

Repository: https://github.com/nakshatra-s08/Twiggy-Genie

## Current Status: Phase 3 Complete (Backend + Commerce + MCP + Genie Agent + React Frontend)

Implemented:
- **Phase 1:** FastAPI modular monolith, SQLAlchemy 2.x + Alembic on Neon PostgreSQL, dataset validation & idempotent seeding (`R001`–`R120`, `D0001`–`D3000`), Argon2id + JWT auth, user profiles, `POST /api/eval/token`.
- **Phase 2:** Shared commerce service layer (`restaurants`, `menu`, Haversine ETA + city-centre fallback, strict dietary/allergen guardrails, single-restaurant cart, cryptographic single-use 5-min confirmations, separate `> ₹2,000` explicit high-value approval endpoint `POST /api/orders/confirm-high-value`, atomic `SELECT ... FOR UPDATE` order placement, immutable order snapshots, deterministic lifecycle simulator & cancellation), REST commerce endpoints (`/api/restaurants`, `/api/cart`, `/api/orders`), and official MCP Python SDK v2 **Streamable HTTP server at `/mcp`** exposing the **exact 8 tools** with Bearer JWT auth.
- **Phase 3:** Gemini-powered Genie agent orchestrator (`google-genai`, configurable `GEMINI_API_KEY` & `GEMINI_MODEL`), persisted multi-turn conversations (`conversations`, `conversation_messages`), real-time SSE streaming (`/api/agent/conversations/{id}/messages/stream`), shared 8-tool adapter, same-turn `place_order` code guard, and responsive React 19 + TypeScript + Tailwind CSS v4 frontend with light/dark theme, live tool-call timeline, inline restaurant/dish cards, backend-synced live cart, separate high-value approval card, and order tracker.

See:
- [ARCHITECTURE.md](ARCHITECTURE.md) — system architecture, schema, guardrails, SSE protocol, confirmation flow, and MCP tool reference.
- [backend/README.md](backend/README.md) — backend setup, migrations, seeding, REST/SSE/MCP docs, and tests.
- [frontend/README.md](frontend/README.md) — frontend local dev and production build instructions.
