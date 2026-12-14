from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from lidl_mcp.config import get_settings
from lidl_mcp.core.lidl_client import (
    activate_lidl_coupon,
    get_compact_coupons,
    get_compact_offers,
    sync_new_receipts,
)
from lidl_mcp.core.matcher import match_offers
from lidl_mcp.storage.factory import get_storage


def create_mcp_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    stateless_http: bool = False,
    disable_dns_rebinding: bool = False,
) -> FastMCP:
    transport_security = (
        TransportSecuritySettings(enable_dns_rebinding_protection=False)
        if disable_dns_rebinding
        else None
    )

    mcp = FastMCP(
        "lidl-plus",
        host=host,
        port=port,
        stateless_http=stateless_http,
        json_response=True,
        transport_security=transport_security,
    )

    @mcp.tool()
    def sync_receipts(max_pages: int = 2) -> dict[str, Any]:
        """Sincroniza los tickets nuevos de Lidl Plus (artículos, precios unitarios e importe total)."""
        return sync_new_receipts(max_pages=max_pages)

    @mcp.tool()
    def list_frequent_products(min_purchases: int = 2) -> list[dict[str, Any]]:
        """Lista los productos más comprados por el usuario con su contador y último precio pagado."""
        return get_storage().get_frequent_products(min_purchases=min_purchases)

    @mcp.tool()
    def list_weekly_offers() -> list[dict[str, Any]]:
        """Obtiene las ofertas vigentes del folleto en la tienda habitual configurada."""
        return get_compact_offers()

    @mcp.tool()
    def list_coupons() -> list[dict[str, Any]]:
        """Lista todos los cupones disponibles en Lidl Plus con su estado de activación."""
        return get_compact_coupons()

    @mcp.tool()
    def activate_coupon(coupon_id: str) -> dict[str, Any]:
        """Activa un cupón concreto en la cuenta de Lidl Plus usando su ID exacto."""
        return activate_lidl_coupon(coupon_id)

    @mcp.tool()
    def find_matching_offers(min_purchases: int | None = None) -> list[dict[str, Any]]:
        """Cruza los productos habituales contra las ofertas del folleto y los cupones vigentes."""
        settings = get_settings()
        threshold = min_purchases if min_purchases is not None else settings.min_purchases
        habituales = get_storage().get_frequent_products(min_purchases=threshold)
        offers = get_compact_offers()
        coupons = get_compact_coupons()
        return match_offers(habituales, offers, coupons)

    @mcp.tool()
    def get_spending_summary(year_month: str | None = None) -> dict[str, Any]:
        """Devuelve el resumen de gasto en Lidl (total, ticket medio y desglose mensual). Filtra opcionalmente por 'YYYY-MM' o 'YYYY'."""
        return get_storage().get_spending_summary(year_month=year_month)

    @mcp.tool()
    def get_price_history(product_query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Consulta el historial de precios, mínimo, máximo y variación porcentual de un producto por nombre parcial o código de artículo."""
        return get_storage().get_price_history(product_query=product_query, limit=limit)

    return mcp
