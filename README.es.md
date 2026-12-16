# Lidl Plus MCP & Automated Watcher

[English](README.md) | **Español**

[![PyPI version](https://img.shields.io/pypi/v/lidl-plus-mcp.svg)](https://pypi.org/project/lidl-plus-mcp/)
[![CI](https://github.com/advicas-lab/lidl-plus-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/advicas-lab/lidl-plus-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

https://github.com/user-attachments/assets/16b7588b-4d03-4020-9dd9-020427c90ba3

Servidor **Model Context Protocol (MCP)** modular para **Lidl Plus** escrito en Python, diseñado con arquitectura desacoplada para funcionar en tres modos según lo que necesites:

1. **Modo MCP Local (2 minutos, 0 configuraciones en la nube):** conecta tus tickets, productos habituales, folleto semanal y cupones de Lidl Plus directamente a **Claude Desktop**, **Cursor**, **T3 Code** o cualquier cliente MCP mediante transporte `stdio` y almacenamiento **SQLite** local.
2. **Self-Hosting con Docker Compose:** levanta el servidor HTTP protegido con Bearer token y persistencia SQLite en tu NAS, Raspberry Pi o servidor local con un solo comando.
3. **Suite Completa Serverless en Google Cloud (0,00 €/mes):** despliegue 24/7 en **Cloud Run + Firestore + Cloud Scheduler** que revisa tus compras automáticamente, cruza ofertas y cupones con **Gemini (`gemini-3.5-flash-lite`)**, **activa automáticamente los cupones coincidentes** y añade un **bot interactivo de Telegram**.

> **Aviso legal (Disclaimer):** Este es un proyecto independiente de código abierto sin afiliación, patrocinio ni relación oficial con Lidl Stiftung & Co. KG. Utiliza la librería comunitaria no oficial [`lidlplus-api`](https://pypi.org/project/lidlplus-api/) y está pensado exclusivamente para uso personal bajo responsabilidad de cada usuario.

---

## Modos de uso disponibles

| Modo | Instalación | Dependencias externas | Almacenamiento | Caso de uso ideal |
| :--- | :--- | :--- | :--- | :--- |
| **1. MCP Local (`stdio`)** | `uvx lidl-plus-mcp` o `pip install .` | Solo `LIDL_REFRESH_TOKEN` y `LIDL_STORE_ID` | SQLite local (`~/.lidl-mcp/lidl.db`) | Consultar tickets, ofertas y activar cupones desde Claude Desktop, Cursor o T3 Code |
| **2. Self-Hosting (`Docker`)** | `docker compose up -d` | Las anteriores + `MCP_BEARER_TOKEN` | SQLite en volumen Docker (`/data/lidl.db`) | Conectar clientes MCP remotos, n8n o Home Assistant en servidor propio |
| **3. Suite 24/7 (GCP + Telegram)** | `Dockerfile` (`pip install ".[all]"`) | Google Cloud (capa gratuita) + Gemini + Telegram | Firestore | Alertas automáticas semanales, auto-activación de cupones y chat en Telegram desde el móvil |

---

## Herramientas MCP expuestas

* `sync_receipts(max_pages=2)` — Descarga los tickets recientes de Lidl Plus e indexa frecuencia y último precio unitario.
* `list_frequent_products(min_purchases=2)` — Lista los productos habituales ordenados por número de compras.
* `list_weekly_offers()` — Obtiene las ofertas vigentes del folleto en la tienda configurada (`LIDL_STORE_ID`).
* `list_coupons()` — Lista todos los cupones disponibles en tu cuenta con su estado `is_activated`.
* `activate_coupon(coupon_id)` — Activa un cupón concreto en tu cuenta de Lidl Plus mediante su ID.
* `find_matching_offers(min_purchases=None)` — Cruza tus habituales contra el folleto y los cupones. Con `GEMINI_API_KEY` combina cruce exacto por código de artículo (`productIds`) y análisis semántico para cupones y nombres truncados de ticket; sin clave de Gemini ejecuta el cruce exacto sin requerir API externa.
* `get_spending_summary(year_month=None)` — Devuelve el gasto total en Lidl, ticket medio y desglose mensual (filtrable por `YYYY-MM` o `YYYY`).
* `get_price_history(product_query, limit=10)` — Consulta el histórico de precios unitarios, mínimo, máximo y porcentaje de variación de cualquier producto.

---

## Inicio rápido: Modo 1 (Solo MCP en local con SQLite)

### 1. Obtener tu `LIDL_REFRESH_TOKEN` y `LIDL_STORE_ID`

```bash
pip install "lidlplus-api[auth]"
lidl-plus auth
```

*(Si no instalas el extra `[auth]` de Playwright, verás el aviso informativo `Playwright not found...`; es normal cuando ya dispones de tu token).*

### 2. Configurar en tu cliente MCP (`stdio`)

#### Opción A: Sin clonar el repositorio usando `uvx` (recomendado tras publicación en PyPI)

```json
{
  "mcpServers": {
    "lidl-plus": {
      "command": "uvx",
      "args": ["lidl-plus-mcp", "--transport", "stdio"],
      "env": {
        "LIDL_REFRESH_TOKEN": "tu_refresh_token_de_lidl_plus",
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

#### Opción B: Instalación local desde el código fuente

```bash
git clone [https://github.com/advicas-lab/lidl-plus-mcp.git](https://github.com/advicas-lab/lidl-plus-mcp.git)
cd lidl-plus-mcp
python3 -m venv .venv
source .venv/bin/activate   # En Windows: .venv\Scripts\activate
pip install .
```

Y apunta `"command"` al ejecutable `/ruta/absoluta/a/lidl-plus-mcp/.venv/bin/lidl-mcp`.

> **Consejo:** Si quieres activar también el cruce semántico dentro de `find_matching_offers`, instala con `pip install ".[ai]"` (o `uvx --from "lidl-plus-mcp[ai]" lidl-mcp`) y añade `"GEMINI_API_KEY"` en `env`.

---

## Modo 2: Self-Hosting con Docker Compose (NAS / VPS / Raspberry Pi)

1. Copia el archivo de ejemplo y rellena al menos `LIDL_REFRESH_TOKEN`, `LIDL_STORE_ID` y `MCP_BEARER_TOKEN` (`openssl rand -hex 32`):
   ```bash
   cp .env.example .env
   ```
2. Levanta el contenedor con volumen persistente para SQLite:
   ```bash
   docker compose up -d --build
   ```
3. Verifica que está operativo:
   ```bash
   curl http://localhost:8080/health
   # {"status":"ok"}
   ```

El endpoint MCP quedará disponible en `http://localhost:8080/mcp` protegido con `Authorization: Bearer <MCP_BEARER_TOKEN>`, y podrás disparar revisiones manuales contra `POST http://localhost:8080/cron/check-offers`.

---

## Modo 3: Despliegue completo 24/7 en Google Cloud (0,00 €/mes) + Bot de Telegram

Esta arquitectura mantiene toda la ejecución dentro de los límites **Always Free** de Google Cloud:

* **Cloud Run (`europe-southwest1`):** escala a `0` instancias en reposo, `512 MiB`, `1 vCPU`, `--cpu-throttling`.
* **Firestore (`europe-southwest1`):** modo nativo en capa gratuita (`1 GiB`, 50.000 lecturas/día).
* **Cloud Scheduler (`europe-west1`):** ejecución automática lunes y jueves a las `08:30` (`Europe/Madrid`).
* **Secret Manager:** 1 único secreto JSON (`lidl-app-config`) con 1 versión activa.
* **Artifact Registry + Cloud Storage:** políticas en `deploy/gcp/` para conservar solo **1 imagen** y purgar los `.zip` de build a los **7 días**.

### 1. Habilitar APIs y crear Firestore

```bash
export PROJECT_ID="<TU_PROJECT_ID>"
export REGION="europe-southwest1"
export SCHEDULER_REGION="europe-west1"

gcloud config set project "$PROJECT_ID"

gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  firestore.googleapis.com \
  secretmanager.googleapis.com \
  cloudscheduler.googleapis.com

gcloud firestore databases create \
  --location="$REGION" \
  --type=firestore-native
```

### 2. Guardar configuración en Secret Manager

Copia `secrets.example.json` a `/tmp/secrets.json`, rellena tus valores reales y súbelo:

```bash
gcloud secrets create lidl-app-config --replication-policy="automatic"
gcloud secrets versions add lidl-app-config --data-file=/tmp/secrets.json
rm -f /tmp/secrets.json

PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')

gcloud secrets add-iam-policy-binding lidl-app-config \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
```

### 3. Desplegar en Cloud Run

```bash
gcloud run deploy lidl-mcp-watcher \
  --source . \
  --region="$REGION" \
  --memory=512Mi \
  --cpu=1 \
  --timeout=180 \
  --min-instances=0 \
  --max-instances=1 \
  --cpu-throttling \
  --allow-unauthenticated \
  --set-secrets="APP_CONFIG=lidl-app-config:latest"

export SERVICE_URL=$(gcloud run services describe lidl-mcp-watcher \
  --region="$REGION" \
  --format='value(status.url)')
```

### 4. Programar el cron, registrar el bot y activar limpieza automática

```bash
gcloud scheduler jobs create http lidl-ofertas-semanales \
  --location="$SCHEDULER_REGION" \
  --schedule="30 8 * * 1,4" \
  --time-zone="Europe/Madrid" \
  --uri="${SERVICE_URL}/cron/check-offers" \
  --http-method=POST \
  --attempt-deadline=180s \
  --headers="Authorization=Bearer <TU_MCP_BEARER_TOKEN>"

curl -sS -X POST \
  "${SERVICE_URL}/telegram/setup-webhook?webhook_url=${SERVICE_URL}/telegram/webhook" \
  -H "Authorization: Bearer <TU_MCP_BEARER_TOKEN>"

gcloud artifacts repositories set-cleanup-policies cloud-run-source-deploy \
  --location="$REGION" \
  --policy=deploy/gcp/ar_cleanup.json \
  --no-dry-run

gcloud storage buckets update "gs://run-sources-${PROJECT_ID}-${REGION}" \
  --lifecycle-file=deploy/gcp/gcs_lifecycle.json
```

---

## Comandos del Bot de Telegram

El bot responde únicamente al `TELEGRAM_CHAT_ID` autorizado:

* `/ofertas` — Cruza tus productos habituales contra el folleto y cupones vigentes hoy.
* `/cupones` — Muestra todos tus cupones disponibles (`✅` activos / `⬜` pendientes).
* `/habituales` — Lista tus 25 productos más comprados con su último precio pagado.
* `/gasto [YYYY-MM]` — Muestra el gasto total, el ticket medio y el desglose mensual.
* `/revisar` — Sincroniza tickets nuevos, auto-activa cupones coincidentes y envía alertas nuevas.
* `/ayuda` — Muestra ejemplos de uso.
* **Texto libre:** puedes preguntarle cosas como *«¿Está en oferta la pasta o la bebida de avena?»* o *«Actívame el cupón de mozzarella»*; Gemini invocará las herramientas reales de tu cuenta antes de contestar.

---

## Soporte LLM agnóstico (Gemini, OpenAI, Ollama, OpenRouter)

El cruce semántico (`find_matching_offers`) y el asistente interactivo de Telegram soportan varios proveedores mediante `LLM_PROVIDER`:

* **`auto` (por defecto):** usa Gemini si defines `GEMINI_API_KEY`, o un endpoint compatible con OpenAI si defines `LLM_API_KEY` / `LLM_BASE_URL`. Sin ninguno configurado, degrada al cruce exacto por código de artículo.
* **`ollama` (100 % local, sin dependencias extra):** configura `LLM_PROVIDER=ollama` y `LLM_MODEL=qwen2.5:7b` (opcionalmente `LLM_BASE_URL=http://localhost:11434/v1`).
* **`openai` (OpenAI, OpenRouter, Groq, LM Studio, vLLM):** configura `LLM_PROVIDER=openai`, `LLM_API_KEY=...`, `LLM_MODEL=gpt-4o-mini` (y `LLM_BASE_URL` si usas otro proveedor).
* **`gemini`:** instala con `pip install ".[ai]"` y define `GEMINI_API_KEY`.

---

## Licencia

Distribuido bajo licencia **MIT**. Consulta el archivo [`LICENSE`](LICENSE) para más detalles.
