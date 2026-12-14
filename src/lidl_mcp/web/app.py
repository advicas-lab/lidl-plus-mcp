import asyncio
import contextlib
import hmac
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from starlette.responses import JSONResponse

from lidl_mcp.config import get_settings
from lidl_mcp.core.lidl_client import (
    activate_lidl_coupon,
    get_compact_coupons,
    get_compact_offers,
    sync_new_receipts,
)
from lidl_mcp.core.matcher import match_offers
from lidl_mcp.integrations.notifier import send_telegram_alert, send_telegram_error
from lidl_mcp.integrations.telegram_bot import (
    get_webhook_secret,
    handle_telegram_update,
    register_telegram_webhook,
)
from lidl_mcp.mcp.server import create_mcp_server
from lidl_mcp.storage.factory import get_storage

logger = logging.getLogger(__name__)

mcp = create_mcp_server(
    host="0.0.0.0",
    stateless_http=True,
    disable_dns_rebinding=True,
)


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Lidl Plus MCP & Watcher", lifespan=lifespan)


class BearerAuthMiddleware:
    """Protege /mcp, /cron/* y /telegram/setup-webhook con MCP_BEARER_TOKEN."""

    def __init__(self, asgi_app: Any) -> None:
        self.app = asgi_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] not in (
            "/health",
            "/telegram/webhook",
        ):
            expected = get_settings().mcp_bearer_token
            if not expected:
                resp = JSONResponse(
                    {"detail": "MCP_BEARER_TOKEN no está configurado en el servidor"},
                    status_code=503,
                )
                await resp(scope, receive, send)
                return

            headers = dict(scope.get("headers") or [])
            auth = headers.get(b"authorization", b"").decode("latin-1")
            expected_header = f"Bearer {expected}"
            if not hmac.compare_digest(auth, expected_header):
                resp = JSONResponse({"detail": "Unauthorized"}, status_code=401)
                await resp(scope, receive, send)
                return

        await self.app(scope, receive, send)


app.add_middleware(BearerAuthMiddleware)


def _auto_activate_coupons(
    matches: list[dict[str, Any]],
    coupons: list[dict[str, Any]],
) -> int:
    coupons_by_id = {str(c.get("id") or ""): c for c in coupons if c.get("id")}
    activated_count = 0

    for m in matches:
        if m.get("source") != "cupon":
            continue
        cid = str(m.get("offer_id") or "").strip()
        info = coupons_by_id.get(cid)
        if not info:
            m["_activation_status"] = "failed"
            continue

        if info.get("is_activated"):
            m["_activation_status"] = "already_active"
            continue

        try:
            activate_lidl_coupon(cid)
            m["_activation_status"] = "activated"
            activated_count += 1
        except Exception:
            logger.exception("No se pudo auto-activar el cupón %s", cid)
            m["_activation_status"] = "failed"

    return activated_count


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/cron/check-offers")
async def check_offers_cron(test_error: bool = False) -> dict[str, Any]:
    settings = get_settings()
    storage = get_storage()
    step = "inicio"

    try:
        if test_error:
            step = "prueba simulada de autenticación Lidl Plus"
            raise RuntimeError("401 Unauthorized: simulated invalid_grant on LIDL_REFRESH_TOKEN")

        step = "sincronizar tickets nuevos de Lidl Plus"
        sync_stats = await asyncio.to_thread(sync_new_receipts)

        step = "cargar productos habituales"
        habituales = await asyncio.to_thread(
            storage.get_frequent_products, settings.min_purchases
        )

        step = "obtener ofertas del folleto"
        offers = await asyncio.to_thread(get_compact_offers)

        step = "obtener cupones de Lidl Plus"
        coupons = await asyncio.to_thread(get_compact_coupons)

        step = "cruzar habituales contra ofertas y cupones"
        all_matches = await asyncio.to_thread(match_offers, habituales, offers, coupons)

        # Auto-activar sobre all_matches ANTES de deduplicar notificaciones
        step = "auto-activar cupones coincidentes"
        coupons_activated = await asyncio.to_thread(
            _auto_activate_coupons, all_matches, coupons
        )

        step = "filtrar notificaciones ya enviadas"
        new_matches = await asyncio.to_thread(storage.filter_unnotified, all_matches)

        if new_matches and settings.telegram_bot_token and settings.telegram_chat_id:
            step = "enviar alerta por Telegram"
            await asyncio.to_thread(send_telegram_alert, new_matches)

            step = "registrar notificaciones enviadas"
            await asyncio.to_thread(storage.mark_as_notified, new_matches)

        return {
            "sync": sync_stats,
            "habituales_checked": len(habituales),
            "offers_checked": len(offers),
            "coupons_checked": len(coupons),
            "matches_found": len(all_matches),
            "coupons_activated": coupons_activated,
            "new_alerts_sent": len(new_matches),
        }
    except Exception as exc:
        logger.exception("Fallo en /cron/check-offers (%s)", step)
        if settings.telegram_bot_token and settings.telegram_chat_id:
            try:
                await asyncio.to_thread(send_telegram_error, step, exc)
            except Exception:
                logger.exception("No se pudo enviar la alerta de error por Telegram")
        raise HTTPException(status_code=500, detail=f"{step}: {exc}") from exc


@app.post("/telegram/setup-webhook")
async def setup_telegram_webhook(webhook_url: str) -> dict[str, Any]:
    return await register_telegram_webhook(webhook_url)


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request) -> dict[str, str]:
    provided = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not hmac.compare_digest(provided, get_webhook_secret()):
        raise HTTPException(status_code=403, detail="Invalid Telegram secret token")
    update = await request.json()
    return await handle_telegram_update(update, check_offers_cron)


app.mount("/", mcp.streamable_http_app())
