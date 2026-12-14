import json
import logging
import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, Field

from lidl_mcp.config import get_settings

logger = logging.getLogger(__name__)

_IGNORED_COUPON_TERMS = (
    "cupon online",
    "gastos de envio",
    "envio gratis",
    "compra min",
    "a partir de",
    "online coupon",
    "free shipping",
    "min. purchase",
)


class OfferMatch(BaseModel):
    offer_id: str = Field(description="ID exacto de la oferta o del cupón")
    source: Literal["oferta", "cupon"]
    habitual_ticket_name: str = Field(
        description="Nombre exacto del producto en el ticket habitual"
    )
    offer_title: str = Field(description="Título comercial en el folleto o cupón")
    usual_price: float | None = Field(
        default=None, description="Último precio pagado en EUR si consta"
    )
    offer_price: str = Field(description="Precio o descuento anunciado")
    estimated_savings: str = Field(description="Ahorro estimado o porcentaje")
    valid_until: str = Field(description="Fecha límite YYYY-MM-DD si existe")
    confidence: Literal["alta", "media"]
    reason: str = Field(description="Motivo breve de la coincidencia")


class MatchReport(BaseModel):
    matches: list[OfferMatch] = Field(default_factory=list)


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _filter_product_coupons(coupons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for c in coupons:
        haystack = _norm(f"{c.get('title', '')} {c.get('discount', '')}")
        if any(term in haystack for term in _IGNORED_COUPON_TERMS):
            continue
        filtered.append(
            {
                "id": c.get("id", ""),
                "title": c.get("title", ""),
                "brand": c.get("brand", ""),
                "discount": c.get("discount", ""),
                "valid_until": c.get("valid_until", ""),
            }
        )
    return filtered


def _find_exact_id_matches(
    habituales: list[dict[str, Any]],
    offers: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[str]]:
    by_art_id: dict[str, dict[str, Any]] = {}
    for h in habituales:
        aid = str(h.get("art_id") or "").strip()
        if aid:
            by_art_id[aid] = h
            by_art_id[aid.lstrip("0")] = h

    exact_matches: list[dict[str, Any]] = []
    matched_offer_ids: set[str] = set()

    for o in offers:
        for pid in o.get("product_ids", []):
            hit = by_art_id.get(pid) or by_art_id.get(pid.lstrip("0"))
            if not hit:
                continue

            usual_price = hit.get("last_price")
            offer_num = o.get("price_numeric")
            if (
                usual_price is not None
                and offer_num is not None
                and usual_price > offer_num
            ):
                diff = usual_price - offer_num
                pct = round((diff / usual_price) * 100)
                savings = f"-{diff:.2f} € (-{pct}%)"
            else:
                savings = o.get("discount") or "Oferta directa"

            exact_matches.append(
                {
                    "offer_id": o["id"],
                    "source": "oferta",
                    "habitual_ticket_name": hit["name"],
                    "offer_title": o["title"],
                    "usual_price": usual_price,
                    "offer_price": o["price"],
                    "estimated_savings": savings,
                    "valid_until": o.get("valid_until", ""),
                    "confidence": "alta",
                    "reason": f"Coincidencia exacta por código de artículo Lidl ({pid})",
                }
            )
            matched_offer_ids.add(o["id"])
            break

    return exact_matches, matched_offer_ids


def match_offers(
    habituales: list[dict[str, Any]],
    offers: list[dict[str, Any]],
    coupons: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Cruza habituales contra ofertas (exacto + semántico opcional con Gemini)."""
    if not habituales or (not offers and not coupons):
        return []

    # 1. Cruce exacto por productIds (100% fiable, 0 tokens, sin dependencias IA)
    exact_matches, matched_offer_ids = _find_exact_id_matches(habituales, offers)
    remaining_offers = [o for o in offers if o["id"] not in matched_offer_ids]
    product_coupons = _filter_product_coupons(coupons)

    if not remaining_offers and not product_coupons:
        return exact_matches

    # 2. Degradación elegante si no hay GEMINI_API_KEY o extra [ai] instalado
    settings = get_settings()
    if not settings.gemini_api_key:
        logger.info("GEMINI_API_KEY no configurada; devolviendo solo coincidencias exactas.")
        return exact_matches

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        logger.warning(
            'google-genai no instalado (pip install ".[ai]"); devolviendo solo coincidencias exactas.'
        )
        return exact_matches

    client = genai.Client(api_key=settings.gemini_api_key)

    compact_habituales = [
        {"name": h["name"], "count": h["count"], "last_price": h.get("last_price")}
        for h in habituales
    ]
    compact_offers = [
        {
            "id": o["id"],
            "title": o["title"],
            "brand": o["brand"],
            "price": o["price"],
            "old_price": o["old_price"],
            "valid_until": o["valid_until"],
        }
        for o in remaining_offers[:200]
    ]

    prompt = f"""
Eres un asistente de compras para Lidl ({settings.lidl_country}).
Debes revisar DOS listas de promociones y cruzarlas contra los PRODUCTOS HABITUALES extraídos de los tickets del usuario:
1) OFERTAS DE FOLLETO -> devolver con source="oferta".
2) CUPONES DE PRODUCTO -> devolver con source="cupon" (usa el campo "discount" del cupón para rellenar "offer_price" y "estimated_savings").

Reglas:
1. Los tickets de Lidl suelen usar nombres truncados o genéricos (por ejemplo en España: "PASTA", "ARROZ", "QUESO", "PAN", "BEB AVENA S/AZ 1L", "COPOS AVENA GRUESOS").
2. Si un producto habitual tiene nombre genérico en el ticket (ej. "PASTA") y una oferta o cupón es una variedad estándar de ese mismo producto (ej. "Pasta tiburón", "Macarrones", "Mozzarella rallada" frente a "MOZZARELLA", "Champiñón laminado" frente a "CHAMPIÑON"), SÍ debes incluirlo con confidence="media".
3. Mantén el rigor frente a productos realmente distintos o incompatibles: leche de vaca NO coincide con bebida de avena; yogur azucarado NO coincide con griego natural; fideos asiáticos wok NO coinciden con pasta básica si ya existe un producto más específico; snacks o bollería NO coinciden con básicos de despensa.
4. Revisa con especial atención TODOS los elementos de CUPONES DE PRODUCTO, ya que los cupones no tienen código de barras y dependen completamente de este cruce.
5. Copia exactamente el "id" de la oferta o cupón y el "name" del producto habitual. Si no hay coincidencias, devuelve una lista vacía.

PRODUCTOS HABITUALES:
{json.dumps(compact_habituales, ensure_ascii=False)}

OFERTAS DE FOLLETO:
{json.dumps(compact_offers, ensure_ascii=False)}

CUPONES DE PRODUCTO:
{json.dumps(product_coupons, ensure_ascii=False)}
"""

    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=MatchReport,
        ),
    )

    report = MatchReport.model_validate_json(response.text)
    semantic_matches = [m.model_dump() for m in report.matches]

    return exact_matches + semantic_matches
