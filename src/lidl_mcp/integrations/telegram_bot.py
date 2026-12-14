import asyncio
from collections import deque
import hashlib
import html
import logging
import re
from typing import Any

import httpx

from lidl_mcp.config import get_settings
from lidl_mcp.core.lidl_client import (
    activate_lidl_coupon,
    get_compact_coupons,
    get_compact_offers,
    sync_new_receipts,
)
from lidl_mcp.core.llm import ToolSpec, chat_with_tools
from lidl_mcp.core.matcher import match_offers
from lidl_mcp.storage.factory import get_storage

logger = logging.getLogger(__name__)

_PROCESSED_UPDATES: deque[int] = deque(maxlen=100)

BOT_COMMANDS = [
    {"command": "ofertas", "description": "Ofertas y cupones en tus habituales hoy"},
    {"command": "cupones", "description": "Ver todos los cupones de tu cuenta"},
    {"command": "habituales", "description": "Top productos que más compras"},
    {"command": "gasto", "description": "Resumen de gasto en Lidl (ej. /gasto 2026-12)"},
    {"command": "revisar", "description": "Sincronizar tickets y auto-activar cupones"},
    {"command": "ayuda", "description": "Ver comandos y ejemplos de preguntas"},
]


def get_webhook_secret() -> str:
    token = get_settings().require_bearer_token()
    return hashlib.sha256(f"tg-webhook:{token}".encode("utf-8")).hexdigest()


def _markdown_to_telegram_html(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped, flags=re.DOTALL)
    return escaped


def _split_chunks(text: str, limit: int = 3800) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines(keepends=True):
        if size + len(line) > limit and current:
            chunks.append("".join(current))
            current = [line]
            size = len(line)
        else:
            current.append(line)
            size += len(line)
    if current:
        chunks.append("".join(current))
    return chunks


async def _send_chat_action(chat_id: str, action: str = "typing") -> None:
    bot_token, _ = get_settings().require_telegram()
    url = f"https://api.telegram.org/bot{bot_token}/sendChatAction"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(url, json={"chat_id": chat_id, "action": action})
    except Exception:
        pass


async def send_telegram_reply(chat_id: str, text: str, already_html: bool = False) -> None:
    bot_token, _ = get_settings().require_telegram()
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

    async with httpx.AsyncClient(timeout=15.0) as client:
        for chunk in _split_chunks(text):
            formatted = chunk if already_html else _markdown_to_telegram_html(chunk)
            payload = {
                "chat_id": chat_id,
                "text": formatted,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            resp = await client.post(url, json=payload)
            if resp.status_code == 400:
                fallback = {
                    "chat_id": chat_id,
                    "text": chunk,
                    "disable_web_page_preview": True,
                }
                resp = await client.post(url, json=fallback)
            resp.raise_for_status()


async def register_telegram_webhook(webhook_url: str) -> dict[str, Any]:
    bot_token, _ = get_settings().require_telegram()
    base = f"https://api.telegram.org/bot{bot_token}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        wh_resp = await client.post(
            f"{base}/setWebhook",
            json={
                "url": webhook_url,
                "secret_token": get_webhook_secret(),
                "allowed_updates": ["message"],
                "drop_pending_updates": True,
            },
        )
        wh_resp.raise_for_status()

        cmd_resp = await client.post(
            f"{base}/setMyCommands",
            json={"commands": BOT_COMMANDS},
        )
        cmd_resp.raise_for_status()

    return {
        "webhook": wh_resp.json(),
        "commands": cmd_resp.json(),
        "webhook_url": webhook_url,
    }


def _help_html() -> str:
    return (
        "<b>Asistente Lidl Plus</b>\n\n"
        "<b>Comandos rápidos:</b>\n"
        "• /ofertas — Coincidencias actuales en tus habituales\n"
        "• /cupones — Lista completa de tus cupones\n"
        "• /habituales — Top productos que más compras\n"
        "• /gasto [YYYY-MM] — Resumen de gasto y ticket medio\n"
        "• /revisar — Sincronizar tickets y auto-activar cupones\n\n"
        "<b>O escríbeme directamente, por ejemplo:</b>\n"
        "• <i>¿Está en oferta la bebida de avena o la pasta?</i>\n"
        "• <i>¿Cuánto he gastado en Lidl este mes?</i>\n"
        "• <i>¿Cómo ha evolucionado el precio del aguacate?</i>\n"
        "• <i>Actívame el cupón de mozzarella</i>"
    )


def _format_spending_html(year_month: str | None = None) -> str:
    summary = get_storage().get_spending_summary(year_month=year_month)
    if summary["tickets_count"] == 0:
        label = html.escape(year_month) if year_month else "el historial"
        return f"No hay tickets registrados para {label}."

    period = html.escape(summary["period"])
    avg = (
        f"{summary['average_ticket']:.2f} €"
        if summary["average_ticket"] is not None
        else "N/D"
    )
    lines = [
        f"<b>💶 Resumen de gasto Lidl ({period})</b>\n",
        f"• Total acumulado: <b>{summary['total_spent']:.2f} €</b>",
        f"• Tickets contabilizados: {summary['tickets_with_amount']} de {summary['tickets_count']}",
        f"• Ticket medio: <b>{avg}</b>",
    ]
    if summary["tickets_without_amount"] > 0:
        lines.append(
            f"<i>({summary['tickets_without_amount']} tickets antiguos sin importe guardado)</i>"
        )

    by_month = summary.get("by_month") or []
    if len(by_month) > 1:
        lines.append("\n<b>Desglose por mes:</b>")
        for m in by_month[:12]:
            lines.append(
                f"• <code>{html.escape(m['month'])}</code> — "
                f"<b>{m['total_spent']:.2f} €</b> ({m['tickets_count']} tickets)"
            )
    return "\n".join(lines)


def _format_habituales_html() -> str:
    settings = get_settings()
    items = get_storage().get_frequent_products(settings.min_purchases)
    if not items:
        return "Todavía no hay productos habituales guardados. Usa /revisar para sincronizar tickets."

    items_sorted = sorted(
        items, key=lambda x: (-int(x.get("count", 0)), str(x.get("name", "")))
    )
    lines = [f"<b>Top productos habituales ({len(items)} en total)</b>\n"]
    for item in items_sorted[:25]:
        name = html.escape(str(item.get("name", "")))
        count = item.get("count", 0)
        price = (
            f"{item['last_price']:.2f} €" if item.get("last_price") is not None else "N/D"
        )
        lines.append(f"• <code>{name}</code> — {count}x (último: {price})")
    return "\n".join(lines)


def _format_coupons_html() -> str:
    coupons = get_compact_coupons()
    if not coupons:
        return "No hay cupones disponibles en tu cuenta ahora mismo."

    lines = [f"<b>Cupones en Lidl Plus ({len(coupons)})</b>\n"]
    for c in coupons:
        icon = "✅" if c.get("is_activated") else "⬜"
        title = html.escape(str(c.get("title", "")))
        discount = html.escape(str(c.get("discount", "")))
        valid = html.escape(str(c.get("valid_until") or "Consultar app"))
        lines.append(f"{icon} <b>{title}</b>\n   {discount} | Hasta: {valid}")

    lines.append("\n<i>Pídeme por texto activar cualquiera, ej.: «activa el de calabaza».</i>")
    return "\n".join(lines)


def _format_current_matches_html() -> str:
    settings = get_settings()
    habituales = get_storage().get_frequent_products(settings.min_purchases)
    offers = get_compact_offers()
    coupons = get_compact_coupons()
    matches = match_offers(habituales, offers, coupons)

    if not matches:
        return "No se han encontrado ofertas ni cupones vigentes para tus productos habituales ahora mismo."

    coupons_by_id = {str(c.get("id") or ""): c for c in coupons if c.get("id")}
    lines = [f"<b>Ofertas vigentes en tus habituales ({len(matches)})</b>\n"]
    for m in matches:
        if m.get("source") == "cupon":
            info = coupons_by_id.get(str(m.get("offer_id") or ""))
            tag = (
                "Cupón ✅ Activo"
                if (info and info.get("is_activated"))
                else "Cupón ⬜ Sin activar"
            )
        else:
            tag = "Folleto"

        title = html.escape(str(m.get("offer_title", "")))
        ticket = html.escape(str(m.get("habitual_ticket_name", "")))
        price = html.escape(str(m.get("offer_price", "")))
        savings = html.escape(str(m.get("estimated_savings", "")))
        valid = html.escape(str(m.get("valid_until") or "Consultar app"))
        usual = f"{m['usual_price']:.2f} €" if m.get("usual_price") is not None else "N/D"

        lines.append(
            f"• <b>[{tag}] {title}</b>\n"
            f"  Ticket: <code>{ticket}</code> (habitual: {usual})\n"
            f"  Oferta: <b>{price}</b> | Ahorro: {savings}\n"
            f"  Válido hasta: {valid}\n"
        )
    return "\n".join(lines)


def _ask_llm_assistant(user_text: str) -> str:
    settings = get_settings()

    def consultar_habituales() -> list[dict[str, Any]]:
        """Devuelve el historial de productos comprados en Lidl con su frecuencia y último precio."""
        items = get_storage().get_frequent_products(1, limit=150)
        return [
            {
                "name": i.get("name"),
                "count": i.get("count"),
                "last_price": i.get("last_price"),
                "last_seen": i.get("last_seen"),
            }
            for i in items
        ]

    def consultar_ofertas_folleto() -> list[dict[str, Any]]:
        """Devuelve las ofertas vigentes del folleto en la tienda habitual de Lidl."""
        return [
            {
                "title": o.get("title"),
                "brand": o.get("brand"),
                "price": o.get("price"),
                "old_price": o.get("old_price"),
                "discount": o.get("discount"),
                "valid_until": o.get("valid_until"),
            }
            for o in get_compact_offers()[:150]
        ]

    def consultar_cupones() -> list[dict[str, Any]]:
        """Devuelve los cupones disponibles en Lidl Plus con su id, título, descuento y estado is_activated."""
        return [
            {
                "id": c.get("id"),
                "title": c.get("title"),
                "brand": c.get("brand"),
                "discount": c.get("discount"),
                "is_activated": c.get("is_activated"),
                "valid_until": c.get("valid_until"),
            }
            for c in get_compact_coupons()
        ]

    def activar_cupon(coupon_id: str) -> dict[str, Any]:
        """Activa en Lidl Plus un cupón concreto usando su ID exacto obtenido con consultar_cupones."""
        return activate_lidl_coupon(coupon_id)

    def buscar_ofertas_en_habituales() -> list[dict[str, Any]]:
        """Cruza automáticamente los productos habituales contra las ofertas y cupones actuales."""
        habituales = get_storage().get_frequent_products(settings.min_purchases)
        offers = get_compact_offers()
        coupons = get_compact_coupons()
        return match_offers(habituales, offers, coupons)

    def consultar_resumen_gasto(year_month: str | None = None) -> dict[str, Any]:
        """Devuelve el gasto total en Lidl, ticket medio y desglose mensual. Pasa 'YYYY-MM' para filtrar un mes concreto."""
        return get_storage().get_spending_summary(year_month=year_month)

    def consultar_historial_precios(product_query: str) -> list[dict[str, Any]]:
        """Consulta el histórico de precios, mínimo, máximo y porcentaje de subida/bajada de un producto."""
        return get_storage().get_price_history(product_query=product_query, limit=10)

    def sincronizar_tickets() -> dict[str, Any]:
        """Sincroniza los tickets nuevos de Lidl Plus en el almacenamiento."""
        return sync_new_receipts(2)

    empty_schema: dict[str, Any] = {"type": "object", "properties": {}}
    tools = [
        ToolSpec(
            name="consultar_habituales",
            description="Devuelve el historial de productos comprados en Lidl con su frecuencia y último precio.",
            parameters=empty_schema,
            handler=consultar_habituales,
        ),
        ToolSpec(
            name="consultar_ofertas_folleto",
            description="Devuelve las ofertas vigentes del folleto en la tienda habitual de Lidl.",
            parameters=empty_schema,
            handler=consultar_ofertas_folleto,
        ),
        ToolSpec(
            name="consultar_cupones",
            description="Devuelve los cupones disponibles en Lidl Plus con su id, título, descuento y estado is_activated.",
            parameters=empty_schema,
            handler=consultar_cupones,
        ),
        ToolSpec(
            name="activar_cupon",
            description="Activa en Lidl Plus un cupón concreto usando su ID exacto obtenido con consultar_cupones.",
            parameters={
                "type": "object",
                "properties": {
                    "coupon_id": {"type": "string", "description": "ID exacto del cupón"}
                },
                "required": ["coupon_id"],
            },
            handler=activar_cupon,
        ),
        ToolSpec(
            name="buscar_ofertas_en_habituales",
            description="Cruza automáticamente los productos habituales contra las ofertas y cupones actuales.",
            parameters=empty_schema,
            handler=buscar_ofertas_en_habituales,
        ),
        ToolSpec(
            name="consultar_resumen_gasto",
            description="Devuelve el gasto total en Lidl, ticket medio y desglose mensual.",
            parameters={
                "type": "object",
                "properties": {
                    "year_month": {
                        "type": "string",
                        "description": "Opcional: mes 'YYYY-MM' o año 'YYYY' para filtrar.",
                    }
                },
            },
            handler=consultar_resumen_gasto,
        ),
        ToolSpec(
            name="consultar_historial_precios",
            description="Consulta el histórico de precios, mínimo, máximo y porcentaje de subida/bajada de un producto.",
            parameters={
                "type": "object",
                "properties": {
                    "product_query": {
                        "type": "string",
                        "description": "Nombre parcial o código de artículo del producto.",
                    }
                },
                "required": ["product_query"],
            },
            handler=consultar_historial_precios,
        ),
        ToolSpec(
            name="sincronizar_tickets",
            description="Sincroniza los tickets nuevos de Lidl Plus en el almacenamiento.",
            parameters=empty_schema,
            handler=sincronizar_tickets,
        ),
    ]

    system_instruction = (
        f"Eres el asistente personal de Lidl Plus ({settings.lidl_country}) del usuario, respondiendo por Telegram. "
        "Usa siempre las herramientas disponibles para consultar datos reales antes de contestar; nunca inventes ofertas ni precios. "
        "Si el usuario pide activar uno o varios cupones, llama primero a consultar_cupones para obtener sus IDs exactos "
        "y después llama a activar_cupon para cada uno que no esté ya activado. "
        "Responde en español, de forma directa y concisa, usando viñetas simples y **negritas** (no uses tablas Markdown)."
    )

    return chat_with_tools(
        user_text=user_text,
        system_instruction=system_instruction,
        tools=tools,
        temperature=0.2,
        max_rounds=6,
    )


# Alias de retrocompatibilidad
_ask_gemini_assistant = _ask_llm_assistant


async def handle_telegram_update(update: dict[str, Any], run_cron_fn: Any) -> dict[str, str]:
    update_id = update.get("update_id")
    if isinstance(update_id, int):
        if update_id in _PROCESSED_UPDATES:
            return {"status": "duplicate_ignored"}
        _PROCESSED_UPDATES.append(update_id)

    message = update.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id") or "").strip()
    text = str(message.get("text") or "").strip()

    if not chat_id or not text:
        return {"status": "ignored"}

    _, allowed_chat_id = get_settings().require_telegram()
    if chat_id != str(allowed_chat_id).strip():
        logger.warning("Mensaje ignorado de chat no autorizado: %s", chat_id)
        return {"status": "forbidden_chat"}

    await _send_chat_action(chat_id, "typing")
    parts = text.split()
    cmd = parts[0].lower().split("@")[0]

    try:
        if cmd in ("/start", "/ayuda", "/help"):
            await send_telegram_reply(chat_id, _help_html(), already_html=True)
        elif cmd == "/habituales":
            reply = await asyncio.to_thread(_format_habituales_html)
            await send_telegram_reply(chat_id, reply, already_html=True)
        elif cmd == "/gasto":
            period = parts[1].strip() if len(parts) > 1 else None
            reply = await asyncio.to_thread(_format_spending_html, period)
            await send_telegram_reply(chat_id, reply, already_html=True)
        elif cmd == "/cupones":
            reply = await asyncio.to_thread(_format_coupons_html)
            await send_telegram_reply(chat_id, reply, already_html=True)
        elif cmd == "/ofertas":
            reply = await asyncio.to_thread(_format_current_matches_html)
            await send_telegram_reply(chat_id, reply, already_html=True)
        elif cmd == "/revisar":
            stats = await run_cron_fn()
            sync = stats.get("sync") or {}
            summary = (
                f"<b>✅ Revisión completada</b>\n"
                f"• Tickets nuevos: {sync.get('new_tickets_synced', 0)}\n"
                f"• Coincidencias totales: {stats.get('matches_found', 0)}\n"
                f"• Cupones activados ahora: {stats.get('coupons_activated', 0)}\n"
                f"• Avisos nuevos enviados: {stats.get('new_alerts_sent', 0)}"
            )
            await send_telegram_reply(chat_id, summary, already_html=True)
        else:
            reply = await asyncio.to_thread(_ask_llm_assistant, text)
            await send_telegram_reply(chat_id, reply, already_html=False)
    except Exception as exc:
        logger.exception("Error procesando mensaje de Telegram")
        if cmd != "/revisar":
            err_msg = (
                "<b>⚠️ Error atendiendo tu consulta</b>\n"
                f"<code>{html.escape(f'{type(exc).__name__}: {exc}'[:500])}</code>"
            )
            await send_telegram_reply(chat_id, err_msg, already_html=True)

    return {"status": "ok"}
