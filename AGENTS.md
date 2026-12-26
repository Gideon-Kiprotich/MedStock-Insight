# Repository Guidelines

MedStock Insight is an academic operational decision-support prototype (not clinical or production software): a FastAPI + SQLAlchemy/PostgreSQL backend and React 19 + TypeScript/Vite frontend. All API routes are under `/api/v1` except `/health` and `/docs`. Deeper domain/ML rules live in `.agents/skills/medstock-engineering/SKILL.md` and `docs/MEDSTOCK_INSIGHT_MASTER_DOCUMENTATION_FINAL.md`.

## Architecture and invariants

- `inventory_transactions` is the authoritative inventory ledger; `inventory_balances` is a maintained current-state representation. Consumption is derived from `CONSUMPTION` ledger transactions. Do not add a second authoritative source or mutate balances outside service/transactional pathways.
- Pipeline stages are deliberately separate: forecast -> risk projection -> redistribution recommendation -> human approval -> transfer. Forecasts, risk, scenarios, and analytics never mutate inventory. Recommendations are deterministic/feasible (not "optimal") and never execute transfers automatically.
- Transfer lifecycle is `APPROVED -> IN_TRANSIT -> COMPLETED`; dispatch writes source `TRANSFER_OUT`, completion writes destination `TRANSFER_IN`, and service code uses row locks/idempotency to prevent duplicate movements. Cancellation is rejected once in transit. Preserve these rules in `app/services/transfer.py`.
- Keep business/calculation logic in `app/services/`; routes in `app/api/routes/` handle HTTP/auth orchestration. Persistence/contract changes require matching `app/models/`, `app/schemas/`, and a new Alembic revision. `alembic/env.py` reads `app.core.config.get_settings()`; `app/db/migrations.py` contains a PostgreSQL enum guard needed by immutable historical migrations. Do not edit applied revisions; `scripts/init_db.py` (`create_all`) is not a migration substitute.
- Roles are `ADMINISTRATOR`, `SUPPLY_CHAIN_MANAGER`, `INVENTORY_OFFICER`; route-level `require_roles` in `app/api/deps.py` is authoritative. Facility-level read isolation is known-incomplete across list/dashboard/analytics/forecast/risk/audit/redistribution endpoints. Officers record ordinary movements only for their assigned facility and complete transfers only at their assigned destination; direct transaction entry rejects `TRANSFER_IN`/`TRANSFER_OUT`.
- Facility/medicine reference rows come from KMHFR/KEML (`data/kenya_reference.json`); operational inventory, users, orders, transfers, and history are synthetic. Keep the demonstration framing and badges (CONFIRMED/DERIVED/PREDICTED/RECOMMENDED). `lead_time_days` is stored on policies but not yet used by the risk calculation.

## Environment and setup

Use Python 3.11+ with `uv` and Node 24.15+/26+. Copy `.env.example` to private `.env`; PostgreSQL runs via Docker Compose at `127.0.0.1:15431`:

```sh
cp .env.example .env
docker compose up -d postgres
uv sync --extra dev
uv run --env-file .env alembic upgrade head
uv run --env-file .env python scripts/seed.py
```

- `scripts/seed.py` requires `MEDSTOCK_DEMO_PASSWORD` (>=12 chars) in the process environment, which is why `--env-file .env` matters for it; it is restricted to development/test/demonstration environments and accepts `--as-of YYYY-MM-DD`.
- Seeding is idempotent: reruns preserve existing ledgers, users, and transfers, and the demo password is hashed only when creating a missing user. Changing `MEDSTOCK_DEMO_PASSWORD` and reseeding does not rotate existing passwords. Use a fresh disposable database for demo resets; never reset a working database or target live data.
- Run backend: `uv run --env-file .env uvicorn app.main:app --reload --host 127.0.0.1 --port 8000` (`GET /health`, `/docs`).
- Run frontend: `npm --prefix frontend ci`, then `npm --prefix frontend run dev -- --host 127.0.0.1`. API base defaults to `http://127.0.0.1:8000/api/v1`; override with `VITE_API_BASE_URL` in `frontend/.env.local` (restart Vite). Browser origin must be listed in backend `CORS_ORIGINS`.
- `JWT_SECRET_KEY` is optional only for local development/test/demonstration (ephemeral key otherwise) and is required outside them. Config rejects debug outside local/test/demo, wildcard CORS, and unsupported algorithms.

## Tests and verification

- Backend: `uv run --env-file .env pytest -q`; focused: `uv run pytest -q tests/test_risk.py` or add `::test_name`; lint: `uv run ruff check .`.
- `tests/conftest.py` forces SQLite in-memory, `ENVIRONMENT=test`, `DEBUG=false`, and an ephemeral JWT key before app imports, so the default backend suite needs no Docker/PostgreSQL.
- `tests/test_postgres_hardening.py` is skipped unless `MEDSTOCK_POSTGRES_TEST_URL` is set to a localhost/127.0.0.1 database whose name starts with `phase11_`. It creates/drops temporary schemas and tests real PostgreSQL row-lock races; never point it at valuable data.
- `tests/test_hardening.py` covers auth/security, leakage guards, fingerprint stability, and the OpenAPI contract. `test_frontend_path_literals_match_openapi_contract` scans path literals in `frontend/src/api/client.ts` and requires each to match a FastAPI route (and operationIds unique): update backend routes and the frontend client together, then rerun this test.
- Frontend: `npm --prefix frontend test` (Vitest + Testing Library + jsdom; `src/test/setup.ts` mocks localStorage), `npm --prefix frontend run lint` (Oxlint), and `npm --prefix frontend run build` (`tsc -b && vite build`). Component tests often `vi.mock('../api/client')` with an explicit method list; add new `api` methods to those mocks when used.
- CI (.github/workflows/ci.yml) runs backend and frontend checks on pushes to main and phase/** and on pull requests. There are no pre-commit hooks, so run the checks locally before pushing.
- Operational verification scripts: `scripts/evaluate_phase10.py [--output path]`, read-only `scripts/verify_phase9.py`, `scripts/data_quality_report.py`, `scripts/verify_kenya.py`. `scripts/live_e2e.py --base-url ...` needs `MEDSTOCK_E2E_ADMIN_PASSWORD`/`MEDSTOCK_E2E_OFFICER_PASSWORD` and mutates a disposable demo API. `scripts/verify_phase11.py` needs disposable `phase11_` databases and `MEDSTOCK_REPRO_COMPARE_URL`.

## Code style and conventions

- Python: four-space indentation, `snake_case` functions/modules, `PascalCase` classes, type annotations. Ruff enables `E`, `F`, `W`, `I` with line length 100 (`E501` disabled); historical `alembic/versions/202609*.py` revisions ignore `I001` because applied migrations are immutable.
- TypeScript: two-space indentation, `camelCase` variables/functions, `PascalCase` component files (e.g. `DashboardPage.tsx`). Strict tsconfig enables `noUnusedLocals`/`noUnusedParameters`, `verbatimModuleSyntax`, and `erasableSyntaxOnly`; use `import type` for type-only imports.
- Frontend auth uses a bearer JWT stored in `localStorage`; `frontend/src/api/client.ts` clears stored token/user and dispatches `auth-expired` on HTTP 401. Preserve this behavior and the existing `api` client pattern.

## Phase Workflow

- Work on one phase at a time, on a branch named `phase/NN-short-name`.
- Change only what the phase asks for. Report other problems, do not fix them.
- For a bug fix, write the test first and confirm it fails, then fix it.
- A phase is done only when `pytest -q`, `ruff check .`, and in `frontend/`
  `npm run lint`, `npm test` and `npm run build` all pass.
- Record each phase in `docs/phases/phase-NN-short-name.md`: problem, change,
  files, tests, verification results, known limitations.
- Commit messages: short, imperative, one line.
- Push the phase branch. Never merge into or push to `main`.
