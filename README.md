# BizBrain: an AI Brain for a Pharmacy ERP (DEPI graduation project)

[![tests](https://github.com/ibrahim-abd-elhadi/BizBrain-project/actions/workflows/tests.yml/badge.svg)](https://github.com/ibrahim-abd-elhadi/BizBrain-project/actions/workflows/tests.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

BizBrain is a small pharmacy ERP plus a separate AI "Brain". The Brain forecasts demand, flags stock-out risk, recommends purchase orders, writes a morning briefing, and lets the pharmacy manager chat with an agent that can propose purchase orders. Nothing is written to the ERP until the manager approves it.

This is the lighter DEPI version of the Business Brain project. The SaaS platform is cut. These stay:

- the ERP
- the Brain, as a separate service
- the integration layer between them
- all three AI parts: agentic, generative and forecasting

- **Team:** one developer
- **Deadline:** 2 December 2026
- **Data:** synthetic only, and every result is labeled synthetic

## Highlights

- **974 automated tests**, all passing: 311 ERP, 587 Brain and 76 frontend.
- **Assistant evaluation** (29 November 2026): 10 of 10 answers grounded in the data, 7 of 10 passed every check, 1.7 s median per question.
- **Human approval:** the Brain only proposes purchase orders, and nothing is written to the ERP until the manager approves it.

> Decision IDs such as `D-21` refer to `docs/BLUEPRINT_FINAL.md` in the main Business Brain project. That file isn't in this repo. This README only uses the decisions that carry over to the DEPI version.

---

## Screenshots

All data is synthetic.

| Risk and insights | 14-day forecast with its 80% range |
|---|---|
| ![Risk and insights](docs/screenshots/01-risk-and-insights.png) | ![Forecast](docs/screenshots/02-forecast.png) |
| **Morning briefing** | **Assistant in Arabic, proposing an order** |
| ![Morning briefing](docs/screenshots/03-briefing-en.png) | ![Assistant in Arabic](docs/screenshots/04-assistant-arabic-proposal.png) |
| **Manager approval** | **The draft PO in the ERP** |
| ![Approve](docs/screenshots/05-approve.png) | ![ERP draft PO](docs/screenshots/06-erp-draft-po.png) |
| **"Why?" explanation** | |
| ![Why](docs/screenshots/07-why.png) | |

---

## How to run

You need Docker with Compose v2, OpenSSL and a bash shell (Git Bash works on Windows). A Google Gemini API key is optional: without one, everything runs except the assistant, which shows "Assistant offline".

**1. Configure.** Copy the settings file and replace every `change-me` in `.env`. Use URL-safe passwords (letters, digits, `-`, `_`, `.`).

```bash
cp .env.example .env
```

**2. Create the keys and secrets.** The ERP signs logins and the Brain's service token with an Ed25519 key. The `secrets/` folder is git-ignored.

```bash
mkdir -p secrets
openssl genpkey -algorithm ed25519 -out secrets/erp_jwt_ed25519.pem
openssl pkey -in secrets/erp_jwt_ed25519.pem -pubout -out secrets/erp_jwt_ed25519.pub.pem
printf '%s' "<your Gemini API key>" > secrets/gemini_api_key   # or: : > secrets/gemini_api_key
```

**3. Start the ERP and load the synthetic data** (20 products, 90 closed days of sales).

```bash
docker compose up -d --build postgres erp-backend frontend
docker compose exec -T erp-backend python -m erp.seed
```

**4. Issue the Brain's service token.** Do this before starting the Brain, because the Brain containers mount this file.

```bash
docker compose exec -T erp-backend python -m erp.service_token issue > secrets/brain_service_token
```

**5. Start the Brain and run its first night.**

```bash
docker compose up -d --build brain-worker brain-api frontend
docker compose exec -T brain-worker brain-worker run sales-poll
docker compose exec -T brain-worker brain-worker run end-of-day
```

**6. Open the app** at <http://localhost:8080> and sign in as `manager` with the `ERP_MANAGER_PASSWORD` from `.env`.

### Useful commands

| Command | What it does |
|---|---|
| `docker compose exec -T brain-worker brain-worker run <job>` | Runs a job now: `sales-poll`, `hourly-window` or `end-of-day` |
| `docker compose exec -T erp-backend python -m erp.seed --reset` then `docker compose exec -T brain-worker brain-worker reset --yes` | Resets the demo data. Always reset both together, then run step 5's two jobs |
| `docker compose exec -T postgres sh /docker-entrypoint-initdb.d/02-brain-api-role.sh` | Re-applies the `brain_api` read-only role. It is safe to run again, for example after changing its password |
| `BRAIN_GEMINI_BASE_URL=http://127.0.0.1:9 docker compose up -d brain-api brain-worker` | Demo switch for offline mode. Run `docker compose up -d brain-api brain-worker` to go back online |
| `docker compose run --rm -v "$PWD/eval-reports:/out" brain-worker eval-assistant --out /out` | Runs the assistant evaluation set (section 10) and saves the report. On Git Bash, put `MSYS_NO_PATHCONV=1` in front |

### Tests

```bash
# from the repo root; the Python suites need Docker for testcontainers, but no Gemini key
(cd erp-backend && pip install -e ".[test]" && pytest)
(cd brain && pip install -e ".[test]" && pytest)
(cd frontend && npm ci && npm test)   # Node 24
```

---

## 1. Architecture

```mermaid
flowchart LR
    M["Pharmacy manager<br/>(browser)"] --> FE["frontend<br/>React + nginx"]
    FE -->|ERP screens| ERP["erp-backend<br/>FastAPI + Canonical API"]
    FE -->|Brain screens, chat| API
    subgraph Brain["Brain: one codebase, one image"]
        API["brain-api<br/>FastAPI + LangGraph"]
        W["brain-worker<br/>APScheduler jobs"]
    end
    W -->|"Canonical API: poll sales, read stock and open POs"| ERP
    API -->|"Canonical API: draft PO after approval"| ERP
    ERP --> EDB[("erp_db")]
    W --> BDB[("brain_db")]
    API -->|"read results, write proposals"| BDB
    API -->|"chat, Why?"| G["Google Gemini"]
    W -->|briefing| G
```

### Boundary rules

1. The ERP is the system of record.
2. The Brain never connects to `erp_db`, and the ERP never reads `brain_db`.
3. The Brain reads ERP data only through the Canonical API (section 3).
4. The Brain makes one kind of business write: a **draft** purchase order, sent only after the pharmacy manager approves it.

### Services (Docker Compose, one machine)

| Service | What it is |
|---|---|
| `erp-backend` | ERP modules and the Canonical API (Python / FastAPI) |
| `brain-api` | Brain read APIs, chat agent, proposals, approval and execution (Python / FastAPI) |
| `brain-worker` | The same Brain code with a different entry point. It runs the scheduled jobs in section 4.1 and the manual `brain-worker run <job>` command |
| `postgres` | One PostgreSQL container holding two separate databases, `erp_db` and `brain_db`. Each database has its own login: the ERP's login can reach only `erp_db`, and the Brain's login only `brain_db` |
| `frontend` | One React app with both the ERP screens and the Brain screens |

---

## 2. ERP

### 2.1 Modules

| Module | Scope in this version |
|---|---|
| Products | Product catalog, including the fields the Brain needs: preferred supplier, pack multiple and maximum order quantity |
| Suppliers | Supplier records, including lead time |
| Inventory | Stock for **one location** |
| Sales | Seeded historical sales, a **Simulate Sales** trigger and an **Upload CSV** trigger. There is no full POS sales screen |
| Purchase orders | Draft → confirmed. The Brain creates drafts after approval, and the manager confirms them in the ERP |
| Users and login | A simple login with **one role: pharmacy manager** |

The ERP computes each sale's `business_date` in the `Africa/Cairo` time zone (D-04).

### 2.2 Sales input

- **Seeded history:** a synthetic pharmacy dataset (D-41) seeded into `erp_db`. It covers **90 days** of daily sales, with demand spikes and anomalies planted for the demo.
- **Simulate Sales:** adds a batch of realistic sales for today across products. It can also add a demand spike for one chosen product.
- **Upload CSV:** each row is **one product's daily total**: date, product, units sold, units returned. The exact column names are set in the spec.

All three paths write to `erp_db`. The Brain sees them only by polling the Canonical API.

---

## 3. Integration layer: the Canonical API

This works as in the main plan, minus tenants and branches. The main plan's `contracts/` are reused, with the multi-tenant and multi-branch parts removed. Product and supplier IDs are readable strings (for example `P001`, `S001`) instead of UUIDs.

Contract files (OpenAPI, JSON Schemas, fixtures) live in contracts/.

| Endpoint | Used for |
|---|---|
| `GET /api/v1/canonical/sales` | Daily sales totals. Parameters: `from`, `to`, `updated_since`, `cursor`, `limit` |
| `GET /api/v1/canonical/products/{product_id}` | Preferred supplier, pack multiple, maximum order quantity |
| `GET /api/v1/canonical/inventory/{product_id}` | Available stock at the single location |
| `GET /api/v1/canonical/suppliers/{supplier_id}` | Supplier lead time |
| `GET /api/v1/canonical/purchase-orders` | Open purchase orders for a product, read live when a recommendation is made (D-07) |
| `POST /api/v1/canonical/purchase-orders` | Creates a **draft** purchase order. It requires an `Idempotency-Key` header set to the proposal UUID. The same key with the same body returns the original response, and the same key with a different body returns `409 IDEMPOTENCY_CONFLICT` |

### 3.1 Sales rows

Each sales row is one `(product_id, business_date)` total with these fields:

- `units_sold`
- `units_returned`
- `net_units`
- `day_status` (`open` or `closed`)
- `updated_at`

A day with `day_status = closed` is final.

Each page also carries the server's `high_watermark` (D-05).

### 3.2 Polling (D-24, D-25)

- **Interval:** the Brain polls `GET /canonical/sales` every 300 seconds.
- **Watermark:** each poll asks for rows updated since `high_watermark − 120 s`. The overlap covers normal commit delays.
- **Upsert:** rows are upserted by `(product_id, business_date)` as absolute totals, so reading a row twice is harmless.
- **Ordering:** a row with an older `updated_at` never overwrites a newer one.
- **Saving the watermark:** it's saved only after the last page, so a poll that crashes halfway just re-reads the same rows next time.
- **Credentials:** the Brain calls the ERP with a service credential, as in the main plan.

---

## 4. Brain

### 4.1 Jobs and cadence (Africa/Cairo time)

| Job | When | What it does |
|---|---|---|
| Sales poll | Every 5 minutes | Section 3.2 |
| Hourly intelligence window | Every 60 minutes | For products whose sales changed since the last window: update features, run the spike check, read fresh stock and open POs, then set risk and the recommendation. It uses **last night's** forecast |
| End-of-day run | Nightly, 02:00 | Rebuild features, **train**, forecast 14 days, score every product (spike and drop checks), run the post-deployment evaluation |
| Manual run | On demand | `brain-worker run <job>` runs any job now, for development and the demo. There is no UI button for jobs (D-38) |

Training happens only in the end-of-day run and only on closed days, never on the day that's still open (D-26, D-28).

### 4.2 Forecasting (D-20, D-31, D-32, D-35)

- **Target:** `y_units = max(net_units, 0)` on closed days. This is recorded sales, not true demand.
- **Models:** a seasonal-naive baseline plus **one global LightGBM model** across all products.
- **Model selection:** for each product, whichever model has the lower backtest WAPE wins. New products use seasonal-naive.
- **Output:** a 14-day forecast per product with a low/high range.
- **Post-deployment evaluation:** each night, yesterday's forecast is compared with actual sales. A model that gets much worse is marked degraded and replaced the next night.

### 4.3 Anomalies and risk (D-22, D-40)

- **Anomaly detection:** z-score rules on daily net units. During the day only spikes are checked. Drops are checked only on closed days.
- **Risk levels:**
  - `high` if days of cover < lead time
  - `medium` if days of cover < lead time + 2
  - `low` otherwise
- **Anomaly bump:** a high anomaly raises the risk one level.

### 4.4 Order recommendation (D-07, D-21)

```
target = ceil(forecast over (lead_time + review_period) + safety_stock)
raw    = target − available − open_po_qty
order  = raw rounded up to pack_multiple, capped at max_order_qty
```

- Only the product's preferred supplier is used.
- If supplier data is missing, there's no order recommendation, and the reason code is `NO_SUPPLIER`.
- If open-PO data is missing, there's no order recommendation, and the reason code is `OPEN_PO_UNAVAILABLE`.

### 4.5 Proposals and approval (D-09, D-13, D-18)

1. A `create_purchase_order` proposal is built **deterministically** from a recommendation. This path works without the LLM. The agent's `propose_purchase_order` tool produces the same proposal shape.
2. A proposal is immutable. Its fingerprint, `arguments_sha256`, is a SHA-256 hash of the arguments as RFC 8785 canonical JSON.
3. The pharmacy manager approves the proposal in the browser. Before executing, the Brain checks that the fingerprint the manager saw matches the stored one.
4. The Brain sends the draft PO to the ERP with `Idempotency-Key` set to the proposal UUID. A retry can never create a second order.
5. The ERP creates a **draft** PO, and the manager confirms it in the ERP.

### 4.6 Agentic and generative AI (LangGraph + Google Gemini)

| Feature | What it does |
|---|---|
| Chat agent (LangGraph) | Has read tools for sales history, forecasts, stock, the risk list and open POs. Its one write tool, `propose_purchase_order`, only creates a proposal, which then goes through the approval flow in 4.5. Works in **English and Arabic** |
| Morning briefing | Generated after the nightly run from that night's forecasts, risks, anomalies and recommendations. Written in **English and Arabic** |
| "Why" explanations | Explains a risk level or a recommendation in plain words. Example: "1.7 days of cover vs a 5-day lead time, so order 110" |

- **Grounding rule (D-18):** every number comes from Brain code or ERP data, never from the LLM. The LLM may only phrase numbers that code has already computed.
- **Offline mode (D-17):** if Gemini can't be reached, the chat shows "Assistant offline" and explanations fall back to templates. Forecasting, risk, recommendations and rule-built proposals keep working. The morning briefing isn't available while Gemini is unreachable; its place shows "Assistant offline".
- **LLM:** Google Gemini through `google-genai`. The model ID is configurable; the default is `gemini-3.5-flash-lite`, the fastest model in the live checks.

### 4.7 Default parameters

From the main plan. Configurable, not hardcoded.

| Area | Parameter | Value |
|---|---|---|
| Anomaly | z-score threshold | 4 |
| Anomaly | Minimum history before anomaly checks | 28 days |
| Order | `review_period` | 0 days |
| Order | `safety_stock` | ceil(1.65 × daily std dev × √lead_time); if std dev is unavailable, 1 day of mean demand |
| Order | `pack_multiple` when unknown | 1 |
| Order | Order quantity when raw ≤ 0 | 0 (no order) |
| Forecast | Horizon | 14 days |
| Forecast | Backtest window | 4 weeks |
| Forecast | Minimum history before LightGBM is considered | 8 weeks (otherwise seasonal-naive) |
| Forecast | LightGBM must beat seasonal-naive backtest WAPE by | 0.05 |
| Forecast | Low/high range | Quantile, 80% coverage |
| Forecast | Degradation factor (live WAPE vs backtest WAPE) | 1.5 |

---

## 5. Frontend (React)

One app with these screens:

- **ERP:** products, suppliers, inventory, sales (Simulate Sales and Upload CSV), purchase orders, login.
- **Brain:** risk list and insights, forecasts, morning briefing, chat agent, proposal approval.

---

## 6. Tech stack (decided)

| Part | Choice |
|---|---|
| ERP backend | Python, FastAPI |
| Brain backend | Python, FastAPI (`brain-api`, `brain-worker`) |
| Databases | PostgreSQL: one container, two databases (`erp_db`, `brain_db`) |
| Forecasting | Seasonal-naive baseline, LightGBM |
| Agent | LangGraph |
| LLM | Google Gemini (configurable model ID, default `gemini-3.5-flash-lite`) |
| Main libraries | SQLAlchemy 2.1 + Alembic, Pydantic, PyJWT (Ed25519), APScheduler, LightGBM 4.7, LangGraph 1.2, google-genai 2.34; React 19, Ant Design 6, Recharts 3, Vite |
| Tests | pytest with testcontainers (real PostgreSQL), Vitest |
| Frontend | React |
| Running it | Docker Compose on one machine |

---

## 7. Out of scope for this version

These are cut from the main plan:

- **The SaaS platform and multi-tenancy:**
  - no `tenant_id`
  - no tenant registry
  - no per-tenant credentials
  - no row-level security
  - no cross-tenant isolation tests
  - no tenant provisioning
- **Multi-branch and organization-level inventory (D-49):** there is one location.
- **Multiple user roles:** there is one pharmacy manager role.
- **A full POS sales screen.**
- **The nightly 7-day reconcile and complete/gap day tracking.**
- **Proposal expiry:** the 24-hour TTL is gone.
- **Audit log and LLM usage log.**
- **Pipeline status endpoint and the stale-data banner.**
- **Supplier message drafts.**
- **RAG.**
- **Redis, ERP events and the event consumer** (already out of the main MVP, D-23).

---

## 8. Decisions made in the spec and plan

These were open when the project was scoped. They were settled during the specification and planning of each feature:

| Question | Decision |
|---|---|
| When is a business day `closed`? | Automatically at 00:00 Africa/Cairo, when the next day starts. Upload CSV accepts rows for today only |
| Synthetic dataset | 20 products, their suppliers and 90 closed days of sales, from a fixed random seed |
| CSV columns | A header row of exactly `business_date`, `product_id`, `units_sold`, `units_returned` |
| Manager login | The ERP issues a signed Ed25519 bearer token (audience `bizbrain`). `brain-api` verifies it with the ERP's public key, so one sign-in serves both |
| Brain service credential | A signed service token the ERP issues once with a command. Scopes `canonical:read` and `canonical:po:create_draft`, audience `bizbrain-canonical`, valid 90 days |
| LightGBM features | One global "direct" multi-horizon model: product, weekday, horizon, last week's same weekday, 4-week weekday mean, 7-day mean, 28-day std dev and level, with the target scaled per product |
| Anomaly severity | Only a spike with z ≥ 4 is "high" and raises risk one level. A drop with z ≤ −4 is recorded and shown but never changes risk |
| Database roles (D-45) | `brain-worker` owns the Brain's tables; `brain-api` has its own login that reads the result tables and may write only proposals and kept "Why?" texts |
| Live proposals (D-30) | At most one live proposal (awaiting approval or uncertain) per product, enforced by the database |
| After a failed execution (D-43) | "Failed" is final. The manager creates a new proposal, with a new UUID and a fresh approval |
| ERP timeout on a draft PO | One attempt, then "uncertain" with Send again. Every retry is the manager's choice and reuses the same idempotency key |
| Chat history | Not stored. A conversation lives only in the open page |
| Libraries | Section 6 |

## 9. Known limits

- **Possible stale totals:** without the nightly reconcile, a sales total the timestamp watermark misses stays stale until that row changes again (main plan, section 4.6).
- **Hidden demand:** forecasts learn recorded sales, so stock-outs hide real demand (D-35).
- **No yearly seasonality:** 90 days of history can't capture it.
- **Synthetic results:** every result comes from synthetic data.
- The grounding guard checks that every number in an answer comes from the data, not that it carries the right label; data cards show the labeled figures.

---

## 10. Evaluation and tests

**Assistant evaluation.** `brain-worker eval-assistant` asks the assistant 10 fixed questions (5 English, 5 Arabic) against the live data and checks each answer automatically: every number grounded in tool results, the reply in the question's language, the right tools called, no unexpected side effects, and the expected products and figures present.

Measured on 29 November 2026 with `gemini-3.5-flash-lite` (both halves on the same night, merged into one report): **7 of 10 passed, 10 of 10 grounded**, 1.7 s median per question. Every answer kept to the data; the three failures left out a figure their check asks for: the days of cover and order in a follow-up (A03), the quantity in a proposal reply (A08) and the supplier in "Should I order P003?" (E07).

The report also counts tokens from Gemini's own usage figures: 21 model calls and 50,156 tokens for the 10 questions, an average of **5,016 tokens per question** (4,740 input, 276 output, including thinking).

**Automated tests.** The ERP, the Brain and the frontend have their own suites: **311 ERP tests, 587 Brain tests and 76 frontend tests**, all passing. The Brain's suite runs with no network and no Gemini key, using a scripted stand-in model, so it also tests offline mode and the grounding guard.

---

## 11. Future work

- **Token use:** the evaluation already counts tokens (about 5,000 per question, mostly input). Next: log them for every live chat turn, then cut them with smaller tool results, a shorter product list in the prompt, context caching and fewer tool rounds.
- **More LLM providers:** one adapter interface for Gemini, OpenAI, Anthropic and OpenAI-compatible hosts such as Groq, with only models that pass the evaluation set offered.
- **What this DEPI version cut** (section 7): multi-tenancy, the nightly reconcile, proposal expiry, the audit and LLM usage logs, and stored chat history.

## License

MIT. See [LICENSE](LICENSE).
