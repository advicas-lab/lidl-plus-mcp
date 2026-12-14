import html
from typing import Any

import httpx

from lidl_mcp.config import get_settings

_AUTH_ERROR_HINTS = (
    "401",
    "403",
    "unauthorized",
    "invalid_grant",
    "refresh_token",
    "token",
    "login",
    "auth",
)


def _post_telegram_html(text: str) -> None:
    bot_token, chat_id = get_settings().require_telegram()
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = httpx.post(url, json=payload, timeout=15.0)
    resp.raise_for_status()


def send_telegram_alert(matches: list[dict[str, Any]]) -> None:
    if not matches:
        return

    lines = [f"<b>🛒 Lidl Plus: {len(matches)} novedades en tus habituales</b>\n"]
    for m in matches:
        source = m.get("source")
        if source == "cupon":
            status = m.get("_activation_status")
            if status == "activated":
                tag = "Cupón ✅ Activado"
            elif status == "already_active":
                tag = "Cupón (ya activo)"
            else:
                tag = "Cupón ⚠️ Activar en app"
        else:
            tag = "Folleto"

        title = html.escape(str(m.get("offer_title") or ""))
        ticket = html.escape(str(m.get("habitual_ticket_name") or ""))
        offer_price = html.escape(str(m.get("offer_price") or ""))
        savings = html.escape(str(m.get("estimated_savings") or ""))
        valid = html.escape(str(m.get("valid_until") or "Consultar app"))
        usual = (
            f"{float(m['usual_price']):.2f} €"
            if m.get("usual_price") is not None
            else "N/D"
        )

        lines.append(
            f"• <b>[{tag}] {title}</b>\n"
            f"  Ticket: <code>{ticket}</code> (habitual: {usual})\n"
            f"  Oferta: <b>{offer_price}</b> | Ahorro: {savings}\n"
            f"  Válido hasta: {valid}\n"
        )

    _post_telegram_html("\n".join(lines))


def send_telegram_error(step: str, exc: Exception) -> None:
    detail = f"{type(exc).__name__}: {exc}"
    lower_detail = detail.lower()
    is_auth = any(hint in lower_detail for hint in _AUTH_ERROR_HINTS)

    hint_line = (
        "\n\n🔑 <i>Posible caducidad de <code>LIDL_REFRESH_TOKEN</code>. "
        "Renuévalo en Secret Manager o en tu archivo .env.</i>"
        if is_auth
        else ""
    )

    msg = (
        f"<b>⚠️ Error en Lidl Watcher</b>\n"
        f"<b>Paso:</b> {html.escape(step)}\n"
        f"<b>Detalle:</b> <code>{html.escape(detail[:600])}</code>"
        f"{hint_line}"
    )
    _post_telegram_html(msg)
