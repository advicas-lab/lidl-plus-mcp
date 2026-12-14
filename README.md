# Lidl Plus MCP & Automated Watcher

[![CI](https://github.com/advicas-lab/lidl-plus-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/advicas-lab/lidl-plus-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Servidor **Model Context Protocol (MCP)** modular para **Lidl Plus** escrito en Python, diseñado con arquitectura desacoplada para funcionar en dos modos según lo que necesites:

1. **Modo MCP Local (2 minutos, 0 configuraciones en la nube):** conecta tus tickets, productos habituales, folleto semanal y cupones de Lidl Plus directamente a **Claude Desktop**, **Cursor**, **T3 Code** o cualquier cliente MCP mediante transporte `stdio` y almacenamiento **SQLite** local.
2. **Suite Completa Serverless en Google Cloud (0,00 €/mes):** despliegue 24/7 en **Cloud Run + Firestore + Cloud Scheduler** que revisa tus compras automáticamente, cruza ofertas y cupones con **Gemini (`gemini-3.5-flash-lite`)**, **activa automáticamente los cupones coincidentes** y añade un **bot interactivo de Telegram**.

> **Aviso legal (Disclaimer):** Este es un proyecto independiente de código abierto sin afiliación, patrocinio ni relación oficial con Lidl Stiftung & Co. KG. Utiliza la librería comunitaria no oficial [`lidlplus-api`](https://pypi.org/project/lidlplus-api/) y está pensado exclusivamente para uso personal bajo responsabilidad de cada usuario.

---

## Modos de uso disponibles

| Modo | Instalación | Dependencias externas | Almacenamiento | Caso de uso ideal |
| :--- | :--- | :--- | :--- | :--- |
| **1. MCP Local (`stdio`)** | `pip install .` | Solo `LIDL_REFRESH_TOKEN` y `LIDL_STORE_ID` | SQLite local (`~/.lidl-mcp/lidl.db`) | Consultar tickets, ofertas y activar cupones desde Claude Desktop, Cursor o T3 Code |
| **2. MCP Remoto (`HTTP`)** | `pip install ".[gcp]"` | Las anteriores + `MCP_BEARER_TOKEN` | SQLite o Firestore | Conectar clientes MCP remotos, n8n o Home Assistant |
| **3. Suite 24/7 (GCP + Telegram)** | `Dockerfile` (`pip install ".[all]"`) | Google Cloud (capa gratuita) + Gemini + Telegram | Firestore | Alertas automáticas semanales, auto-activación de cupones y chat en Telegram desde el móvil |

---

## Estructura del proyecto

```text
lidl-plus-mcp/
├── pyproject.toml                 # Empaquetado modular con extras [ai], [gcp], [telegram], [all]
├── Dockerfile                     # Imagen lista para Google Cloud Run
├── .env.example                   # Plantilla de variables para entorno local
├── secrets.example.json           # Plantilla de secreto unificado para GCP Secret Manager
├── deploy/gcp/
│   ├── ar_cleanup.json            # Política de limpieza de Artifact Registry (keepCount: 1)
│   └── gcs_lifecycle.json         # Borrado automático de fuentes de build a los 7 días
└── src/lidl_mcp/
    ├── config.py                  # Configuración progresiva (env o JSON APP_CONFIG)
    ├── core/
    │   ├── lidl_client.py         # Cliente Lidl Plus: tickets HTML/JSON, folleto, cupones y activación
    │   └── matcher.py             # Cruce exacto por productIds + cruce semántico opcional con Gemini
    ├── storage/
    │   ├── base.py                # Contrato común (Protocol)
    │   ├── sqlite.py              # Backend por defecto en local (sqlite3 stdlib)
    │   ├── firestore.py           # Backend serverless para Google Cloud Firestore
    │   └── factory.py             # Selección dinámica según STORAGE_BACKEND
    ├── mcp/
    │   ├── server.py              # Definición de FastMCP y las 6 herramientas MCP
    │   └── cli.py                 # Punto de entrada CLI (stdio / streamable-http)
    ├── integrations/
    │   ├── notifier.py            # Alertas HTML de novedades y fallos de token en Telegram
    │   └── telegram_bot.py        # Webhook seguro, comandos / y asistente con function calling
    └── web/
        └── app.py                 # API FastAPI: BearerAuth, /cron/check-offers, /telegram/* y /mcp
```

---

## Herramientas MCP expuestas

El servidor registra 6 herramientas estándar compatibles con cualquier cliente MCP:

* `sync_receipts(max_pages=2)` — Descarga los tickets recientes de Lidl Plus e indexa frecuencia y último precio unitario.
* `list_frequent_products(min_purchases=2)` — Lista los productos habituales ordenados por número de compras.
* `list_weekly_offers()` — Obtiene las ofertas vigentes del folleto en la tienda configurada (`LIDL_STORE_ID`).
* `list_coupons()` — Lista todos los cupones disponibles en tu cuenta con su estado `is_activated`.
* `activate_coupon(coupon_id)` — Activa un cupón concreto en tu cuenta de Lidl Plus mediante su ID.
* `find_matching_offers(min_purchases=None)` — Cruza tus habituales contra el folleto y los cupones. Si `GEMINI_API_KEY` está configurada, combina coincidencia exacta por código de artículo (`productIds`) con análisis semántico para cupones y nombres truncados de ticket; si no hay clave de Gemini, ejecuta el cruce exacto sin requerir API externa.

---

## Inicio rápido: Modo 1 (Solo MCP en local con SQLite)

### 1. Obtener tu `LIDL_REFRESH_TOKEN` y `LIDL_STORE_ID`

Necesitas un *refresh token* de tu cuenta de Lidl Plus y el identificador de tu tienda habitual (por ejemplo `ES3002`, visible en los detalles de tienda dentro de la app o en los metadatos de tus tickets):

```bash
pip install "lidlplus-api[auth]"
lidl-plus auth
```

*(Si no instalas el extra `[auth]` de Playwright, verás el aviso informativo `Playwright not found...`; es normal cuando ya dispones de tu token).*

### 2. Instalar el servidor MCP

```bash
git clone [https://github.com/advicas-lab/lidl-plus-mcp.git](https://github.com/advicas-lab/lidl-plus-mcp.git)
cd lidl-plus-mcp

python3 -m venv .venv
source .venv/bin/activate   # En Windows: .venv\Scripts\activate
pip install .
```

### 3. Configurar en tu cliente MCP (`stdio`)

Añade el servidor a la configuración MCP de **Claude Desktop**, **Cursor** o **T3 Code** apuntando al ejecutable `lidl-mcp` de tu entorno virtual:

```json
{
  "mcpServers": {
    "lidl-plus": {
      "command": "/ruta/absoluta/a/lidl-plus-mcp/.venv/bin/lidl-mcp",
      "args": ["--transport", "stdio"],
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

> **Consejo:** Si quieres activar también el cruce semántico dentro de `find_matching_offers`, añade `"GEMINI_API_KEY": "tu_clave"` en `env` e instala con `pip install ".[ai]"`. Si no la pones, el propio LLM de tu cliente MCP (Claude, GPT, etc.) puede llamar directamente a `list_frequent_products`, `list_weekly_offers` y `list_coupons` y razonar sobre ellos.

---

## Modo 2: Servidor MCP remoto por HTTP

Si deseas exponer el servidor por red (por ejemplo para **T3 Code remoto**, **n8n** o **Docker**), puedes arrancarlo directamente con transporte *Streamable HTTP*:

```bash
export LIDL_REFRESH_TOKEN="tu_refresh_token"
export LIDL_STORE_ID="ES0000"

lidl-mcp --transport streamable-http --host 0.0.0.0 --port 8000 --allow-all-hosts
```

El endpoint MCP quedará disponible en `http://localhost:8000/mcp`. Si prefieres protección por cabecera `Authorization: Bearer <TOKEN>`, arranca la aplicación web completa con Uvicorn:

```bash
export MCP_BEARER_TOKEN="$(openssl rand -hex 32)"
uvicorn lidl_mcp.web.app:app --host 0.0.0.0 --port 8000
```

---

## Modo 3: Despliegue completo 24/7 en Google Cloud (0,00 €/mes) + Bot de Telegram

Esta arquitectura mantiene toda la ejecución dentro de los límites **Always Free** de Google Cloud:

* **Cloud Run (`europe-southwest1`):** escala a `0` instancias en reposo, `512 MiB`, `1 vCPU`, `--cpu-throttling`.
* **Firestore (`europe-southwest1`):** modo nativo en capa gratuita (`1 GiB`, 50.000 lecturas/día).
* **Cloud Scheduler (`europe-west1`):** ejecución automática lunes y jueves a las `08:30` (`Europe/Madrid`).
* **Secret Manager:** 1 único secreto JSON (`lidl-app-config`) con 1 versión activa.
* **Artifact Registry + Cloud Storage:** políticas incluidas en `deploy/gcp/` para conservar solo **1 imagen** y purgar los `.zip` de build a los **7 días**.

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

Copia `secrets.example.json` a `/tmp/secrets.json`, rellena tus valores reales (`LIDL_REFRESH_TOKEN`, `LIDL_STORE_ID`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` y un `MCP_BEARER_TOKEN` generado con `openssl rand -hex 32`) y súbelo:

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

### 4. Programar el cron y registrar el bot de Telegram

```bash
# 1. Tarea programada lunes y jueves a las 08:30 (hora de Madrid)
gcloud scheduler jobs create http lidl-ofertas-semanales \
  --location="$SCHEDULER_REGION" \
  --schedule="30 8 * * 1,4" \
  --time-zone="Europe/Madrid" \
  --uri="${SERVICE_URL}/cron/check-offers" \
  --http-method=POST \
  --attempt-deadline=180s \
  --headers="Authorization=Bearer <TU_MCP_BEARER_TOKEN>"

# 2. Webhook interactivo y menú de comandos en Telegram
curl -sS -X POST \
  "${SERVICE_URL}/telegram/setup-webhook?webhook_url=${SERVICE_URL}/telegram/webhook" \
  -H "Authorization: Bearer <TU_MCP_BEARER_TOKEN>"
```

### 5. Activar limpieza automática (coste 0,00 €)

```bash
gcloud artifacts repositories set-cleanup-policies cloud-run-source-deploy \
  --location="$REGION" \
  --policy=deploy/gcp/ar_cleanup.json \
  --no-dry-run

gcloud storage buckets update "gs://run-sources-${PROJECT_ID}-${REGION}" \
  --lifecycle-file=deploy/gcp/gcs_lifecycle.json
```

---

## Comandos del Bot de Telegram

Una vez registrado el webhook, el bot responde únicamente a tu `TELEGRAM_CHAT_ID`:

* `/ofertas` — Cruza tus productos habituales contra el folleto y cupones vigentes hoy.
* `/cupones` — Muestra todos tus cupones disponibles (`✅` activos / `⬜` pendientes).
* `/habituales` — Lista tus 25 productos más comprados con su último precio pagado.
* `/revisar` — Sincroniza tickets nuevos, auto-activa cupones coincidentes y envía alertas nuevas.
* `/ayuda` — Muestra ejemplos de uso.
* **Texto libre:** puedes preguntarle cosas como *«¿Está en oferta la pasta o la bebida de avena?»* o *«Actívame el cupón de mozzarella»*; Gemini invocará las herramientas reales de tu cuenta antes de contestar.

---

## Licencia

Distribuido bajo licencia **MIT**. Consulta el archivo [`LICENSE`](LICENSE) para más detalles.
