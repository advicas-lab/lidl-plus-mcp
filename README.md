# Lidl Plus MCP & Automated Watcher

**English** | [Español](README.es.md)

[![PyPI version](https://img.shields.io/pypi/v/lidl-plus-mcp.svg)](https://pypi.org/project/lidl-plus-mcp/)
[![CI](https://github.com/advicas-lab/lidl-plus-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/advicas-lab/lidl-plus-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

https://github.com/user-attachments/assets/16b7588b-4d03-4020-9dd9-020427c90ba3

A modular **Model Context Protocol (MCP)** server for **Lidl Plus** written in Python, designed with a decoupled architecture so you can run it in three different ways depending on your needs:

1. **Local MCP Server (2 minutes, zero cloud setup):** connect your Lidl Plus receipts, frequent purchases, weekly leaflet offers, and coupons directly to **Claude Desktop**, **Cursor**, **T3 Code**, or any MCP client over `stdio` backed by local **SQLite**.
2. **Self-Hosted via Docker Compose:** spin up a Bearer-authenticated Streamable HTTP MCP server + watcher with persistent SQLite storage on your own NAS, Raspberry Pi, or VPS.
3. **Full Serverless Suite on Google Cloud ($0/month):** 24/7 deployment on **Cloud Run + Firestore + Cloud Scheduler** that syncs receipts automatically, matches offers and coupons using exact **ID matching + optional LLM-agnostic matching (Gemini, OpenAI, Ollama, OpenRouter)**, **auto-activates matching coupons**, and includes an **interactive Telegram bot**.

> **Disclaimer:** This is an independent open-source project with no affiliation, endorsement, or official relationship with Lidl Stiftung & Co. KG. It relies on the unofficial community library [`lidlplus-api`](https://pypi.org/project/lidlplus-api/) and is intended strictly for personal use at your own discretion.

---

## Deployment Modes

| Mode | Setup | Required Credentials | Storage | Best For |
| :--- | :--- | :--- | :--- | :--- |
| **1. Local MCP (`stdio`)** | `uvx lidl-plus-mcp` or `pip install .` | `LIDL_REFRESH_TOKEN`, `LIDL_STORE_ID` | Local SQLite (`~/.lidl-mcp/lidl.db`) | Querying receipts, offers & activating coupons from Claude Desktop, Cursor, or T3 Code |
| **2. Self-Hosted (`Docker`)** | `docker compose up -d` | Above + `MCP_BEARER_TOKEN` | SQLite Docker volume (`/data/lidl.db`) | Remote MCP clients, n8n, or Home Assistant on your own server |
| **3. 24/7 Cloud Suite (GCP)** | `Dockerfile` (`pip install ".[all]"`) | GCP Always Free + Gemini + Telegram | Firestore | Automated weekly deal alerts, coupon auto-activation & mobile Telegram assistant |

---

## Project Structure

```text
lidl-plus-mcp/
├── pyproject.toml                 # Modular extras: [ai], [gcp], [telegram], [dev], [all]
├── Dockerfile                     # Production image for Cloud Run & self-hosting
├── docker-compose.yml             # One-command self-hosting with persistent SQLite
├── .env.example                   # Environment template for local & Docker modes
├── secrets.example.json           # Unified JSON secret template for GCP Secret Manager
├── deploy/gcp/
│   ├── ar_cleanup.json            # Artifact Registry policy (keepCount: 1)
│   └── gcs_lifecycle.json         # Delete Cloud Build source archives after 7 days
├── tests/                         # Offline unit tests (SQLite, receipt parser, matcher)
└── src/lidl_mcp/
    ├── config.py                  # Progressive Pydantic settings (env or APP_CONFIG JSON)
    ├── core/
    │   ├── lidl_client.py         # Lidl Plus client: HTML/JSON receipts, offers & coupons
    │   └── matcher.py             # Exact productIds matching + optional Gemini semantic pass
    ├── storage/
    │   ├── base.py                # Shared StorageBackend Protocol
    │   ├── sqlite.py              # Default zero-dependency local backend
    │   ├── firestore.py           # Lazy-loaded Google Cloud Firestore backend
    │   └── factory.py             # Selects sqlite or firestore via STORAGE_BACKEND
    ├── mcp/
    │   ├── server.py              # FastMCP server exposing the 6 Lidl Plus tools
    │   └── cli.py                 # CLI entrypoint (stdio / streamable-http)
    ├── integrations/
    │   ├── notifier.py            # Telegram HTML alerts for deals & token expiry warnings
    │   └── telegram_bot.py        # Secured webhook, / commands & tool-calling assistant
    └── web/
        └── app.py                 # FastAPI app: BearerAuth, /cron/check-offers, /telegram/* & /mcp
```

---

## Exposed MCP Tools

* `sync_receipts(max_pages=2)` — Fetches recent Lidl Plus receipts and indexes purchase frequency and last unit price.
* `list_frequent_products(min_purchases=2)` — Lists recurring grocery items ordered by purchase count.
* `list_weekly_offers()` — Retrieves active leaflet offers for the configured store (`LIDL_STORE_ID`).
* `list_coupons()` — Lists all available account coupons along with their `is_activated` status.
* `activate_coupon(coupon_id)` — Activates a specific coupon on your Lidl Plus account by ID.
* `find_matching_offers(min_purchases=None)` — Cross-references your frequent items against active offers and coupons. When `GEMINI_API_KEY` is configured, it combines exact Lidl article-code matching (`productIds`) with semantic matching for coupons and truncated receipt names; otherwise it gracefully degrades to exact ID matching with zero external LLM calls.
* `get_spending_summary(year_month=None)` — Returns total Lidl spending, average receipt amount, and monthly breakdown (optionally filtered by `YYYY-MM` or `YYYY`).
* `get_price_history(product_query, limit=10)` — Tracks historical unit prices, min/max, and percentage change for any product by partial name or article ID.

---

## Quick Start: Mode 1 (Local MCP with SQLite)

### 1. Get your `LIDL_REFRESH_TOKEN` and `LIDL_STORE_ID`

Generate a refresh token for your Lidl Plus account and note your regular store ID (e.g., `ES3002`, found in your store details or receipt metadata):

```bash
pip install "lidlplus-api[auth]"
lidl-plus auth
```

*(Note: if Playwright is not installed, `lidlplus-api` prints an informational `Playwright not found...` message on import; this is harmless once you already have your `LIDL_REFRESH_TOKEN`.)*

### 2. Add to your MCP Client (`stdio`)

#### Option A: Zero-install via `uvx` (recommended once published on PyPI)

Add this entry to **Claude Desktop**, **Cursor**, or **T3 Code**:

```json
{
  "mcpServers": {
    "lidl-plus": {
      "command": "uvx",
      "args": ["lidl-plus-mcp", "--transport", "stdio"],
      "env": {
        "LIDL_REFRESH_TOKEN": "your_lidl_plus_refresh_token",
        "LIDL_STORE_ID": "ES0000",
        "LIDL_LANGUAGE": "es",
        "LIDL_COUNTRY": "ES",
        "STORAGE_BACKEND": "sqlite",
        "SQLITE_PATH": "~/.lidl-mcp/lidl.db"
      }
    }
  }
}
```

#### Option B: Local install from source

```bash
git clone [https://github.com/advicas-lab/lidl-plus-mcp.git](https://github.com/advicas-lab/lidl-plus-mcp.git)
cd lidl-plus-mcp
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install .
```

Then set `"command"` to `/absolute/path/to/lidl-plus-mcp/.venv/bin/lidl-mcp`.

> **Tip:** To enable semantic matching inside `find_matching_offers`, install with `pip install ".[ai]"` (or `uvx --from "lidl-plus-mcp[ai]" lidl-mcp`) and add `"GEMINI_API_KEY"` to `env`. Without it, your MCP client's own LLM can directly inspect `list_frequent_products`, `list_weekly_offers`, and `list_coupons`.

---

## Mode 2: Self-Hosting with Docker Compose

1. Create your `.env` file and populate at least `LIDL_REFRESH_TOKEN`, `LIDL_STORE_ID`, and a strong `MCP_BEARER_TOKEN` (`openssl rand -hex 32`):
   ```bash
   cp .env.example .env
   ```
2. Start the container with persistent SQLite storage:
   ```bash
   docker compose up -d --build
   ```
3. Verify the health endpoint:
   ```bash
   curl http://localhost:8080/health
   # {"status":"ok"}
   ```

The Streamable HTTP MCP endpoint is served at `http://localhost:8080/mcp` (`Authorization: Bearer <MCP_BEARER_TOKEN>`), and automated checks can be triggered via `POST http://localhost:8080/cron/check-offers`.

---

## Mode 3: Full Serverless Suite on Google Cloud ($0/month) + Telegram Bot

Everything fits within Google Cloud's **Always Free** tier:

* **Cloud Run (`europe-southwest1`):** scales to `0`, `512 MiB`, `1 vCPU`, `--cpu-throttling`.
* **Firestore (`europe-southwest1`):** Native mode free tier (`1 GiB`, 50k reads/day).
* **Cloud Scheduler (`europe-west1`):** runs Mondays & Thursdays at `08:30` (`Europe/Madrid`).
* **Secret Manager:** single JSON secret (`lidl-app-config`), keeping only 1 active version.
* **Artifact Registry & Cloud Storage:** cleanup policies in `deploy/gcp/` keep only **1 image** and purge build `.zip` files after **7 days**.

```bash
export PROJECT_ID="<YOUR_PROJECT_ID>"
export REGION="europe-southwest1"
export SCHEDULER_REGION="europe-west1"

gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com firestore.googleapis.com \
  secretmanager.googleapis.com cloudscheduler.googleapis.com

gcloud firestore databases create --location="$REGION" --type=firestore-native

# Upload secrets.example.json filled with your values as /tmp/secrets.json
gcloud secrets create lidl-app-config --replication-policy="automatic"
gcloud secrets versions add lidl-app-config --data-file=/tmp/secrets.json
rm -f /tmp/secrets.json

PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
gcloud secrets add-iam-policy-binding lidl-app-config \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"

gcloud run deploy lidl-mcp-watcher \
  --source . --region="$REGION" \
  --memory=512Mi --cpu=1 --timeout=180 \
  --min-instances=0 --max-instances=1 --cpu-throttling \
  --allow-unauthenticated \
  --set-secrets="APP_CONFIG=lidl-app-config:latest"

export SERVICE_URL=$(gcloud run services describe lidl-mcp-watcher \
  --region="$REGION" --format='value(status.url)')

# Schedule twice-weekly checks & register Telegram bot webhook
gcloud scheduler jobs create http lidl-ofertas-semanales \
  --location="$SCHEDULER_REGION" --schedule="30 8 * * 1,4" \
  --time-zone="Europe/Madrid" --uri="${SERVICE_URL}/cron/check-offers" \
  --http-method=POST --attempt-deadline=180s \
  --headers="Authorization=Bearer <YOUR_MCP_BEARER_TOKEN>"

curl -sS -X POST \
  "${SERVICE_URL}/telegram/setup-webhook?webhook_url=${SERVICE_URL}/telegram/webhook" \
  -H "Authorization: Bearer <YOUR_MCP_BEARER_TOKEN>"

# Apply $0 storage cleanup policies
gcloud artifacts repositories set-cleanup-policies cloud-run-source-deploy \
  --location="$REGION" --policy=deploy/gcp/ar_cleanup.json --no-dry-run

gcloud storage buckets update "gs://run-sources-${PROJECT_ID}-${REGION}" \
  --lifecycle-file=deploy/gcp/gcs_lifecycle.json
```

### Telegram Bot Commands

Access is strictly restricted to your configured `TELEGRAM_CHAT_ID` and validated via `X-Telegram-Bot-Api-Secret-Token`:

* `/ofertas` — Matches your frequent products against active offers and coupons right now.
* `/cupones` — Lists all account coupons (`✅` active / `⬜` inactive).
* `/habituales` — Displays your top 25 most purchased items and last paid price.
* `/gasto [YYYY-MM]` — Shows total spending, average receipt, and monthly breakdown.
* `/revisar` — Syncs new receipts, auto-activates matching coupons, and sends new alerts.
* `/ayuda` — Displays usage help and natural-language examples (e.g., *"Activate the mozzarella coupon"* or *"How much did I last pay for cashews?"*).

---

### Agnostic LLM Support (Gemini, OpenAI, Ollama, OpenRouter)

Semantic offer matching (`find_matching_offers`) and the interactive Telegram assistant work with multiple providers via `LLM_PROVIDER`:

* **`auto` (default):** uses Gemini if `GEMINI_API_KEY` is set, or any OpenAI-compatible endpoint if `LLM_API_KEY` / `LLM_BASE_URL` is configured. If none is set, degrades gracefully to exact article-ID matching.
* **`ollama` (100% local, zero extra dependencies):** set `LLM_PROVIDER=ollama`, `LLM_MODEL=qwen2.5:7b` (and optional `LLM_BASE_URL=http://localhost:11434/v1`).
* **`openai` (OpenAI, OpenRouter, Groq, LM Studio, vLLM):** set `LLM_PROVIDER=openai`, `LLM_API_KEY=...`, `LLM_MODEL=gpt-4o-mini` (and optional `LLM_BASE_URL`).
* **`gemini`:** install `pip install ".[ai]"` and set `GEMINI_API_KEY`.

---

## Development & Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

## License

Released under the **MIT License**. See [`LICENSE`](LICENSE) for details.
