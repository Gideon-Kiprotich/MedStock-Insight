# MedStock Insight — Master System Documentation

## 1. Document Control & Academic Metadata

- **Formal Project Title (approved proposal, unchanged):** *A Machine Learning-Based Decision Support System for Medicine Stockout Prediction and Inter-Facility Redistribution in the Kenyan Health-Supply-Chain Context*
- **Operational Software Name:** MedStock Insight (`v0.1.0`)
- **Documentation Date:** 2027-01-02
- **Repository Branch / Baseline:** `docs/final-update` branched from `main` at commit `d47d107` (*Merge phase 20 donor choice*)
- **Academic Baseline:** [Medicine_Stockout_Prediction_Final_Year_Project_Proposal.docx](reference/Medicine_Stockout_Prediction_Final_Year_Project_Proposal.docx) (September 2026). The proposal title, main objective, seven specific objectives, and six research questions are preserved verbatim.
- **Supersedes:** Earlier November 2026 drafts in `docs/reference/` (`MEDSTOCK_INSIGHT_MASTER_DOCUMENTATION.md`) and `docs/` (`MEDSTOCK_INSIGHT_MASTER_DOCUMENTATION_FINAL.md`, `MEDSTOCK_INSIGHT_MASTER_DOCUMENTATION_TECHNICALLY_REVIEWED.md`, `MEDSTOCK_INSIGHT_TECHNICAL_ACCURACY_REVIEW.md`).
- **Evidence Policy:** Every architectural fact, constant, endpoint, table, migration, and status in this document is taken from the live codebase, Alembic migrations, automated tests, `docs/phases/`, `docs/evaluation/`, and Git history. Evaluation numbers come exclusively from `docs/evaluation/` and describe **synthetic demonstration data**.

> **Demonstration & Safety Boundary:** MedStock Insight is an academic operational decision-support prototype. It is **not** clinical software, prescribing software, a diagnostic tool, an autonomous procurement engine, an autonomous physical transfer system, or a national health-system integration (e.g., KEMSA iLMIS). All operational inventory, users, orders, transfers, alerts, and consumption histories are synthetic demonstration data.

---

## 2. Executive Summary & System Overview

MedStock Insight is a full-stack web application built with **FastAPI + SQLAlchemy + PostgreSQL** on the backend and **React 19 + TypeScript + Vite + Tailwind CSS + Recharts** on the frontend. It demonstrates an end-to-end, human-in-the-loop supply-chain decision-support workflow:

1. Maintain a centralized ledger of facility-medicine inventory movements, batches, expiries, and purchase orders.
2. Derive daily consumption and correct censored zero/partial observations on stockout days.
3. Generate daily demand forecasts (`MOVING_AVERAGE_7D` or `RANDOM_FOREST`) individually or via bulk background refresh jobs.
4. Compute deterministic projected-inventory trajectories and stockout-risk assessments incorporating safety stock, policy lead time, confirmed incoming purchase orders, open transfers, and expired batch exclusions.
5. Synchronize operational alerts (`STOCKOUT_RISK`, `EXPIRY`, `ORDER_OVERDUE`) with acknowledgement and escalation reopening.
6. Calculate suggested purchase-order quantities and manage order creation, receiving, cancellation, short closure, and supplier delivery performance.
7. Identify projected shortages and usable surplus across eligible facilities and produce deterministic single-donor or multi-donor redistribution recommendations (up to 3 donors, expiry-first, haversine distance, 3-day donor margin).
8. Require explicit human approval and track approved transfers through `APPROVED -> IN_TRANSIT -> COMPLETED` (or pre-transit `CANCELLED`), updating the inventory ledger transactionally with row locks and idempotency guards.
9. Provide read-only what-if scenario replay, decision analytics, role-appropriate dashboards, and audit logging.

### Reference Data vs. Synthetic Operational Data

| Layer | Source | Count / Scope | Status |
| --- | --- | --- | --- |
| Facilities | Public KMHFR registry records (`data/kenya_reference.json`, retrieved 2026-09-30) | 9 Nairobi facilities (6 Ministry of Health configured `transfer_eligible=true`; 3 private facilities reference-only) | Reference identity only; transfer eligibility is prototype configuration |
| Medicines | Kenya Essential Medicines List 2023 (`data/kenya_reference.json`) | 51 distinct formulation/strength records across 11 categories (AWaRe populated for 5 verified formulations) | Reference catalogue only |
| Operational data | `scripts/seed.py` (seed `20260930`, synthetic profiles) | 248 facility-medicine policy series, 730 days per series (181,040 synthetic consumption rows in a clean seeded DB), demo users, sample batches, sample PO, sample transfers | **Synthetic demonstration data** |

The UI enforces demonstration framing via `DemonstrationBanner.tsx` and semantic badges (`DataBadge.tsx`): `CONFIRMED`, `DERIVED`, `PREDICTED`, and `RECOMMENDED`.

---

## 3. Approved Proposal Alignment & Requirements Traceability

Status definitions used strictly below:
- **implemented** — working backend and/or frontend implementation exists in the repository with test coverage.
- **partial** — core functionality exists, but a material aspect named in the requirement/objective/question is missing, simplified, or limited to synthetic data.
- **not implemented** — no implementation exists in the repository.

### 3.1 Main Objective (Approved Proposal §7, unchanged)

> To design, develop, and evaluate a machine learning-based decision-support system that forecasts medicine demand, assesses stockout risk, and recommends inter-facility redistribution actions using historical consumption and inventory data in the Kenyan health-supply-chain context.

### 3.2 Specific Objectives 1–7 (Approved Proposal §8, unchanged)

| # | Approved Objective | Status | Primary Evidence | Notes |
| --- | --- | --- | --- | --- |
| 1 | To analyse medicine inventory, consumption, replenishment, and stockout variables relevant to facility-level medicine availability. | **partial** | `app/services/forecasting.py`, `app/services/risk.py`, `scripts/data_quality_report.py`, `docs/kenya-data-quality-report.md` | Variables are modelled and analysed on synthetic operational data plus KMHFR/KEML reference metadata; no approved real facility operational dataset was available. |
| 2 | To design and develop a centralized inventory-management module for facilities, medicines, batches, transactions, and consumption records. | **partial** | `app/services/inventory.py`, `app/services/batches.py`, `app/services/consumption.py`, `app/api/routes/facilities.py`, `app/api/routes/medicines.py`, `frontend/src/pages/InventoryPage.tsx`, `BatchesPage.tsx`, `ConsumptionLogPage.tsx` | Ledger, balances, FEFO batches, expiry write-offs, consumption log, ordering/receiving, and read/create APIs for facilities and medicines exist. Facility/medicine editing/deletion, historical data import, and general batch CRUD are not implemented. |
| 3 | To develop and compare selected demand-forecasting models using historical facility-level medicine consumption data. | **implemented** | `app/services/forecasting.py`, `app/services/analytics.py`, `app/services/evaluation_report.py`, `docs/evaluation/results.md` | Compares `MOVING_AVERAGE_7D` and `RANDOM_FOREST` (plus `ROP` baseline in warning backtest) on chronological holdouts/backtests with MAE, RMSE, and WAPE. Evaluated on synthetic data only; external validity is not established. |
| 4 | To develop a stockout-risk assessment mechanism that uses daily demand forecasts together with current inventory, confirmed incoming stock, safety stock, replenishment lead time, and relevant historical information. | **implemented** | `app/services/risk.py`, `app/models/core.py` (`RiskAssessment`), `tests/test_lead_time.py`, `tests/test_open_transfers.py`, `tests/test_batches.py` | Since Phases 10, 12, and 17, risk uses daily forecasts, usable stock (excluding expired batches), safety stock, confirmed incoming POs, open transfers, and policy `lead_time_days` (computing `order_by_date` and `order_too_late`). Historical supplier delays are not modelled into risk. |
| 5 | To develop an inter-facility redistribution recommendation mechanism that identifies projected shortages and usable surplus while enforcing explicit inventory constraints. | **implemented** | `app/services/redistribution.py`, `app/services/geo.py`, `app/services/transfer.py`, `tests/test_redistribution_commitments.py`, `tests/test_redistribution_trajectory.py`, `tests/test_donor_plan.py` | Deterministic feasible single-donor (`redistribution-1.2`) and multi-donor plan (`redistribution-1.3`) recommendations enforce usable stock, safety stock, open commitments, expiry-first ordering, haversine distance, 3-day donor margin, max 3 donors, and human approval before transfer execution. |
| 6 | To develop a decision-support dashboard and alert system that presents forecasts, stockout-risk information, surplus, and redistribution recommendations to authorized users. | **implemented** | `app/services/dashboard.py`, `app/services/alerts.py`, `app/api/routes/alerts.py`, `frontend/src/pages/DashboardPage.tsx`, `AlertsPage.tsx`, `RedistributionPage.tsx`, `StockoutRiskPage.tsx` | Unified persisted `alerts` table (Phase 18), acknowledgement, escalation reopening, sidebar badge, dashboard read model, risk/forecast/redistribution explanations, and RBAC + officer facility scoping are implemented. No external notification delivery (email/SMS) or background scheduler exists. |
| 7 | To evaluate the predictive and operational performance of the proposed approach against conventional forecasting and inventory baselines using temporal test data. | **implemented** | `app/services/backtest.py`, `app/services/evaluation_report.py`, `scripts/build_evaluation.py`, `scripts/build_donor_choice.py`, `docs/evaluation/results.md`, `docs/evaluation/donor-choice.md` | Evaluates `ROP`, `MA7`, and `RANDOM_FOREST` via chronological backtest (warning precision/recall/F1 with 95% series-bootstrap CIs, warning days, days-to-breach MAE, shortage error, simulated redistribution coverage, donor-choice policies) on synthetic data. Deliveries/transfers and expiry are excluded from backtest simulation. |

### 3.3 Research Questions 1–6 (Approved Proposal §9, unchanged)

| RQ | Approved Research Question | Status | Evidence & Missing Gap |
| --- | --- | --- | --- |
| RQ1 | Which inventory, consumption, and supply-chain variables are useful for forecasting medicine demand and identifying potential stockout conditions? | **partly answered** | `app/services/forecasting.py` and `app/services/risk.py` incorporate lag 1/7, rolling 7/28-day means, weekday, stockout-censored demand reconstruction, safety stock, lead time, usable stock, POs, and open transfers; still missing is an empirical feature-importance study on real facility operational data. |
| RQ2 | How accurately can selected statistical and machine-learning methods forecast daily medicine consumption at facility level? | **answered** | On the synthetic 14-day holdout in `evaluation/results.md` §5 (248 series, 3,471 observations), `RANDOM_FOREST` outperforms `MA7` (MAE 1.9627 vs 2.8807; RMSE 3.5335 vs 4.5399; WAPE 26.00% vs 38.16%); still missing is validation on real-world facility demand data. |
| RQ3 | How effectively can forecast demand, current stock, replenishment lead time, safety stock, and incoming stock be combined to identify the timing and magnitude of potential stockouts? | **answered** | `app/services/risk.py` and `evaluation/results.md` §§1–3 show the deterministic day-by-day trajectory achieves days-to-breach MAE of 0.722–0.775 days and shortage error of 0.124–0.163 on synthetic backtests; still missing is evaluation with live deliveries, transfers, and variable lead times included in the backtest. |
| RQ4 | How can projected shortages and multi-facility surplus be combined to produce feasible inter-facility redistribution recommendations? | **answered** | `app/services/redistribution.py`, `app/services/geo.py`, and `evaluation/donor-choice.md` demonstrate single-donor and multi-donor (max 3, expiry-first, haversine distance, 3-day donor margin) feasible allocations covering 0.842–0.887 of simulated shortage; still missing is batch-expiry simulation in the evaluation, road distance/transport cost, and mathematical optimization. |
| RQ5 | How effectively can predictive information and redistribution recommendations be presented through a decision-support interface to authorized users? | **partly answered** | `frontend/src/pages/` and `frontend/src/test/` implement and unit-test role-scoped dashboards, `CONFIRMED`/`DERIVED`/`PREDICTED`/`RECOMMENDED` badges, explanations, alerts, ordering, batches, and donor-plan views; still missing is a formal human user study or usability trial with healthcare staff. |
| RQ6 | How does the proposed predictive approach compare with conventional demand-forecasting and reorder-point baselines on unseen temporal data? | **answered** | `app/services/backtest.py` and `evaluation/results.md` compare `ROP`, `MA7`, and `RANDOM_FOREST` directly on unseen chronological windows, showing `RANDOM_FOREST` wins on 14-day point forecast error while `ROP` achieves higher warning recall (0.974–0.976) and redistribution coverage (0.859–0.882); still missing is confirmation of this trade-off on real Kenyan facility data. |

### 3.4 Functional Requirements FR1–FR17 (Approved Proposal §12.1)

| ID | Requirement | Status | Primary Evidence |
| --- | --- | --- | --- |
| FR1 | Authentication and authorization (role- and facility-level) | **implemented** | `app/api/deps.py`, `app/core/security.py`, `app/services/access.py`, `tests/test_facility_scope.py`, `tests/test_officer_network_scope.py` |
| FR2 | Facility management | **partial** | `app/api/routes/facilities.py` (list & admin create only; no update/delete/archive UI or endpoint) |
| FR3 | Medicine management (categories, units, lead times, safety stock) | **partial** | `app/api/routes/medicines.py` (list/create; policies seeded in DB — no policy editing API/UI, no medicine update/delete) |
| FR4 | Batch and expiry management | **implemented** | `app/services/batches.py`, `app/api/routes/batches.py`, `frontend/src/pages/BatchesPage.tsx`, `alembic/versions/20270102_batches.py` (FEFO consumption, receipt batching, expiry exclusion, write-off via `ADJUSTMENT_OUT`; no general batch edit UI) |
| FR5 | Inventory transactions (receipts, consumption, adjustments, transfers, balances) | **implemented** | `app/services/inventory.py`, `app/services/transfer.py`, `app/api/routes/inventory.py`, `frontend/src/pages/InventoryPage.tsx` |
| FR6 | Consumption history | **implemented** | `app/services/consumption.py`, `app/services/forecasting.py` (`build_daily_consumption`, `build_demand_series`), `frontend/src/pages/ConsumptionLogPage.tsx` |
| FR7 | Data import (validated historical datasets) | **not implemented** | No import API, UI, or `data_import_jobs` / `data_import_errors` tables exist in `app/` or `alembic/versions/` |
| FR8 | Demand forecasting (daily predictions + model/version metadata) | **implemented** | `app/services/forecasting.py`, `app/services/refresh.py`, `app/api/routes/forecasts.py`, `frontend/src/pages/ForecastsPage.tsx` |
| FR9 | Stockout-risk assessment (projected inventory + risk classification) | **implemented** | `app/services/risk.py`, `app/api/routes/risk.py`, `frontend/src/pages/StockoutRiskPage.tsx` |
| FR10 | Alerts (generated when configured conditions are met) | **implemented** | `app/services/alerts.py`, `app/api/routes/alerts.py`, `alembic/versions/20270103_alerts.py`, `frontend/src/pages/AlertsPage.tsx` |
| FR11 | Surplus detection (preserving source safety stock) | **implemented** | `app/services/redistribution.py` (`get_surplus_candidates`, `calculate_stock_position`), `app/api/routes/redistributions.py` |
| FR12 | Shortage detection (projected quantities and timing) | **implemented** | `app/services/risk.py`, `app/services/redistribution.py` (`get_shortage_candidates`) |
| FR13 | Redistribution recommendation (feasible source-destination under constraints) | **implemented** | `app/services/redistribution.py` (`generate_recommendation`, `generate_donor_plan`), `app/services/geo.py` |
| FR14 | Recommendation workflow (approve/reject/review) | **implemented** | `app/services/redistribution.py` (`decide_recommendation`), `app/api/routes/redistributions.py`, `frontend/src/pages/RedistributionPage.tsx` |
| FR15 | Transfer tracking (approved -> in transit -> completed / cancelled) | **implemented** | `app/services/transfer.py`, `app/api/routes/transfers.py`, `frontend/src/pages/TransferTrackingPage.tsx` |
| FR16 | Dashboard and reporting (inventory, forecasts, risks, alerts, redistribution, performance) | **implemented** | `app/services/dashboard.py`, `app/services/analytics.py`, `app/services/ordering.py`, `frontend/src/pages/DashboardPage.tsx`, `DecisionAnalyticsPage.tsx`, `OrdersPage.tsx` |
| FR17 | Audit logging (significant user and system actions) | **implemented** | `app/services/audit.py`, `app/api/routes/audit.py`, `frontend/src/pages/AuditTrailPage.tsx` |

**Traceability tally:**
- Objectives (7): **5 implemented, 2 partial, 0 not implemented**
- Research Questions (6): **4 answered, 2 partly answered** (`RQ1`, `RQ5`)
- Functional Requirements (17): **14 implemented, 2 partial (`FR2`, `FR3`), 1 not implemented (`FR7`)**

---

## 4. Architecture & Pipeline Invariants

```text
Presentation Layer   React 19 + TypeScript + Vite + Tailwind + Recharts
                     (frontend/src/pages/, components/, api/client.ts)
        │  REST / JSON (Bearer JWT)
        ▼
Application Layer    FastAPI Routers (app/api/routes/*.py, 61 /api/v1 ops + /health)
                     Auth & RBAC (app/api/deps.py) + Officer Scoping (app/services/access.py)
        │
        ▼
Service / Domain     inventory.py · batches.py · consumption.py · ordering.py
& Predictive Layer   forecasting.py · refresh.py · risk.py · alerts.py
                     redistribution.py · geo.py · transfer.py · experiments.py
                     analytics.py · backtest.py · evaluation_report.py · audit.py
        │
        ▼
Data Layer           SQLAlchemy 2 ORM (app/models/core.py, 23 tables)
                     Alembic Migrations (15 revisions, head: 20270103_alerts)
                     PostgreSQL (primary / Docker Compose 127.0.0.1:15431)
                     SQLite in-memory (default pytest unit test runner)
```

### Non-Negotiable Architectural Invariants

1. **Single authoritative ledger:** `inventory_transactions` is the authoritative movement ledger; `inventory_balances` is a maintained current-state projection updated only inside service transactions (`app/services/inventory.py`, `app/services/transfer.py`).
2. **Derived consumption:** Historical demand is derived from `CONSUMPTION` ledger rows excluding references starting with `QA-` (case-insensitive) via `analysis_transaction_filter()` in `app/services/forecasting.py`.
3. **Separated pipeline stages:** `forecast -> risk projection -> alert -> redistribution recommendation -> human approval -> transfer`. Forecasts, risk assessments, scenarios, analytics, and backtests never mutate inventory.
4. **No autonomous transfers or orders:** Redistribution recommendations (`PENDING_REVIEW`) and purchase-order suggestions are advisory only and require human action.
5. **Deterministic feasible allocation (not optimization):** Single-donor and multi-donor redistribution engines use deterministic constraint rules, not mathematical/LP optimization solvers.
6. **Current algorithm version constants:**
   - Risk engine: `CALCULATION_VERSION = "1.3"` (`app/services/risk.py`)
   - Single-donor redistribution: `CALCULATION_VERSION = "redistribution-1.2"` (`app/services/redistribution.py`)
   - Multi-donor plan: `PLAN_CALCULATION_VERSION = "redistribution-1.3"` (`app/services/redistribution.py`)
   - Scenario engine: `VERSION = "scenario-1.3"` (`SUPPORTED_VERSIONS = {"scenario-1.1", "scenario-1.2", "scenario-1.3"}`, `app/services/experiments.py`)

---

## 5. Development History & Phase Summary

The approved proposal outlined an indicative 14-stage academic schedule. Actual repository history progressed through an initial consolidated foundation (`f15ac0a` through `0215b25`), followed by tracked feature/fix branches recorded in `docs/phases/`:

| Phase | Branch / Record | Key Change |
| --- | --- | --- |
| Foundation | `f15ac0a` – `0215b25` | FastAPI/PostgreSQL backend, Kenya KMHFR/KEML reference data, Phase 9 scenarios, scenario analytics, hardening, Consumption Log, System Settings |
| 00 | `phase-00-setup.md` | Phase workflow, CI (`.github/workflows/ci.yml`), `.gitignore` cleanup |
| 01 | `phase-01-over-transfer.md` | Open transfer/recommendation commitments deducted in redistribution; medicine row lock (`redistribution-1.1`) |
| 02 | `phase-02-donor-safety.md` | Redistribution uses lowest projected stock instead of horizon-end stock (`redistribution-1.2`, `scenario-1.1`) |
| 03 | `phase-03-forecast-freshness.md` | Reject stale stock records (`MAX_DATA_AGE_DAYS = 7`); end training at latest record or yesterday |
| 04 | `phase-04-forecast-age.md` | Reject forecasts older than `MAX_FORECAST_AGE_DAYS = 3` in risk and redistribution |
| 05 | `phase-05-inventory-form.md` | Required `transaction_date`, decimal quantities, inline dialog errors on Inventory form |
| 06 | `phase-06-transfer-expiry.md` | Remove recommendation-expiry block on dispatch; extend expiry 24h upon approval |
| 07 | `phase-07-dashboard-health.md` | Disjoint inventory health counts, `not_assessed_count`, dedicated in-transit transfer query |
| 08a–08c | `phase-08a/b/c-*.md` | Officer facility read scoping across inventory, forecasts, risk, recommendations, transfers, dashboard, audit, scenarios; donor redaction; frontend filtering |
| 09 | `phase-09-future-dates.md` | Reject `transaction_date > date.today()` with HTTP 422 |
| 10 | `phase-10-lead-time.md` | Snapshot `lead_time_days` on risk assessments; compute `order_by_date` & `order_too_late` (risk `1.1`) |
| 11 | `phase-11-stockout-demand.md` | Reconstruct end-of-day balance, censor stockout days, estimate demand via prior 28 uncensored days, forecast out-of-stock items |
| 12 | `phase-12-open-transfers.md` | Count `APPROVED`/`IN_TRANSIT` transfers in risk, scenarios, and analytics (`TRANSFER_TRANSIT_DAYS = 2`, risk `1.2`, `scenario-1.2`) |
| 13 | `phase-13-baseline-backtest.md` | Read-only historical backtest comparing `ROP`, `MA7`, and `RANDOM_FOREST` |
| 14 | `phase-14-evaluation.md` | Evaluation metrics, 95% series-bootstrap CIs, warning-day fix, clean DB rebuild (`docs/evaluation/results.md` + 4 PNG charts) |
| 15 | `phase-15-refresh-all.md` | Background `refresh_jobs` bulk refresh with stale recovery on `/latest`; RF operational default `n_jobs=1` (~2.95x faster) |
| 16 | `phase-16-ordering.md` | Purchase-order suggestions, creation, expected-date changes, idempotent receiving, cancel, close-short, supplier performance, Orders UI |
| 17 | `phase-17-batches.md` | `batch_movements`, FEFO consumption, batch-aware receiving/transfers, usable stock in planning (risk `1.3`, `scenario-1.3`), Batches UI |
| 18 | `phase-18-alerts.md` | Persisted `alerts` table, partial unique unresolved index, risk/expiry/overdue sync, acknowledgement, open-only count, Alerts UI & sidebar badge |
| 20 | `phase-20-donor-choice.md` | Haversine distance (`geo.py`), multi-donor plans (`redistribution-1.3`, max 3 donors, expiry-first, 3-day margin), `docs/evaluation/donor-choice.md` |

*(There is no Phase 19 in Git history or `docs/phases/`.)*

---

## 6. Database Schema & Migrations

MedStock Insight uses PostgreSQL (Docker Compose binds `127.0.0.1:15431`) with SQLAlchemy 2 ORM (`app/models/core.py`) and **23 tables**. Timestamps are stored in UTC (`UTCDateTime` ensures timezone-aware round-tripping on SQLite tests as well as PostgreSQL) and presented in `Africa/Nairobi` (`TIMEZONE = "Africa/Nairobi"`).

### 6.1 Tables by Domain (23 Tables)

| Domain | Table | Cols | Role & Key Constraints |
| --- | --- | ---: | --- |
| Identity & Governance | `roles` | 4 | Role catalog (`ADMINISTRATOR`, `SUPPLY_CHAIN_MANAGER`, `INVENTORY_OFFICER`) |
| | `users` | 12 | Authenticated users, Argon2 `password_hash`, `role_id`, optional `facility_id`, `title`, `is_active`, `is_demo_user`, `last_login_at` |
| | `system_settings` | 5 | Fixed-ID singleton (`8a767f26-9c2f-4f56-9c43-1a2d4b8d9e10`): `forecast_default_horizon_days` (`IN (7, 14, 30)`), `reporting_default_days` (`IN (7, 30, 90)`), `updated_by`, `updated_at` |
| | `audit_logs` | 9 | Append-oriented audit log (`user_id`, `action`, `entity_type`, `entity_id`, `previous_state`, `new_state`, `details`, `timestamp`) |
| Reference Catalog | `facilities` | 35 | KMHFR reference metadata, `latitude`/`longitude` (for haversine distance), `transfer_eligible`, `is_active`, provenance fields |
| | `medicines` | 21 | KEML 2023 formulation/strength, `category`, `level_of_use`, `aware_classification` (where verified), `is_active`, provenance fields |
| | `facility_medicine_policies` | 8 | Per facility-medicine `safety_stock`, `reorder_point`, `lead_time_days` |
| Inventory & Batches | `inventory_balances` | 5 | Maintained current-state stock (`quantity_on_hand`) per unique `(facility_id, medicine_id)` |
| | `inventory_transactions` | 10 | **Authoritative immutable movement ledger** (`RECEIPT`, `CONSUMPTION`, `ADJUSTMENT_IN`, `ADJUSTMENT_OUT`, `TRANSFER_IN`, `TRANSFER_OUT`), `reference_number`, `transaction_date` |
| | `batches` | 8 | Facility-medicine batch records with `batch_number`, `expiry_date`, `quantity` |
| | `batch_movements` | 5 | Signed batch-quantity delta (`quantity <> 0` check) linked to `transaction_id` (`inventory_transactions`) and `batch_id` (`batches`) |
| Ordering | `purchase_orders` | 13 | Orders (`DRAFT`, `CONFIRMED`, `PARTIALLY_RECEIVED`, `RECEIVED`, `CANCELLED`), `supplier_name`, `order_date`, `expected_delivery_date`, `closed_at`, supplier provenance fields |
| | `purchase_order_items` | 5 | Ordered medicine items with `quantity_ordered`, `quantity_received` |
| | `purchase_order_receipts` | 9 | Individual delivery receipts with `quantity > 0` check, `received_date`, `received_by`, `inventory_transaction_id`, unique `client_request_key` for idempotency |
| Forecasting | `ml_model_versions` | 9 | Registered models (`MOVING_AVERAGE_7D`, `RANDOM_FOREST`), `hyperparameters`, `evaluation_metrics`, `is_active` |
| | `forecast_runs` | 14 | Per-run metadata: `model_version_id`, `forecast_start_date`, `horizon_days`, `training_start_date`, `training_end_date`, `data_points_used`, `mae`, `stockout_days_corrected`, `status` |
| | `forecast_points` | 6 | Daily predictions (`target_date`, `predicted_demand`, `lower_bound`, `upper_bound`) |
| | `refresh_jobs` | 12 | Bulk refresh tracking (`running`, `completed`, `failed`, non-native enum `refresh_job_status`), `model`, `horizon`, `total`, `succeeded`, `failed`, `failure_reasons`, partial unique index `uq_refresh_jobs_running` (`WHERE status = 'running'`) |
| Risk & Alerts | `risk_assessments` | 21 | Snapshot of `inventory_on_hand`, `expired_quantity`, `safety_stock`, `reorder_point`, `incoming_stock_quantity`, `transfer_in_quantity`, `transfer_out_quantity`, `lead_time_days`, `days_to_breach`, `projected_breach_date`, `projected_stockout_date`, `projected_shortage_units`, `risk_level`, `calculation_version` |
| | `alerts` | 15 | Unified alerts (`STOCKOUT_RISK`, `EXPIRY`, `ORDER_OVERDUE`), `severity`, `status`, JSON `reasons`, `subject_key`, partial unique index `uq_alerts_unresolved_subject` on `(alert_type, subject_key) WHERE status <> 'RESOLVED'` |
| Redistribution & Transfers | `redistribution_recommendations` | 24 | Human-reviewed proposed transfers (`PENDING_REVIEW`, `APPROVED`, `REJECTED`, `EXPIRED`, `CANCELLED`), `source`/`destination` snapshots, `constraint_results`, `expires_at` |
| | `redistribution_transfers` | 19 | Execution state (`APPROVED`, `IN_TRANSIT`, `COMPLETED`, `CANCELLED`), optional `batch_id`, `approved_at`, `dispatched_at`, `received_at`, `cancelled_at` (linked to `inventory_transactions` via `reference_number`: `TRANSFER-OUT-{id}` / `TRANSFER-IN-{id}`) |
| Analytics | `analytical_experiments` | 8 | Saved `SCENARIO` and network forecast-evaluation snapshots (`id`, `kind`, `created_at`, `created_by`, `parameters`, `context`, `result`, `fingerprint`) |

*Note:* The `data_import_jobs` and `data_import_errors` tables listed as optional in early design notes are **not** present in the schema.

### 6.2 Alembic Migration Lineage (15 Revisions)

All applied historical migrations are immutable. `alembic/env.py` reads `app.core.config.get_settings()`, and `app/db/migrations.py` provides a PostgreSQL enum guard for historical migrations.

| # | File | Revision | Down Revision | Verified Changes (from migration source) |
| ---: | --- | --- | --- | --- |
| 1 | `20260922_initial_schema.py` | `initial_20260922` | `None` | Creates PostgreSQL enums `role_code` and `inventory_transaction_type`; creates `roles`, `facilities`, `medicines`, `users`, `facility_medicine_policies`, `inventory_balances`, and `inventory_transactions` with FKs, unique constraints, and indexes |
| 2 | `20260922_add_forecasting_tables.py` | `20260922_forecasting` | `initial_20260922` | Creates enums `forecast_model_code` and `forecast_run_status`; creates `ml_model_versions`, `forecast_runs`, and `forecast_points` (unique `(forecast_run_id, target_date)`) |
| 3 | `20260922_add_risk_engine.py` | `20260922_risk` | `20260922_forecasting` | Creates enums `purchase_order_status` (`DRAFT`, `CONFIRMED`, `PARTIALLY_RECEIVED`, `RECEIVED`, `CANCELLED`) and `risk_level`; creates `purchase_orders`, `purchase_order_items` (unique `(purchase_order_id, medicine_id)`), and `risk_assessments` |
| 4 | `20260922_add_redistribution.py` | `20260922_redistribution` | `20260922_risk` | Creates enum `redistribution_recommendation_status` (`PENDING_REVIEW`, `APPROVED`, `REJECTED`, `EXPIRED`, `CANCELLED`); adds unique constraint `uq_inventory_balance_facility_medicine` on `inventory_balances`; creates `redistribution_recommendations` |
| 5 | `20260923_add_transfers_and_audit.py` | `20260923_transfers_audit` | `20260922_redistribution` | Creates `batches` (unique `(facility_id, medicine_id, batch_number)`), enum `redistribution_transfer_status`, `redistribution_transfers`, and `audit_logs` |
| 6 | `20260930_kenya_reference.py` | `20260930_kenya_reference` | `20260923_transfers_audit` | Adds 27 nullable KMHFR/provenance columns + `transfer_eligible` (default `true`) + unique index `uq_facilities_kmhfr_code` on `facilities`; 12 nullable KEML/provenance columns on `medicines`; 3 nullable supplier provenance columns on `purchase_orders`; `title`, `facility_id` (FK to `facilities`), `last_login_at`, and `is_demo_user` (default `false`) on `users` |
| 7 | `20261002_analytical_experiments.py` | `20261002_analytics` | `20260930_kenya_reference` | On SQLite only, validates existing UUID columns are stored as text and converts them to `sa.Uuid()`; creates `analytical_experiments` and index `ix_analytical_experiments_kind` |
| 8 | `20261102_system_settings.py` | `20261102_settings` | `20261002_analytics` | Creates `system_settings` with check constraints `forecast_default_horizon_days IN (7, 14, 30)` and `reporting_default_days IN (7, 30, 90)`; inserts singleton row `8a767f26-9c2f-4f56-9c43-1a2d4b8d9e10` |
| 9 | `20261228_lead_time.py` | `20261228_lead_time` | `20261102_settings` | Adds nullable integer `risk_assessments.lead_time_days` |
| 10 | `20261228_stockout_demand.py` | `20261228_stockout_demand` | `20261228_lead_time` | Adds nullable integer `forecast_runs.stockout_days_corrected` |
| 11 | `20261228_open_transfers.py` | `20261228_open_transfers` | `20261228_stockout_demand` | Adds nullable numeric `risk_assessments.transfer_in_quantity` and `risk_assessments.transfer_out_quantity` |
| 12 | `20261231_refresh_jobs.py` | `20261231_refresh_jobs` | `20261228_open_transfers` | Creates `refresh_jobs` (non-native enum `refresh_job_status` with check constraint), `ix_refresh_jobs_started_by`, and partial unique index `uq_refresh_jobs_running` (`WHERE status = 'running'`) |
| 13 | `20270101_order_receiving.py` | `20270101_order_receiving` | `20261231_refresh_jobs` | Adds nullable `purchase_orders.order_date` and `purchase_orders.closed_at`; creates `purchase_order_receipts` (`quantity > 0` check, unique `client_request_key`, 3 indexes) |
| 14 | `20270102_batches.py` | `20270102_batches` | `20270101_order_receiving` | Creates `batch_movements` (`quantity <> 0` check, 2 indexes); adds `risk_assessments.expired_quantity` (default `0.00`); trims historical over-allocated `batches` earliest-expiry first |
| 15 | `20270103_alerts.py` | `20270103_alerts` | `20270102_batches` | Creates `alerts` (non-native enums `alert_type`, `alert_severity`, `alert_status`), 11 indexes, and partial unique index `uq_alerts_unresolved_subject` (`WHERE status <> 'RESOLVED'`); no backfill |

---

## 7. API Reference & RBAC Matrix

Live OpenAPI inspection (`app.main.app.openapi()`) reports **62 operations**: **61** under `/api/v1` across 20 route modules (`app/api/routes/*.py`) plus `GET /health`. Roles are `ADMIN` (`ADMINISTRATOR`), `SCM` (`SUPPLY_CHAIN_MANAGER`), and `OFF` (`INVENTORY_OFFICER`). `scoped` means Inventory Officers are restricted to their assigned facility (or own audit records) via `app/services/access.py` or `app/api/routes/audit.py`.

| Method | Path | Allowed Roles | Officer Scope | Module |
| --- | --- | --- | --- | --- |
| `GET` | `/health` | Public | — | `main.py` |
| `POST` | `/api/v1/auth/login` | Public | — | `auth.py` |
| `GET` | `/api/v1/auth/me` | All auth | Own profile | `auth.py` |
| `GET` | `/api/v1/users/demo` | `ADMIN` | 403 | `users.py` |
| `GET` | `/api/v1/facilities` | All auth | Directory (unfiltered by design) | `facilities.py` |
| `POST` | `/api/v1/facilities` | `ADMIN` | 403 | `facilities.py` |
| `GET` | `/api/v1/medicines` | All auth | Catalogue (unfiltered by design) | `medicines.py` |
| `POST` | `/api/v1/medicines` | `ADMIN` | 403 | `medicines.py` |
| `GET` | `/api/v1/models` | All auth | Registry (read-only) | `models.py` |
| `GET` | `/api/v1/settings` | All auth | Read-only | `system_settings.py` |
| `POST` | `/api/v1/settings` | `ADMIN` | 403 | `system_settings.py` |
| `GET` | `/api/v1/inventory` | All auth | `scoped` (403 on other facility) | `inventory.py` |
| `GET` | `/api/v1/inventory/transactions` | All auth | `scoped` | `inventory.py` |
| `POST` | `/api/v1/inventory/transactions` | `ADMIN`, `OFF` | Own facility only; rejects `TRANSFER_IN`/`TRANSFER_OUT` | `inventory.py` |
| `GET` | `/api/v1/batches` | All auth | `scoped` (`quantity > 0` only) | `batches.py` |
| `GET` | `/api/v1/consumption` | All auth | `scoped` | `consumption.py` |
| `GET` | `/api/v1/dashboard` | All auth | `scoped` | `dashboard.py` |
| `POST` | `/api/v1/forecasts/generate` | `ADMIN`, `SCM` | 403 | `forecasts.py` |
| `GET` | `/api/v1/forecasts` | All auth | `scoped` | `forecasts.py` |
| `GET` | `/api/v1/forecasts/{run_id}` | All auth | `scoped` (404 if other facility) | `forecasts.py` |
| `GET` | `/api/v1/forecasts/{run_id}/explanation` | All auth | `scoped` (404 if other facility) | `decision_support.py` |
| `POST` | `/api/v1/risk-assessments/generate` | `ADMIN`, `SCM` | 403 | `risk.py` |
| `GET` | `/api/v1/risk-assessments` | All auth | `scoped` | `risk.py` |
| `GET` | `/api/v1/risk-assessments/{assessment_id}` | All auth | `scoped` (404 if other facility) | `risk.py` |
| `GET` | `/api/v1/risk-assessments/{assessment_id}/explanation` | All auth | `scoped`; donor fields nulled | `decision_support.py` |
| `POST` | `/api/v1/refresh-jobs` | `ADMIN`, `SCM` | 403 (returns 202 or 409) | `refresh_jobs.py` |
| `GET` | `/api/v1/refresh-jobs/latest` | `ADMIN`, `SCM` | 403 (runs stale recovery) | `refresh_jobs.py` |
| `GET` | `/api/v1/alerts` | All auth | `scoped` | `alerts.py` |
| `GET` | `/api/v1/alerts/open-count` | All auth | `scoped` (`OPEN` only) | `alerts.py` |
| `POST` | `/api/v1/alerts/{alert_id}/acknowledge` | All auth | `scoped` (403 on other facility) | `alerts.py` |
| `POST` | `/api/v1/alerts/acknowledge-all` | All auth | `scoped` | `alerts.py` |
| `GET` | `/api/v1/purchase-orders/suggestion` | All auth | `scoped` | `purchase_orders.py` |
| `GET` | `/api/v1/purchase-orders/supplier-performance` | All auth | `scoped` | `purchase_orders.py` |
| `POST` | `/api/v1/purchase-orders` | `ADMIN`, `SCM` | 403 | `purchase_orders.py` |
| `GET` | `/api/v1/purchase-orders` | All auth | `scoped` | `purchase_orders.py` |
| `GET` | `/api/v1/purchase-orders/{purchase_order_id}` | All auth | `scoped` (404 if other facility) | `purchase_orders.py` |
| `POST` | `/api/v1/purchase-orders/{purchase_order_id}/expected-date` | `ADMIN`, `SCM` | 403 | `purchase_orders.py` |
| `POST` | `/api/v1/purchase-orders/{purchase_order_id}/receive` | `ADMIN`, `SCM`, `OFF` | Assigned order facility only | `purchase_orders.py` |
| `POST` | `/api/v1/purchase-orders/{purchase_order_id}/cancel` | `ADMIN`, `SCM` | 403 | `purchase_orders.py` |
| `POST` | `/api/v1/purchase-orders/{purchase_order_id}/close-short` | `ADMIN`, `SCM` | 403 | `purchase_orders.py` |
| `POST` | `/api/v1/redistributions/recommendations/generate` | `ADMIN`, `SCM` | 403 | `redistributions.py` |
| `POST` | `/api/v1/redistributions/recommendations/generate-plan` | `ADMIN`, `SCM` | 403 | `redistributions.py` |
| `GET` | `/api/v1/redistributions/recommendations` | All auth | Source or destination only | `redistributions.py` |
| `GET` | `/api/v1/redistributions/recommendations/{recommendation_id}` | All auth | Source or destination (404 otherwise) | `redistributions.py` |
| `GET` | `/api/v1/redistributions/recommendations/{recommendation_id}/explanation` | All auth | Source or destination (404 otherwise) | `decision_support.py` |
| `POST` | `/api/v1/redistributions/recommendations/{recommendation_id}/approve` | `ADMIN`, `SCM` | 403 | `redistributions.py` |
| `POST` | `/api/v1/redistributions/recommendations/{recommendation_id}/reject` | `ADMIN`, `SCM` | 403 | `redistributions.py` |
| `GET` | `/api/v1/redistributions/inventory/surplus` | `ADMIN`, `SCM` | 403 | `redistributions.py` |
| `GET` | `/api/v1/redistributions/inventory/shortages` | `ADMIN`, `SCM` | 403 | `redistributions.py` |
| `POST` | `/api/v1/transfers` | `ADMIN`, `SCM` | 403 | `transfers.py` |
| `GET` | `/api/v1/transfers` | All auth | Source or destination only | `transfers.py` |
| `GET` | `/api/v1/transfers/{transfer_id}` | All auth | Source or destination (404 otherwise) | `transfers.py` |
| `POST` | `/api/v1/transfers/{transfer_id}/dispatch` | `ADMIN`, `SCM` | 403 | `transfers.py` |
| `POST` | `/api/v1/transfers/{transfer_id}/complete` | `ADMIN`, `SCM`, `OFF` | Assigned destination only | `transfers.py` |
| `POST` | `/api/v1/transfers/{transfer_id}/cancel` | `ADMIN`, `SCM` | 403 | `transfers.py` |
| `GET` | `/api/v1/audit` | All auth | Own `user_id` only (403 on other) | `audit.py` |
| `POST` | `/api/v1/scenarios` | All auth | `scoped`; donor fields redacted | `experiments.py` |
| `GET` | `/api/v1/scenarios/{scenario_id}` | All auth | `scoped` (404); donor fields redacted | `experiments.py` |
| `GET` | `/api/v1/forecast-evaluation` | `ADMIN`, `SCM` | 403 | `decision_support.py` |
| `POST` | `/api/v1/forecast-evaluation/experiments` | `ADMIN`, `SCM` | 403 | `experiments.py` |
| `GET` | `/api/v1/forecast-evaluation/aggregate` | `ADMIN`, `SCM` | 403 | `experiments.py` |
| `GET` | `/api/v1/decision-analytics` | `ADMIN`, `SCM` | 403 | `experiments.py` |

*Note:* The OpenAPI contract is enforced by `tests/test_hardening.py::test_frontend_path_literals_match_openapi_contract` (every path literal in `frontend/src/api/client.ts` must match a registered FastAPI route and `operationId`s must be unique).

---

## 8. Demand Forecasting & Stockout-Day Correction

Implemented in `app/services/forecasting.py`, `app/services/refresh.py`, and `app/services/analytics.py`.

### 8.1 Source Series & Stockout-Day Correction (Phase 11)

- `build_daily_consumption()` aggregates `CONSUMPTION` ledger rows excluding `QA-`-prefixed reference numbers (`ANALYTICS_EXCLUDED_REFERENCE_PREFIX = "QA-"`).
- `build_demand_series()` reconstructs end-of-day stock for every historical date by taking the current `InventoryBalance` and subtracting the signed sum of all later ledger transactions (including `QA-` movements).
- A day is flagged **censored** when its reconstructed end-of-day balance is `<= 0`. If no `InventoryBalance` row exists, no day is censored.
- Censored day demand is estimated without future leakage as:
  `max(observed, mean(last 28 uncensored days before that day))`
  (retaining `observed` if no earlier uncensored day exists).
- `generate_forecast()` trains on corrected values, keeps the raw "7 non-zero days" check, and persists `stockout_days_corrected` on `forecast_runs`.

### 8.2 Data Freshness & Training Window (Phases 03 & 11)

- `MAX_DATA_AGE_DAYS = 7`: rejects forecasting with HTTP 422 if the latest transaction on or before today (across all types, excluding `QA-`) is older than 7 days, **except** when an `InventoryBalance` row exists with `quantity_on_hand <= 0` (so out-of-stock items can still be forecasted with censored empty days included through yesterday).
- Training ends at the latest record or yesterday (never today's partial day). Forecast dates always cover `today + 1` through `today + horizon_days` (1–90 days; default comes from `system_settings.forecast_default_horizon_days`, initially `30`).
- Lookback defaults to 90 days (allowed 14–730).

### 8.3 Models, Features, Bounds & Holdout Evaluation

| Model Code | Algorithm & Parameters | Features / Logic | Operational Bounds |
| --- | --- | --- | --- |
| `MOVING_AVERAGE_7D` | Recursive 7-day rolling mean (`window=7`, min 7 observations) | Averages preceding 7 observations (appending predictions recursively) | `±1.96 × pstdev(residuals)` from internal short holdout (`min(7, max(1, n // 5))`), lower clipped at 0 |
| `RANDOM_FOREST` | `RandomForestRegressor(n_estimators=200, max_depth=12, min_samples_leaf=2, random_state=42, n_jobs=1)` (min 28 observations; `split > 28`) | `lag_1`, `lag_7`, rolling mean 7, rolling mean 28, weekday (`0–6`) | `±1.96 × pstdev(residuals)` from internal holdout (`min(7, max(3, n // 8))`), lower clipped at 0 |

- Operational `n_jobs` defaults to `1` (Phase 15 follow-up fix), which produced identical forecast values/bounds while cutting a 248-pair seeded RF refresh from `1541.200 s` (~25.7 min) to `521.694 s` (~8.7 min) — **2.95× faster**.
- `ForecastRun.mae` is populated from the separate fixed final 14-day walk-forward holdout (`evaluate_series()`) when eligible; censored holdout days supply lag history but are excluded from MAE/RMSE/WAPE. Note: prediction intervals are heuristic symmetric residual bands, **not** calibrated statistical prediction intervals. MAPE is **not** implemented in comparative evaluation; `MAE`, `RMSE`, and `WAPE` are used.

### 8.4 Bulk Refresh Jobs (Phase 15)

- `POST /api/v1/refresh-jobs` (`ADMIN`/`SCM`) queues a daemon background thread (`app/services/refresh.py`) for all distinct active facility-medicine pairs with a policy, using a fixed 90-day lookback and selectable model (`MOVING_AVERAGE_7D` default or `RANDOM_FOREST`) and horizon (system default).
- Partial unique index `uq_refresh_jobs_running` allows only one `running` job at a time (concurrent start returns HTTP `409`).
- Each pair commits forecast + risk + progress atomically (`commit=False`); individual pair failures roll back only that pair, record the reason, and allow the job to continue.
- Jobs with no `updated_at` heartbeat for 10+ minutes (`STALE_AFTER`) are automatically marked `failed` with a `REFRESH_JOB_FINISHED` audit event on both `POST /refresh-jobs` and `GET /refresh-jobs/latest`.
- Recorded single-process seeded timings (248 pairs, 30-day horizon, 90-day lookback, `docs/phases/phase-15-refresh-all.md`): `MOVING_AVERAGE_7D` = **33.724 s**; `RANDOM_FOREST` (`n_jobs=1`) = **521.694 s**.

---

## 9. Stockout Risk Assessment & Alerts Engine

### 9.1 Risk Engine (`app/services/risk.py`, `CALCULATION_VERSION = "1.3"`)

- **Forecast freshness (Phase 04):** `usable_forecast_points()` rejects forecasts generated more than `MAX_FORECAST_AGE_DAYS = 3` days ago and returns only daily points dated `>= today`.
- **Usable stock (Phase 17):** Starting balance is `max(inventory_on_hand - expired_batch_quantity, 0)`. Total `inventory_on_hand` and `expired_quantity` are both persisted on `risk_assessments`.
- **Incoming & outgoing schedules (Phases 12 & 16):**
  - Confirmed POs (`CONFIRMED` / `PARTIALLY_RECEIVED`): remaining ordered minus received quantity added on `expected_delivery_date`.
  - Incoming open transfers (`APPROVED` arrives `today + TRANSFER_TRANSIT_DAYS`; `IN_TRANSIT` arrives `max(dispatched_at + 2, today + 1)`), with `TRANSFER_TRANSIT_DAYS = 2`. Arrivals before the first forecast point clamp to that point; arrivals after the horizon are ignored.
  - Reserved outgoing transfers (`APPROVED` at source) are deducted at the first forecast point; `IN_TRANSIT` outgoing stock has already left physical stock and is not subtracted again.
- **Trajectory & classification:**
  - `projected(t) = projected(t-1) + po_in(t) + transfer_in(t) - transfer_out(t) - demand(t)`
  - `currently_out_of_stock = usable_stock <= 0`
  - Breach occurs when `projected <= safety_stock` (including day 0 if already at/below safety stock).
  - `projected_shortage_units = max(0, safety_stock - minimum_projected_stock)` (deficit below **safety stock**, not below zero).
  - **Project-defined thresholds (not clinical standards):** `CRITICAL` (out of stock or breach ≤ `5` days), `HIGH` (breach `6–10` days), `MEDIUM` (breach `11–15` days), `LOW` (no breach within horizon).
- **Lead-time order timing (Phase 10):**
  - `policy.lead_time_days` is snapshotted onto `risk_assessments.lead_time_days`.
  - `order_by_date = projected_breach_date - lead_time_days` (null if no breach or null lead time).
  - `order_too_late = order_by_date < date.today()` (`order_by_date == today` is **not** too late).

### 9.2 Alerts Engine (`app/services/alerts.py`, Phase 18)

A partial unique index `uq_alerts_unresolved_subject` enforces at most one unresolved (`status <> 'RESOLVED'`) alert per `(alert_type, subject_key)`.

| Alert Type | Trigger Condition | Severity | Reason Code(s) |
| --- | --- | --- | --- |
| `STOCKOUT_RISK` | Latest risk assessment `CRITICAL` | `CRITICAL` | `RISK_LEVEL_CRITICAL` (+ order-by reason if applicable) |
| `STOCKOUT_RISK` | Latest risk assessment `HIGH` | `HIGH` | `RISK_LEVEL_HIGH` (+ order-by reason if applicable) |
| `STOCKOUT_RISK` | `MEDIUM`/`LOW` and `order_by_date < today` | `MEDIUM` | `ORDER_TOO_LATE` |
| `STOCKOUT_RISK` | `MEDIUM`/`LOW` and order-by date today through +3 days | `MEDIUM` | `ORDER_BY_WITHIN_3_DAYS` |
| `EXPIRY` | Batch `quantity > 0` and `expiry_date < today` | `HIGH` | `BATCH_EXPIRED` |
| `EXPIRY` | Batch `quantity > 0` and expiry today through +30 days | `MEDIUM` | `BATCH_EXPIRING_SOON` |
| `ORDER_OVERDUE` | `CONFIRMED`/`PARTIALLY_RECEIVED` PO with `expected_delivery_date < today` | `HIGH` | `ORDER_PAST_EXPECTED_DATE` |

- `sync_risk_alert()` runs inside a savepoint during `generate_risk_assessment()` so alert errors never abort risk persistence.
- `sync_date_alerts()` runs on alerts list, open-count, acknowledge-all, and dashboard requests (no background scheduler). It auto-resolves cleared `EXPIRY` and `ORDER_OVERDUE` alerts only.
- A severity increase reopens an `ACKNOWLEDGED` alert to `OPEN` and clears acknowledgement metadata.
- Open counts (`/api/v1/alerts/open-count`, dashboard `open_alerts_count`, and sidebar badge) count **`OPEN` alerts only**.
- Single and bulk acknowledgements record `ALERT_ACKNOWLEDGED` audit events and are idempotent; acknowledging a `RESOLVED` alert returns HTTP `409`.

---

## 10. Ordering, Receiving, Batches & Expiry

### 10.1 Purchase Orders & Receiving (`app/services/ordering.py`, Phase 16)

- **Suggested order quantity:** Uses `REVIEW_PERIOD_DAYS = 14`, so `planning_horizon = lead_time_days + 14`. Uses `usable_forecast_points` (extending short forecasts by `avg_daily_demand × P`), `usable_stock` as on-hand, open PO remaining quantities, incoming open transfers, and reserved outgoing transfers. Rounds **up** (`ROUND_CEILING`) to whole units, floored at `0`. Missing/stale forecasts return HTTP `422` (the UI still allows manual entry).
- **Order lifecycle:**
  - `POST /api/v1/purchase-orders` (`ADMIN`/`SCM`) creates a single-medicine `CONFIRMED` order (`order_date = today`, expected date defaults to `today + lead_time_days`).
  - `POST /api/v1/purchase-orders/{purchase_order_id}/expected-date` updates expected delivery date on open (`CONFIRMED`/`PARTIALLY_RECEIVED`) orders.
  - `POST /api/v1/purchase-orders/{purchase_order_id}/receive` (`ADMIN`/`SCM` or assigned facility `OFF`) locks the PO row, checks unique `client_request_key` for idempotency, validates quantity `<= remaining` and date within `[order_date, today]`, optionally validates/merges batch number & expiry date, and atomically writes `RECEIPT` ledger tx, balance, batch, batch movement, `purchase_order_receipts` row, `quantity_received`, status (`PARTIALLY_RECEIVED`/`RECEIVED`), and audit event.
  - `POST /api/v1/purchase-orders/{purchase_order_id}/cancel` allowed only when nothing has been received.
  - `POST /api/v1/purchase-orders/{purchase_order_id}/close-short` transitions `PARTIALLY_RECEIVED` -> `RECEIVED` setting `closed_at` while preserving ordered and received quantities.
- **Supplier performance:** Aggregates `RECEIVED` orders per supplier (fill rate `received / ordered`, mean days from order date to final receipt, on-time share); reports `"n/a"` when data is absent. Display-only — does not feed back into risk or forecasting.

### 10.2 Batches, FEFO & Expiry (`app/services/batches.py`, `app/services/inventory.py`, Phase 17)

- A batch is expired when `expiry_date < today`. Unbatched stock (`balance - sum(batches)`) is valid.
- **Usable stock** = `max(balance - expired_batch_quantity, 0)`. Risk, redistribution, order suggestions, and scenarios all use usable stock.
- **Receipts (manual & PO):** `batch_number` and `expiry_date` must be provided together (backend accepts both-or-neither; UI requires both), past expiry dates are rejected, same number + same expiry merges quantities, and same number + different expiry returns HTTP `409`.
- **FEFO consumption & unbatched remainder:** `CONSUMPTION`, `ADJUSTMENT_OUT` without `batch_id`, and transfers without `batch_id` consume unexpired batches **earliest-expiry first** (`split_fefo`), then unbatched stock. Expired stock is never consumed; exceeding usable stock returns HTTP `409`.
- **Write-off:** `ADJUSTMENT_OUT` with `batch_id` reduces that specific batch (expired or valid) and writes a negative `batch_movements` record linked to `inventory_transactions`.
- **Multi-batch transfers:** Dispatch writes negative `batch_movements` on `TRANSFER_OUT`; completion carries batch numbers and expiry dates to the destination on `TRANSFER_IN` (rolling back cleanly on destination expiry conflict).
- `GET /api/v1/batches` returns positive-quantity batches only, with `expired` flag and expiring window filter (`expiring_within_days`, default `90`).

---

## 11. Redistribution, Donor Plans & Transfer Tracking

### 11.1 Stock Position & Commitment Accounting (`app/services/redistribution.py`)

Both single-donor (`redistribution-1.2`) and multi-donor plan (`redistribution-1.3`) engines share the same eligibility and position rules:
- Active, `transfer_eligible=true` facilities only.
- Current inventory is **usable stock** (`usable_stock()`, excluding expired batches).
- Forecast points must pass `usable_forecast_points()` (`<= 3` days old).
- Open commitments are deducted: unexpired `PENDING_REVIEW`/`APPROVED` recommendations without active/completed transfers, `APPROVED` outgoing/incoming transfers, and `IN_TRANSIT` incoming transfers (outgoing `IN_TRANSIT` stock has already left physical stock).
- Positions use **lowest projected stock** across the planning horizon (Phase 02), preventing late deliveries from masking earlier shortages or making a donor appear surplus-rich prematurely.

### 11.2 Single-Donor vs. Multi-Donor Plan (Phase 20)

| Aspect | Single-Donor (`generate_recommendation`) | Multi-Donor Plan (`generate_donor_plan`) |
| --- | --- | --- |
| Endpoint | `POST /api/v1/redistributions/recommendations/generate` | `POST /api/v1/redistributions/recommendations/generate-plan` |
| Version | `redistribution-1.2` | `redistribution-1.3` |
| Max donors | 1 | `PLAN_MAX_DONORS = 3` |
| Donor margin | None (uses full available surplus) | `PLAN_DONOR_MARGIN_DAYS = 3` (`3 × avg daily forecast demand` reserved; clamped at 0) |
| Donor ordering | Largest available surplus, tie-break `str(facility_id)` | 1. Unexpired positive batch expiring within `90` days (earliest expiry first); 2. Straight-line haversine distance (`app/services/geo.py`, `EARTH_RADIUS_KM = 6371.0088`, missing coords last); 3. Larger post-margin plan surplus; 4. `str(facility_id)` |
| Minimum qty | Floor to 2 decimals | Skip quantities `< 1` unit |
| Output | 1 `PENDING_REVIEW` recommendation | Up to 3 `PENDING_REVIEW` recommendations committed atomically (medicine row locked with `SELECT ... FOR UPDATE`), plus covered/uncovered summary & `constraint_results` |

### 11.3 Human Review & Recommendation Expiry

- `POST /api/v1/redistributions/recommendations/{recommendation_id}/approve` (`ADMIN`/`SCM`) revalidates pending status, expiry (`DEFAULT_EXPIRY_HOURS = 24`), policy, and donor usable stock against safety stock, and extends `expires_at` by 24 hours on approval (Phase 06).
- `POST /api/v1/redistributions/recommendations/{recommendation_id}/reject` records human rejection with audit trail.
- Note: approval rechecks **donor** current usable stock against safety stock, not recipient shortage with a fresh forecast.

### 11.4 Transfer Execution & Concurrency (`app/services/transfer.py`)

State machine: **`APPROVED -> IN_TRANSIT -> COMPLETED`**, or **`APPROVED -> CANCELLED`** (cancellation rejected once `IN_TRANSIT`).

- **Create (`ADMIN`/`SCM`):** requires `APPROVED`, unexpired recommendation with no existing active/completed transfer; checks usable source stock; does **not** mutate inventory.
- **Dispatch (`ADMIN`/`SCM`):** locks transfer and source balance (`with_for_update()`), validates state, usable stock, source safety stock, and batch expiry (does **not** block on recommendation expiry after approval — Phase 06); writes source `TRANSFER_OUT` ledger tx, negative `batch_movements`, reduces balance, sets `IN_TRANSIT` & `dispatched_at`, writes audit. Idempotent if already `IN_TRANSIT`.
- **Complete (`ADMIN`/`SCM`, or `OFF` assigned to destination):** checks destination scope, preserves/merges batch numbers & expiry dates from dispatch movements (409 rollback on destination expiry conflict), writes destination `TRANSFER_IN` ledger tx (`reference_number = "TRANSFER-IN-{transfer.id}"`), positive `batch_movements`, increases balance, sets `COMPLETED` & `received_at`, writes audit. Idempotent if already `COMPLETED`.
- **Cancel (`ADMIN`/`SCM`):** allowed only while `APPROVED`; sets `CANCELLED` & `cancelled_at`.

---

## 12. Scenarios, Decision Analytics & Security Architecture

### 12.1 Scenario Analysis & Decision Analytics (`app/services/experiments.py`, `app/services/analytics.py`)

- **What-if Scenarios (`POST /api/v1/scenarios`, `GET /api/v1/scenarios/{scenario_id}`):** read-only snapshots stored in `analytical_experiments`. Version is `scenario-1.3` (`SUPPORTED_VERSIONS = {"scenario-1.1", "scenario-1.2", "scenario-1.3"}`). Captures usable stock (Phase 17), purchase orders, and open transfers (Phase 12). Purchase-order delay simulations shift PO arrival dates only, leaving transfer schedules intact. Historical `scenario-1.1` and `scenario-1.2` snapshots replay unchanged from stored context.
- **Network Forecast Evaluation (`POST /forecast-evaluation/experiments`, `GET /forecast-evaluation/aggregate`):** `ADMIN`/`SCM` only. Evaluates `MOVING_AVERAGE_7D` vs `RANDOM_FOREST` across eligible series on the fixed final 14-day holdout using stockout-corrected demand (`evaluation-1.1` context with censored flags).
- **Decision Analytics (`GET /decision-analytics`):** `ADMIN`/`SCM` only. Summarizes operational risk, recommendations, transfers, and experiment history.

### 12.2 Security Architecture (`app/core/config.py`, `app/core/security.py`, `app/api/deps.py`, `app/services/access.py`)

| Control | Implementation | Details |
| --- | --- | --- |
| Password Hashing | `pwdlib` with Argon2 (`PasswordHash.recommended()`) | Salted memory-hard hashes; demo password required via `MEDSTOCK_DEMO_PASSWORD` (>= 12 chars) during seeding |
| Authentication | JWT Bearer (`HS256`, `pyjwt`) | Default expiry `60` minutes; `sub` and `exp` required on decode; inactive/missing users rejected with 401 |
| Secret & Config Validation | Pydantic `Settings.validate_security()` | Enforces `HS256` only, positive token lifetime, `>= 32`-char secret, rejects `replace-`/`dev-only-` placeholders, rejects wildcard CORS, forbids `DEBUG=true` and requires persistent `JWT_SECRET_KEY` outside `development`/`test`/`demonstration` |
| Role-Based Access Control | `require_roles(*roles)` (`app/api/deps.py`) | Authoritative database role check on every protected mutation and manager/admin read |
| Facility Isolation (Officers) | `app/services/access.py` | Enforced across inventory, transactions, batches, consumption, dashboard, forecasts, risk, alerts, purchase orders, explanations, scenarios, recommendations (source/destination), transfers (source/destination), and audit (own `user_id` only). Donor fields in risk explanations and scenarios are redacted for officers. |
| Frontend Auth Handling | `frontend/src/api/client.ts` | Stores JWT in `localStorage`; clears token/user and dispatches `auth-expired` on HTTP 401 |
| CORS | `app/main.py` | Explicit origins from `CORS_ORIGINS`; methods restricted to `GET`, `POST`; headers restricted to `Authorization`, `Content-Type` |
| Audit Trail | `app/services/audit.py` | Records actor, action, entity type/ID, previous/new state JSON, UTC timestamp. Read-only in UI/API (not cryptographically tamper-proof against DBAs). |
| Data Minimization | Schema design | No patient names, national IDs, diagnoses, or individual prescriptions are stored |

---

## 13. Testing Strategy & Live Verification Results

### 13.1 Test Architecture & CI

- **Backend unit/integration tests:** `pytest` with `tests/conftest.py` forcing isolated SQLite in-memory (`DATABASE_URL=sqlite:///:memory:`), `ENVIRONMENT=test`, `DEBUG=false`, and an ephemeral JWT secret key. Covers auth, RBAC, officer facility scoping, ledger integrity, FEFO batches, stockout demand reconstruction, lead-time timing, open transfers, bulk refresh jobs, ordering/receiving, alerts, donor plans, OpenAPI contract consistency (`tests/test_hardening.py`), backtesting, and evaluation metrics.
- **PostgreSQL-only concurrency tests:** Guarded by `MEDSTOCK_POSTGRES_TEST_URL` pointing to a disposable localhost database whose name begins with `phase11_`. Tests real `SELECT ... FOR UPDATE` row-lock serialization and partial-unique-index races (skipped automatically when no disposable PostgreSQL URL is provided).
- **Frontend tests:** Vitest + Testing Library + jsdom (`frontend/src/test/`, 18 test files), mocking `localStorage` in `src/test/setup.ts`.
- **CI (`.github/workflows/ci.yml`):** Runs backend checks (with PostgreSQL 17) and frontend lint/test/build on pushes to `main` and `phase/**`, and on pull requests.

### 13.2 Executed Verification Run (2027-01-02)

Executed once on branch `docs/final-update` (commit baseline `d47d107`) using the isolated in-memory SQLite test database (the developer's main database was **not** accessed):

| Suite | Command | Date / Time | Result | Notes |
| --- | --- | --- | --- | --- |
| Backend tests (SQLite) | `.venv/bin/pytest -q` | `2027-01-02T18:33:47+03:00` | **289 passed, 10 skipped, 1 warning** (`116.54s`) | 10 skipped tests require disposable `MEDSTOCK_POSTGRES_TEST_URL`; 1 warning is `StarletteDeprecationWarning` (`httpx` vs `httpx2`) |
| Backend tests (with PostgreSQL) | Run separately during review (`MEDSTOCK_POSTGRES_TEST_URL`) | `2027-01-02` | **299 passed** (all 10 PostgreSQL tests passed) | Reported from separate review run on 2 January 2027 against disposable PostgreSQL |
| Backend lint | `.venv/bin/ruff check .` | `2027-01-02` | **All checks passed!** | 0 errors |
| Frontend tests | `npm --prefix frontend test` (`vitest run`) | `2027-01-02` | **18 passed / 18 files, 97 tests passed** (`33.21s`) | Node `v24.14.0`, Vitest `v5.1.2` |
| Frontend lint | `npm --prefix frontend run lint` (`oxlint`) | `2027-01-02` | **0 errors, 25 warnings** (`139ms`) | Pre-existing React Compiler/hook warnings (`set-state-in-effect`, etc.) |
| Frontend build | `npm --prefix frontend run build` (`tsc -b && vite build`) | `2027-01-02` | **Succeeded** (`2.66s`) | Existing Vite chunk-size warning (`index-B2X3d4R-.js` = `867.10 kB`) |

*Could not verify in this documentation pass:* Live PostgreSQL migration revision on the developer's main database, browser visual walkthrough/screenshots, and real-world facility data validity.

---

## 14. Empirical Evaluation Results (**Synthetic Data Only**)

> **IMPORTANT — Synthetic Data Notice:** Every figure in this section is reproduced verbatim from [docs/evaluation/results.md](evaluation/results.md) (2026-12-30) and [docs/evaluation/donor-choice.md](evaluation/donor-choice.md) (2027-01-02). Facilities and medicines are KMHFR/KEML reference rows; **all inventory, orders, transfers, consumption history, and results are synthetic demonstration data** seeded with `--as-of 2026-12-30` (consumption window `2024-12-31` to `2026-12-30`, 248 series). These figures are **not** evidence of real-world facility demand, clinical performance, or national impact. Methods, thresholds, and seeds were not tuned to improve results.

### 14.1 Backtest Runs (`docs/evaluation/results.md`)

- **Run a:** All 248 series, step `7`, 180 days, `ROP` / `MA7` / `RANDOM_FOREST` → 5,952 cases, 0 skipped, runtime `906.67s`.
- **Run b:** All 248 series, step `1` (daily), 180 days, `ROP` / `MA7` → 41,416 cases, 0 skipped, runtime `27.88s`.
- **Run c:** Seeded 30-series sample (seed `20260930`), step `1` (daily), 180 days, `ROP` / `MA7` / `RANDOM_FOREST` → 5,010 cases, 0 skipped, runtime `813.26s`.

### 14.2 Warning Classification (95% Series-Bootstrap CIs, 1000 Rounds, excl. `already_below`)

| Run | Method | TP | FP | FN | TN | Precision [95% CI] | Recall [95% CI] | F1 | Recall − ROP [95% CI] |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: | --- |
| Run a (248, step 7) | ROP | 785 | 83 | 20 | 4,775 | 0.904 [0.885, 0.921] | **0.975** [0.965, 0.985] | 0.938 | 0.000 [0.000, 0.000] |
| Run a (248, step 7) | MA7 | 748 | 29 | 57 | 4,829 | **0.963** [0.950, 0.974] | 0.929 [0.911, 0.947] | **0.946** | −0.046 [−0.063, −0.031] |
| Run a (248, step 7) | Random Forest | 774 | 71 | 31 | 4,787 | 0.916 [0.899, 0.933] | 0.961 [0.948, 0.973] | 0.938 | −0.014 [−0.022, −0.006] |
| Run b (248, step 1) | ROP | 5,972 | 583 | 146 | 32,599 | 0.911 [0.903, 0.918] | **0.976** [0.971, 0.981] | 0.942 | 0.000 [0.000, 0.000] |
| Run b (248, step 1) | MA7 | 5,768 | 357 | 350 | 32,825 | **0.942** [0.934, 0.949] | 0.943 [0.934, 0.951] | 0.942 | −0.033 [−0.041, −0.027] |
| Run c (30, step 1) | ROP | 845 | 92 | 23 | 3,742 | 0.902 [0.881, 0.919] | **0.974** [0.963, 0.984] | 0.936 | 0.000 [0.000, 0.000] |
| Run c (30, step 1) | MA7 | 826 | 60 | 42 | 3,774 | **0.932** [0.914, 0.947] | 0.952 [0.926, 0.975] | **0.942** | −0.022 [−0.041, −0.005] |
| Run c (30, step 1) | Random Forest | 833 | 74 | 35 | 3,760 | 0.918 [0.902, 0.932] | 0.960 [0.942, 0.977] | 0.939 | −0.014 [−0.026, −0.003] |

### 14.3 Warning Days, Days-to-Breach MAE & Shortage Error

| Run | Method | Detected | Missed | Mean Warning Days | Median Warning Days | Days-to-Breach MAE | Shortage Error |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Run a (step 7) | ROP | — | — | — | — | 0.722 | 0.157 |
| Run a (step 7) | MA7 | — | — | — | — | 0.722 | **0.124** |
| Run a (step 7) | Random Forest | — | — | — | — | 0.762 | 0.148 |
| Run b (daily) | ROP | **663** | **17** | **12.406** | **14.000** | **0.730** | 0.157 |
| Run b (daily) | MA7 | 657 | 23 | 12.119 | 13.000 | 0.746 | **0.142** |
| Run c (daily) | ROP | **101** | **3** | **12.188** | 14.000 | 0.775 | 0.163 |
| Run c (daily) | MA7 | 100 | 4 | 12.040 | 14.000 | 0.752 | **0.147** |
| Run c (daily) | Random Forest | 97 | 7 | 12.062 | 14.000 | **0.747** | **0.147** |

### 14.4 Redistribution Coverage & Point Forecast Error

| Run | Method | Covered / Actual Shortage* | Coverage | Donor Transfers | Unsafe Donor Rate |
| --- | --- | --- | ---: | ---: | ---: |
| Run a (step 7) | ROP | 56,348.29 / 63,912.00 | **0.882** | 1,085 | **0.010** (11) |
| Run a (step 7) | MA7 | 54,376.56 / 63,912.00 | 0.851 | 1,016 | 0.032 (33) |
| Run a (step 7) | Random Forest | 55,415.57 / 63,912.00 | 0.867 | 1,069 | 0.012 (13) |
| Run b (daily) | ROP | 407,010.53 / 473,635.00 | **0.859** | 8,020 | **0.011** (89) |
| Run b (daily) | MA7 | 394,834.14 / 473,635.00 | 0.834 | 7,702 | 0.042 (326) |

\*Aggregate totals add quantities across medicines (mixed units); they are simulation indicators, not unit-normalized totals.

**Existing 14-day pooled holdout forecast error (separate from warning backtest; 248 series, 3,471 observations):**
- `MA7`: MAE `2.8807`, RMSE `4.5399`, WAPE `38.16%`
- `RANDOM_FOREST`: MAE **`1.9627`**, RMSE **`3.5335`**, WAPE **`26.00%`**

### 14.5 Donor Choice Comparison (`docs/evaluation/donor-choice.md`, step 7, 248 series)

| Method | Policy | Coverage | Donor Transfers | Unsafe Donor Rate | Mean Distance (km) |
| --- | --- | ---: | ---: | ---: | ---: |
| ROP | Single donor | 0.882 | 1,085 | 0.010 (11) | 6.141 |
| ROP | Plan without margin | **0.887** | 1,323 | 0.039 (52) | **3.750** |
| ROP | Plan with margin (3 days) | 0.870 | 1,285 | **0.002** (2) | 3.839 |
| MA7 | Single donor | 0.851 | 1,016 | 0.032 (33) | 6.221 |
| MA7 | Plan without margin | **0.856** | 1,238 | 0.129 (160) | **3.717** |
| MA7 | Plan with margin (3 days) | 0.842 | 1,207 | **0.015** (18) | 3.795 |

### 14.6 Key Honest Finding — Where the Reorder Point (ROP) Beats Forecasting

In this synthetic dataset, **the simple 90-day reorder-point baseline (`ROP`) outperforms both `MA7` and `RANDOM_FOREST` on several key operational metrics:**
- **Warning recall:** `ROP` (`0.975` in Run a; `0.976` in Run b; `0.974` in Run c) beats both `MA7` (`0.929`–`0.952`) and `RANDOM_FOREST` (`0.960`–`0.961`), with 95% bootstrap CIs for `method − ROP` wholly below zero in every run.
- **Detected events & warning lead time:** On daily runs, `ROP` misses fewer stockout events (`17` vs `23` for `MA7` in Run b; `3` vs `4` for `MA7` and `7` for `RANDOM_FOREST` in Run c) and gives slightly earlier mean warning (`12.406` vs `12.119` days in Run b).
- **Redistribution coverage & donor safety:** `ROP` covers a higher share of actual shortage (`0.882` vs `0.851` `MA7` and `0.867` `RF` in Run a) with the lowest unsafe donor rate (`0.010` vs `0.032` `MA7` and `0.012` `RF`).

Conversely, **`RANDOM_FOREST` clearly wins on point demand forecasting error** (14-day holdout WAPE `26.00%` vs `38.16%` for `MA7`), and **`MA7` / `RANDOM_FOREST` achieve higher warning precision** (fewer false alarms: `0.963` `MA7` / `0.916` `RF` vs `0.904` `ROP` in Run a) and lower shortage magnitude error (`0.124` `MA7` / `0.148` `RF` vs `0.157` `ROP`).

Charts committed in `docs/evaluation/`: `precision_recall.png`, `warning_days.png`, `shortage_error.png`, and `redistribution_coverage.png`.

---

## 15. Limitations & Verification Against November 2026 Review

### 15.1 Old Limitations Checked Against Current Code (Removed / Fixed)

The following limitations recorded in the November 2026 technical accuracy review and earlier documentation have been **resolved in the current codebase** and are therefore removed from active limitations:

| Old Limitation (Nov 2026) | Status Now | Proof in Code |
| --- | --- | --- |
| `lead_time_days` stored on policies but unused in risk assessment | **FIXED (Phase 10)** | `app/services/risk.py` snapshots `lead_time_days`; `RiskAssessment.order_by_date` & `order_too_late` exposed in API/dashboard/UI |
| Inventory Officer read access not scoped consistently across endpoints | **FIXED (Phases 08a–08c, 16–18)** | `app/services/access.py` enforces facility scoping across inventory, transactions, batches, consumption, dashboard, forecasts, risk, alerts, purchase orders, explanations, scenarios, recommendations, transfers, and audit (own `user_id` only); donor fields redacted for officers |
| No standalone persisted alerts or acknowledgement workflow | **FIXED (Phase 18)** | `alerts` table (`20270103_alerts`), `app/services/alerts.py`, `app/api/routes/alerts.py`, `AlertsPage.tsx`, sidebar open-count badge |
| No reorder-point / safety-stock operational baseline comparison | **FIXED (Phases 13–14)** | `app/services/backtest.py`, `app/services/evaluation_report.py`, `docs/evaluation/results.md` |
| No forecast freshness / age enforcement in risk or redistribution | **FIXED (Phases 03–04)** | `MAX_DATA_AGE_DAYS = 7` in `forecasting.py`; `MAX_FORECAST_AGE_DAYS = 3` in `usable_forecast_points()` (`risk.py`) |
| Redistribution ignored open commitments and used horizon-end stock | **FIXED (Phases 01–02)** | `redistribution.py` deducts open recommendations/transfers and computes positions from lowest projected stock |
| No bulk forecast/risk refresh (pair-by-pair only) | **FIXED (Phase 15)** | `refresh_jobs` table, `app/services/refresh.py`, `POST /api/v1/refresh-jobs`, **Refresh all** button on Risk page |
| No ordering/receiving workflow or supplier performance metrics | **FIXED (Phase 16)** | `app/services/ordering.py`, `purchase_order_receipts`, `app/api/routes/purchase_orders.py`, `OrdersPage.tsx` |
| No batch lifecycle, FEFO consumption, or expired-stock exclusion | **FIXED (Phase 17)** | `batch_movements`, `app/services/batches.py`, `split_fefo()`, `usable_stock()` in risk/redistribution/ordering/scenarios, `BatchesPage.tsx` |
| Open transfers ignored by risk assessments, scenarios, and analytics | **FIXED (Phase 12)** | `TRANSFER_TRANSIT_DAYS = 2`, `get_transfer_schedules()` in `app/services/risk.py`, `scenario-1.2` / `1.3` |
| Stockout days treated as zero/partial true demand in forecasting | **FIXED (Phase 11)** | `build_demand_series()` censoring & 28-day uncensored mean estimation; out-of-stock items remain forecastable |
| `reporting_default_days` had no consumer | **FIXED** | `frontend/src/pages/ConsumptionLogPage.tsx` reads `reporting_default_days` to initialize its reporting date window |

### 15.2 Active Remaining Limitations

- **Synthetic operational data & external validity:** No approved real-world facility operational dataset was available; evaluation figures cannot be generalized to real Kenyan facilities.
- **No historical data import (`FR7`):** `data_import_jobs` / `data_import_errors` tables and CSV/Excel import pipelines do not exist.
- **Incomplete master-data management (`FR2`, `FR3`):** Facilities and medicines support list and Admin create only (no edit/archive UI or endpoints); `facility_medicine_policies` have no CRUD API/UI; User Management is a read-only demo directory.
- **Future expiry not deducted in trajectories:** Already-expired stock is excluded from `usable_stock()`, but batches that will expire *during* a future forecast horizon are not subtracted in advance.
- **Fixed transit-time assumption & overdue optimism:** Open transfer transit time is fixed at `TRANSFER_TRANSIT_DAYS = 2`; overdue `IN_TRANSIT` transfers are assumed to arrive `today + 1`.
- **Single-process bulk refresh worker:** `refresh_jobs` executes inside a daemon thread in the API process (not a distributed task queue); multi-worker deployments are outside current design.
- **No date-alert scheduler or external notifications:** `EXPIRY` and `ORDER_OVERDUE` alerts sync on dashboard/alerts API requests; `ORDER_BY_WITHIN_3_DAYS` alerts only update when a risk assessment is saved; there is no email/SMS push delivery.
- **Snapshot staleness:** Saved risk assessments, recommendations, and scenarios are point-in-time snapshots and must be regenerated after stock/transfer changes.
- **Donor plan & distance simplifications:** Distance is straight-line haversine distance (not road distance, travel time, or cost); expiry usability during remaining shelf life is not verified; recommendations are deterministic feasible allocations (not mathematical optimization); only a 3-day donor margin was evaluated; approval rechecks donor usable stock, not fresh recipient need.
- **Backtest & evaluation boundaries:** Warning backtest excludes deliveries, receipts, POs, transfers, and batch expiry; shortage/coverage totals sum mixed medicine units; 95% bootstrap intervals are percentile rather than BCa.
- **Stockout-day censoring assumptions:** Partial-day stockouts that still end the day with stock `> 0` are undetected; reconstructed balances assume ledger/balance consistency.
- **Heuristic uncertainty bounds & QA prefix:** Prediction bounds are symmetric `±1.96 × pstdev(residuals)`, not calibrated intervals. `QA-` exclusion relies on reference-number prefix convention rather than a dedicated flag.
- **Timezone & audit storage:** Server-local `date.today()` is used for date rules (deployment must run in `Africa/Nairobi`); audit logs are read-only in the API/UI but not cryptographically tamper-proof against DBAs.
- **No human user study:** No formal usability evaluation or field pilot with health-facility staff was performed (`RQ5` partial).
- **Existing static/build warnings:** 25 Oxlint warnings (mostly React `set-state-in-effect`), 1 Vite large-chunk warning, and 1 Starlette `httpx`/`httpx2` deprecation warning remain.

---

## 16. Future Work

Prioritized enhancements identified from the proposal and code gaps:

1. **Medicine Priority / Criticality Tiers (VEN / Essentiality):** Add a priority classification (e.g., Vital / Essential / Non-Essential or emergency tracer flag) on `medicines` so risk ranking, alerts, shortage allocation, and donor-plan ordering prioritize life-saving medicines ahead of lower-priority items when donor surplus is scarce.
2. **Validated Historical Data Import (`FR7`):** Implement `data_import_jobs` and `data_import_errors` tables plus CSV/Excel upload, schema validation, dry-run preview, duplicate detection, and transactional ingestion into `inventory_transactions` and `batches`.
3. **Facility Stock Requests / Requisitions:** Add a formal pull-based requisition workflow allowing Inventory Officers to submit medicine stock requests to managers or partner facilities, linking requests to redistribution recommendations or purchase orders.
4. **Physical Stock Count Check / Cycle Counting:** Implement stocktake/reconciliation sessions comparing physical counted quantities (by batch) against system `inventory_balances`, flagging variances and generating approved `ADJUSTMENT_IN`/`ADJUSTMENT_OUT` entries with mandatory audit reasons.
5. **Policy, Facility, Medicine & User Administration CRUD:** Add edit/deactivate endpoints and UI for facilities, medicines, `facility_medicine_policies` (`safety_stock`, `lead_time_days`, `reorder_point`), and user account lifecycle management (password reset, creation, deactivation).
6. **In-Horizon Expiry Projection & Shelf-Life Checking:** Subtract batches expiring within the forecast window from projected trajectories and verify remaining shelf life exceeds transit + consumption time before recommending transfers.
7. **Scheduled Alert Sync & Multi-Channel Notifications:** Move `sync_date_alerts` and time-crossing `ORDER_BY_WITHIN_3_DAYS` checks to a scheduled job and add optional email/SMS alerts.
8. **Transport-Aware Redistribution & Multi-Item POs:** Replace straight-line haversine distance with road distance/travel time and cost constraints; evaluate alternative donor margin values and true optimization (MILP); support multi-item purchase orders and link historical supplier delays into risk/lead-time modelling.
9. **Dedicated Background Worker & Real-World Validation:** Move `refresh_jobs` to an external worker queue (e.g., Celery/RQ/Arq) for multi-worker deployments; pursue approved anonymized Kenyan facility data, formal usability testing (`RQ5`), probabilistic/quantile forecasting intervals, and external evaluation against real stockout outcomes.
10. **Dedicated Verification Flag & Security Hardening:** Replace the `QA-` reference-prefix convention with an explicit boolean/category column on `inventory_transactions`, enforce explicit `Africa/Nairobi` clock utilities instead of server-local `date.today()`, and add optional rate limiting and PostgreSQL-verified CI badges for release documentation.
