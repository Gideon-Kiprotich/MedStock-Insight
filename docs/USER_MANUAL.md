# MedStock Insight — User Manual

**Application Version:** `v0.1.0`  
**Date:** 2027-01-02  
**Environment Notice:** MedStock Insight is a **demonstration operational decision-support prototype**. Facility and medicine identities come from KMHFR / KEML 2023 reference records, while all inventory, users, orders, transfers, alerts, and consumption histories are **synthetic demonstration data**. Recommendations and forecasts require human review and do not execute physical transfers or procurement automatically.

---

## 1. Roles and Access Overview

Every user logs in with an email address and password (`POST /api/v1/auth/login`). Passwords for seeded demonstration accounts are supplied locally via `MEDSTOCK_DEMO_PASSWORD` when running `scripts/seed.py`; they are never displayed in the application.

| Role | Display Name | Facility Scope | Key Permissions |
| --- | --- | --- | --- |
| `ADMINISTRATOR` | Systems Administrator | All facilities | Full access: users directory (read-only), system settings, facilities/medicines creation, inventory transactions, batch write-offs, forecasts, refresh all, risk, alerts, orders & receiving, redistribution & donor plans, transfers, analytics, full audit trail |
| `SUPPLY_CHAIN_MANAGER` | Supply Chain Manager | All facilities | Network operations: forecasts, refresh all, risk, alerts, orders & receiving, supplier performance, redistribution & donor plans, approve/reject recommendations, create/dispatch/complete/cancel transfers, scenarios, decision analytics, audit trail. Cannot edit system settings, view Users page, or record direct inventory transactions/write-offs |
| `INVENTORY_OFFICER` | Inventory Officer | Assigned facility only | Facility operations: view dashboard/inventory/batches/forecasts/risk/alerts/orders/consumption for own facility; record manual inventory movements and batch write-offs for own facility; receive PO deliveries for own facility; complete `IN_TRANSIT` transfers at own destination facility; view/acknowledge own facility alerts; view recommendations/transfers involving own facility (donor details redacted in risk explanations and scenarios); view own audit entries. Cannot access Decision Analytics, User Management, Refresh all, order creation, or approval/dispatch actions |

### Seeded Demonstration Accounts (Synthetic)

Created by `scripts/seed.py` (no real staff identities; password set by local `MEDSTOCK_DEMO_PASSWORD`):

| Name | Email | Role | Assigned Facility Code |
| --- | --- | --- | --- |
| Grace Njeri | `grace.njeri.demo@medstock.example` | Systems Administrator | `13023` |
| Daniel Otieno | `daniel.otieno.demo@medstock.example` | Supply Chain Manager | `13023` |
| Miriam Wanjiku | `miriam.wanjiku.demo@medstock.example` | Inventory Officer | `13080` |
| Faith Achieng | `faith.achi.demo@medstock.example` | Inventory Officer | `17411` |
| Peter Mutua | `peter.mutua.demo@medstock.example` | Inventory Officer | `13156` |
| Aisha Hassan | `aisha.hassan.demo@medstock.example` | Inventory Officer | `13076` |

### Data Trust Badges

The interface labels every number to separate confirmed records from estimates:
- **CONFIRMED** — Recorded ledger facts, current inventory, or persisted reference/registry records.
- **DERIVED** — Calculated from confirmed facts using deterministic rules (e.g., consumption totals, stockout risk levels).
- **PREDICTED** — Statistical/ML demand forecasts (estimates, not guarantees).
- **RECOMMENDED** — Advisory redistribution quantities requiring human review and approval.

---

## 2. Signing In, Layout & Navigation

### Login Page
1. Open the application URL (default Vite dev server: `http://127.0.0.1:5173`).
2. Enter your **Email address** and **Password**.
3. Click **Sign In**. On success, a bearer JWT is stored in browser `localStorage` and expires after `60` minutes by default (HTTP `401` clears the session and returns you to Sign In).

### Top Bar & Sidebar
- **Demonstration Banner:** Appears at the top of every screen reminding users that operational data is simulated.
- **Top Navbar:** Shows application title, signed-in user name and role, mobile menu toggle, and **Sign Out** button.
- **Sidebar Navigation:**
  - *Operational Workflows:* Dashboard, Inventory Balances, Batches, Medicine Catalog, Demand Forecasts, Scenario Analysis, Stockout Risk, Alerts (with red badge showing **OPEN** alerts count only), Redistribution Queue, Transfer Tracking, Orders, Facilities Directory, Audit Trail.
  - *System Modules:* Consumption Log, Decision Analytics (hidden from Inventory Officers), User Management (Administrators only), System Settings.

If a user attempts to open a restricted page directly, `App.tsx` falls back to the Dashboard; backend RBAC remains authoritative.

---

## 3. Page-by-Page Reference & Workflows

### 3.1 Operational Control Dashboard
- **Who can view:** All roles (Inventory Officers see only their assigned facility).
- **What it shows:**
  - **Quick shortcuts:** **Open Scenario Analysis**, and **View Decision Analytics** (hidden from Officers).
  - **Critical & High Stockout Risk card:** Shows Critical + High counts, `Active Stockouts`, and `Too late to order` count. Click to open Stockout Risk.
  - **Pending Redistribution Queue card:** Actionable recommendations awaiting human review. Click to open Redistribution Queue.
  - **In-Transit Transfers card:** Live count of `IN_TRANSIT` transfers (independent of the recent 20-row list). Click to open Transfer Tracking.
  - **Inventory Health Breakdown card:** Disjoint counts (`Healthy`, `At Risk`, `Stockout`) plus `A pairs assessed, B not assessed`.
  - **Expired batches / Expiring soon batches cards:** Positive-quantity expired batches and batches expiring within 90 days. Clicking opens the Batches page (apply the desired expiry filter there).
  - **Open alerts card:** Count of `OPEN` alerts only (excludes acknowledged alerts). Click to open Alerts.
  - **Worklist, queue, recent transfers, facility summaries**, and (Admin/SCM only) **Forecasting performance** panel from the latest aggregate evaluation.
- **Refresh:** Click **Refresh Data** to reload the dashboard and synchronize date-based alerts (`EXPIRY`, `ORDER_OVERDUE`).

### 3.2 Inventory Balances (`Inventory Balances`)
- **Who can view:** All roles (Officers locked to own facility).
- **Who can record movements:** Administrators and Inventory Officers (own facility only). Supply Chain Managers are read-only here.
- **What it shows:** Current balances per facility and medicine. When any displayed row has expired batch stock, extra **Expired** and **Usable** columns appear automatically (`usable = max(balance - expired, 0)`).
- **Recording a manual stock movement:**
  1. Click **Record Inventory Transaction**.
  2. Choose facility (auto-scoped for Officers), medicine, and movement type (`RECEIPT`, `CONSUMPTION`, `ADJUSTMENT_IN`, `ADJUSTMENT_OUT`). Direct `TRANSFER_IN` / `TRANSFER_OUT` entries are rejected by the server; use Transfer Tracking instead.
  3. Enter **Quantity** (supports decimals, minimum `0.01`) and **Transaction Date** (defaults to local today; future dates are rejected).
  4. **For `RECEIPT` movements:** enter **Batch Number** and **Expiry Date** (required in the UI; past expiry dates are rejected; same batch number + same expiry merges quantities, while same number + different expiry returns an error).
  5. Click **Record Transaction**. Validation errors appear inline inside the open dialog without losing your entries.
  6. Note: `CONSUMPTION` and `ADJUSTMENT_OUT` automatically deduct from unexpired batches **earliest-expiry first (FEFO)**, then unbatched stock. Expired stock is never consumed and cannot cause stock to go negative.

### 3.3 Batches & Expiry (`Batches`)
- **Who can view:** All roles (Officers locked to own facility).
- **Who can write off stock:** Administrators (any facility) and Inventory Officers (own facility only).
- **What it shows:** Only batches with **positive quantity** (`quantity > 0`). Status badges indicate **Expired** (`expiry_date < today`), **Expiring soon** (within 90 days), or **Valid**.
- **Filters:** Facility, Medicine, and Expiry (`Expired`, `Expiring within 30/60/90 days`) with pagination.
- **Writing off a batch (expired or valid):**
  1. Locate the batch row and click **Write off**.
  2. Confirm or adjust the quantity (defaults to the full batch quantity) and add an optional note, then click **Review write-off**.
  3. Click **Confirm write-off**. The server records an `ADJUSTMENT_OUT` transaction linked to that `batch_id` and writes a negative `batch_movements` record.
  4. If an error occurs, it appears inside the dialog so you can adjust and retry.

### 3.4 Medicine Catalog & Medicine Detail (`Medicine Catalog`)
- **Who can view:** All roles.
- **Medicine Catalog:** Search KEML 2023 medicines by name or code. Expand *Source and provenance* on any card to see KEML section, AWaRe classification (where verified), retrieval date, and source URL.
- **Medicine Detail:** Click any medicine card to view a facility-scoped detail screen (Officers see only their own facility) displaying current balance, transaction history, latest risk assessment, and latest forecast chart.

### 3.5 Consumption Log (`Consumption Log`)
- **Who can view:** All roles (Officers locked to own facility).
- **What it shows:** Confirmed `CONSUMPTION` ledger entries, metrics, and trend chart. The initial date window uses `Default reporting period` from System Settings (`7`, `30`, or `90` days).
- **Recording consumption:** Administrators and Inventory Officers (own facility only; Supply Chain Managers are read-only) can click **Record Consumption**, complete the form (`max` date set to local today), and click **Record Consumption** to submit. Click **Default period** to reset the date window. Note: rows whose reference starts with `QA-` remain visible in the consumption log ledger but are excluded from forecasting and analytical metrics.

### 3.6 Demand Forecasts (`Demand Forecasts`)
- **Who can view:** All roles (Officers locked to own facility).
- **Who can generate:** Administrators and Supply Chain Managers.
- **Workflow:**
  1. Click **Generate Forecast Run**.
  2. Select facility and medicine, model (`MOVING_AVERAGE_7D` or `RANDOM_FOREST`), horizon (`1–90` days, defaults to System Settings), and lookback (`14–730`, default `90` days).
  3. Click **Run Forecast**. If stock records are older than 7 days (and stock is positive), forecasting rejects the request (`422`) so stale unrecorded days are not treated as zero demand. Out-of-stock items (`balance <= 0`) can still be forecasted with empty days censored and estimated.
  4. Inspect the daily forecast chart (solid historical vs dashed predicted with heuristic residual bounds). When stockout days were adjusted during training, the page displays `N stockout days adjusted in training data`.
  5. **Forecast evaluation panels** (`ForecastEvaluationPanel` and `AggregateEvaluationPanel`) are visible to Administrators and Supply Chain Managers only (hidden from Officers).

### 3.7 Scenario Analysis (`Scenario Analysis`)
- **Who can view / run:** All roles (Officers scoped to own facility; donor context and recommended quantities are redacted for Officers).
- **Purpose:** Read-only what-if simulations (e.g., purchase-order delivery delays, demand shocks) saved as replayable snapshots (`scenario-1.3`). Select facility, medicine, and assumptions, then click **Apply scenario**. Click **Replay saved inputs** to re-run the saved snapshot. Open transfers are included in the snapshot; simulated PO delays shift PO delivery dates only and never mutate inventory.

### 3.8 Stockout Risk & Refresh All (`Stockout Risk`)
- **Who can view:** All roles (Officers locked to own facility).
- **Who can run Refresh all / Create order:** Administrators and Supply Chain Managers.
- **Note on single assessments:** There is no single-pair generate button in the Stockout Risk UI; single assessments are generated via the API (`POST /api/v1/risk-assessments/generate`, requiring a completed forecast generated within the last **3 days**). In the UI, use **Refresh all**.
- **Bulk Refresh All (Admin / SCM only):**
  1. Click **Refresh all**.
  2. In the confirmation dialog (*Refresh all forecasts and risk assessments*), choose the model (`MOVING_AVERAGE_7D` — faster, ~34 s for 248 pairs in seeded timing — or `RANDOM_FOREST` — slower, ~8.7 min for 248 pairs) and horizon.
  3. Click **Confirm refresh** to start the background job (`POST /api/v1/refresh-jobs`). Only one job can run at a time.
  4. Watch the live progress line (`processed of total, failed failed`) and any per-pair failure reasons. Reloading the page resumes monitoring of the running or latest job.
  5. When finished, the Risk table reloads automatically. Jobs stuck without heartbeat for 10+ minutes are recovered automatically when viewing the page or starting a new job.
- **Reading the Risk table & Explanation modal:**
  - **Order timing badges:** **Too late to order** (red) when `order_by_date < today`; **Order by `<date>`** (amber) when a breach is projected with lead time; blank when no breach or no lead time.
  - **Transfer lines** (shown only when `> 0`): `Incoming by transfer: N` and `Reserved for transfer: N`.
  - **Expired stock line** (shown only when `> 0`): `Expired stock excluded: N`.
  - **Create order shortcut (Admin / SCM only):** On rows with order timing, click **Create order** to jump to the Orders page with facility and medicine pre-filled.

### 3.9 Alerts (`Alerts`)
- **Who can view & acknowledge:** All roles (Officers locked to own facility).
- **Sidebar badge:** Displays the count of **`OPEN` alerts only**. Acknowledging an alert lowers the badge immediately without a page reload; if severity later escalates (e.g., `HIGH` to `CRITICAL`), the alert reopens to `OPEN` and counts again.
- **Filters:** Type (`STOCKOUT_RISK`, `EXPIRY`, `ORDER_OVERDUE`), Severity (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`), Status (`OPEN`, `ACKNOWLEDGED`, `RESOLVED`), and Facility.
- **Actions:**
  - Click a related-page link to jump straight to Stockout Risk, Batches, or Orders.
  - Click **Acknowledge** on an individual row to mark one alert `ACKNOWLEDGED` (audited; idempotent).
  - Click **Acknowledge all** to acknowledge all open alerts matching the current filters.
- **Note:** Date-based alerts (`EXPIRY` and `ORDER_OVERDUE`) synchronize whenever the Alerts or Dashboard pages are loaded. `STOCKOUT_RISK` alerts update whenever a risk assessment is saved (individually or via Refresh all).

### 3.10 Orders & Receiving (`Orders`)
- **Who can view:** All roles (Officers locked to own facility).
- **Who can create / manage orders:** Administrators and Supply Chain Managers.
- **Who can receive stock:** Administrators, Supply Chain Managers, and Inventory Officers assigned to the order's facility.
- **Orders list:** Filter by status (`CONFIRMED`, `PARTIALLY_RECEIVED`, `RECEIVED`, `CANCELLED`), supplier, facility, and overdue state. Open orders past expected delivery date show an **Overdue** badge.
- **Creating a new order (Admin / SCM only):**
  1. Click **New order** (or arrive via **Create order** from Stockout Risk).
  2. Select facility and medicine. The form loads the server-calculated suggested quantity (`planning_horizon = lead_time_days + 14` days) and full breakdown (forecast demand, safety stock, usable on-hand, open PO remaining, incoming/reserved transfers).
  3. If no usable/fresh forecast exists, the error message explains why and you can still enter a manual quantity.
  4. Edit quantity if needed, choose/enter supplier name (datalist suggests existing suppliers), set expected delivery date, and click **Create order**.
- **Order detail actions (status & role controlled):**
  - **Receive stock** (open statuses; Admin/SCM or assigned facility Officer): enter quantity (`<= remaining`), receipt date (`order_date <= date <= today`), **Batch Number**, and **Expiry Date** (required in UI; past dates rejected), then click **Record receipt**. The form generates a unique `client_request_key` once when opened and reuses it across retries so network errors cannot double-receive stock.
  - **Change date** → **Save date** (open statuses; Admin/SCM).
  - **Cancel order** → **Confirm cancel** (`CONFIRMED` with nothing received; Admin/SCM, confirmation required).
  - **Close short** → **Confirm close short** (`PARTIALLY_RECEIVED`; Admin/SCM, confirmation required; sets status `RECEIVED` while preserving ordered and received totals).
- **Orders list / Supplier performance tabs:** Switch between **Orders list** and **Supplier performance** (shows supplier, orders count, fill rate, mean days from order to final receipt, and on-time share; `"n/a"` where no closed data exists).

### 3.11 Redistribution Queue & Donor Plans (`Redistribution Queue`)
- **Who can view:** All roles (Officers see recommendations where their facility is source or destination).
- **Who can generate / approve / reject:** Administrators and Supply Chain Managers.
- **Generating a multi-donor plan (primary action):**
  1. Click **Generate donor plan**, select destination facility, medicine, and planning horizon, then click **Generate Donor Plan**.
  2. The engine reserves a **3-day donor demand margin**, prioritizes unexpired batches expiring within 90 days (earliest first), then nearest straight-line haversine distance, then larger post-margin surplus, taking up to **3 donors** (skipping quantities `< 1` unit).
  3. Review the plan result panel showing each donor's allocated quantity, distance (`km`), margin (`Margin: 3 days` + units reserved), reason, expiry date used, and total covered vs uncovered shortage.
  4. Up to 3 ordinary `PENDING_REVIEW` recommendations are created atomically.
- **Generating a single-donor recommendation (secondary action):**
  - Click **Generate Recommendation**, fill the form, and click **Generate Recommendation** to create one recommendation from the largest-surplus eligible donor (`redistribution-1.2`, no 3-day margin).
- **Reviewing recommendations:**
  - Click **Approve Recommendation** (revalidates donor current usable stock against safety stock and extends expiry by 24 hours) or **Reject Recommendation** (audited). Approval does **not** move physical inventory; navigate to Transfer Tracking to execute.

### 3.12 Transfer Tracking (`Transfer Tracking`)
- **Workflow:** `APPROVED -> IN_TRANSIT -> COMPLETED` (or `APPROVED -> CANCELLED` before dispatch).
- **Who can view:** All roles (Officers see transfers where their facility is source or destination).
- **Actions:**
  1. **Create Transfer** (Admin / SCM): Select an `APPROVED`, unexpired recommendation and quantity (`<= recommended`), then click **Create Transfer**. Does not change inventory yet.
  2. **Dispatch** (Admin / SCM): Deducts source usable stock via `TRANSFER_OUT` ledger transaction and FEFO batch movements (status becomes `IN_TRANSIT`). Allowed even if the recommendation's 24-hour window passed after approval.
  3. **Complete Receipt** (Admin / SCM, or Officer assigned to destination): Adds destination stock via `TRANSFER_IN` preserving dispatched batch numbers and expiry dates (status becomes `COMPLETED`).
  4. **Cancel** → **Confirm Cancellation** (Admin / SCM): Allowed only while `APPROVED`; rejected once `IN_TRANSIT`.

### 3.13 Facilities Directory, Decision Analytics, Audit Trail, Users & System Settings
- **Facilities Directory (`Facilities Directory`):** All roles. Search KMHFR Nairobi reference facilities, expand *Source and facility details* for KEPH level, ownership, capacity, transfer eligibility (prototype config), and registry URL.
- **Decision Analytics (`Decision Analytics`):** Admin and SCM only (hidden from Officers). Click **Evaluate full network** to run/view the 14-day holdout forecast evaluation (`MA7` vs `RANDOM_FOREST` with stockout-corrected demand) and operational summaries.
- **Audit Trail (`Audit Trail`):** All roles. Read-only log of decisions and inventory state changes, filterable by action and entity type. Inventory Officers see only their own user entries.
- **User Management (`User Management`):** Administrators only. Read-only table of synthetic demonstration accounts, assigned facilities, roles, status, and last login. (Creating/editing users is not implemented in the UI.)
- **System Settings (`System Settings`):** All roles can view; **Administrators only** can edit **Forecast default horizon** (`7`, `14`, or `30` days) and **Default reporting period** (`7`, `30`, or `90` days; initializes Consumption Log) and click **Save Settings** (or **Cancel**). Displays read-only risk thresholds, timezone (`Africa/Nairobi`), security boundary notes, and the **ML Model Registry** table. Every settings update writes a `SYSTEM_SETTINGS_UPDATED` audit record.

---

## 4. End-to-End Role Workflows Summary

| Role | Typical Daily / Periodic Workflow |
| --- | --- |
| **Inventory Officer** | Sign in → Check Dashboard & Alerts badge → Acknowledge facility alerts → Record `CONSUMPTION` and `RECEIPT` (with batch & expiry) on Inventory Balances → Monitor/write off expired batches on Batches → Receive arriving POs on Orders → Complete `IN_TRANSIT` transfers at own destination on Transfer Tracking → Review own Audit Trail |
| **Supply Chain Manager** | Sign in → Check Dashboard & Alerts → Run **Refresh all** (`MA7` or `RANDOM_FOREST`) on Stockout Risk → Review `Too late to order` rows & click **Create order** → Review overdue POs & Supplier Performance on Orders → Run **Generate donor plan** on Redistribution Queue → Approve/Reject recommendations → Create & Dispatch transfers → Monitor Decision Analytics & Scenarios |
| **Systems Administrator** | All Supply Chain Manager and Inventory Officer actions across all facilities, plus reviewing Demonstration Users, updating System Settings defaults, inspecting ML Model Registry, and reviewing the full network Audit Trail |
