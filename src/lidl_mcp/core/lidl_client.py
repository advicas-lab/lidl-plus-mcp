from html.parser import HTMLParser
import re
from typing import Any

from lidlplus_api import LidlPlusApi

from lidl_mcp.config import get_settings
from lidl_mcp.storage.base import normalize_name
from lidl_mcp.storage.factory import get_storage


def _get_lidl_client() -> LidlPlusApi:
    settings = get_settings()
    return LidlPlusApi(
        language=settings.lidl_language,
        country=settings.lidl_country,
        refresh_token=settings.lidl_refresh_token,
    )


def _parse_price(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    text = str(value).replace("€", "").replace(",", ".").strip()
    try:
        return round(float(text), 2)
    except ValueError:
        return None


def _short_date(value: Any) -> str:
    text = str(value or "").strip()
    return text[:10] if len(text) >= 10 else text


def _extract_total_amount(
    detail: dict[str, Any],
    summary: dict[str, Any],
) -> float | None:
    for container in (detail, summary):
        if not isinstance(container, dict):
            continue
        for key in ("totalAmount", "total", "amount"):
            parsed = _parse_price(container.get(key))
            if parsed is not None:
                return parsed

    html_body = str((detail or {}).get("htmlPrintedReceipt") or "")
    if html_body:
        match = re.search(
            r"\bTOTAL\b[^0-9]{0,40}([0-9]+[.,][0-9]{2})",
            html_body,
            flags=re.IGNORECASE,
        )
        if match:
            return _parse_price(match.group(1))
    return None


class _HtmlReceiptParser(HTMLParser):
    """Extrae artículos únicos desde htmlPrintedReceipt en tickets de Lidl Plus."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, Any]] = []
        self._seen_keys: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "span":
            return
        attr_map = {k: (v or "") for k, v in attrs}
        classes = attr_map.get("class", "").split()
        if "article" not in classes:
            return

        desc = attr_map.get("data-art-description", "").strip()
        art_id = attr_map.get("data-art-id", "").strip()
        if not desc:
            return

        dedup_key = f"id:{art_id}" if art_id else f"name:{normalize_name(desc)}"
        if dedup_key in self._seen_keys:
            return
        self._seen_keys.add(dedup_key)

        unit_price = _parse_price(attr_map.get("data-unit-price"))
        self.items.append(
            {
                "art_id": art_id,
                "name": desc,
                "unit_price": unit_price,
            }
        )


def _parse_receipt_items(detail: dict[str, Any]) -> list[dict[str, Any]]:
    html_body = detail.get("htmlPrintedReceipt")
    if html_body:
        parser = _HtmlReceiptParser()
        parser.feed(html_body)
        if parser.items:
            return parser.items

    raw_items = detail.get("itemsLine") or detail.get("items") or []
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in raw_items:
        name = (line.get("name") or "").strip()
        if not name:
            continue
        key = normalize_name(name)
        if key in seen:
            continue
        seen.add(key)
        parsed.append(
            {
                "art_id": str(line.get("codeInput") or line.get("id") or "").strip(),
                "name": name,
                "unit_price": _parse_price(
                    line.get("currentUnitPrice") or line.get("originalAmount")
                ),
            }
        )
    return parsed


def _extract_receipt_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("tickets", "records", "items"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def sync_new_receipts(max_pages: int | None = None) -> dict[str, Any]:
    settings = get_settings()
    pages_limit = max_pages or settings.max_receipt_pages
    lidl = _get_lidl_client()
    storage = get_storage()
    processed_ids = storage.get_processed_ticket_ids()

    new_tickets = 0
    new_items = 0

    for page in range(1, pages_limit + 1):
        raw_page = lidl.receipts(only_favorite=False, pageNumber=page)
        records = _extract_receipt_list(raw_page)
        if not records:
            break

        unseen_in_page = 0
        for summary in records:
            ticket_id = str(summary.get("id", ""))
            if not ticket_id or ticket_id in processed_ids:
                continue

            unseen_in_page += 1
            detail = lidl.receipt(ticket_id)
            parsed_items = _parse_receipt_items(detail)
            ticket_date = _short_date(detail.get("date") or summary.get("date"))
            total_amount = _extract_total_amount(detail, summary)

            storage.save_ticket_items(
                ticket_id,
                ticket_date,
                parsed_items,
                total_amount=total_amount,
            )
            processed_ids.add(ticket_id)
            new_tickets += 1
            new_items += len(parsed_items)

        if unseen_in_page == 0:
            break

    return {
        "new_tickets_synced": new_tickets,
        "new_items_indexed": new_items,
    }


def get_compact_offers() -> list[dict[str, Any]]:
    settings = get_settings()
    lidl = _get_lidl_client()
    raw = lidl.offers(settings.lidl_store_id)
    offer_list = raw.get("offers", []) if isinstance(raw, dict) else (raw or [])

    unique: list[dict[str, Any]] = []
    seen: set[str] = set()

    for o in offer_list:
        if not isinstance(o, dict):
            continue
        oid = str(o.get("id") or "")
        title = str(o.get("title") or "").strip()
        if not title or (oid and oid in seen):
            continue
        if oid:
            seen.add(oid)

        pb = o.get("priceBox") or {}
        symbol = pb.get("priceSymbol") or "€"
        price_num = pb.get("largePartNumeric")
        old_num = pb.get("smallPartNumeric")
        discount_msg = str(pb.get("discountMessage") or "").strip()

        if price_num is not None:
            price_str = f"{float(price_num):.2f} {symbol}".strip()
        else:
            price_str = str(pb.get("largePartString") or discount_msg or "Ver app").strip()

        old_str = f"{float(old_num):.2f} {symbol}".strip() if old_num is not None else ""
        if discount_msg and discount_msg not in price_str:
            price_display = f"{price_str} ({discount_msg})"
        else:
            price_display = price_str

        unique.append(
            {
                "id": oid or title,
                "title": title,
                "brand": str(o.get("brand") or "").strip(),
                "price": price_display,
                "price_numeric": float(price_num) if price_num is not None else None,
                "old_price": old_str,
                "discount": discount_msg,
                "product_ids": [
                    str(pid).strip() for pid in (o.get("productIds") or []) if pid
                ],
                "valid_from": _short_date(o.get("startValidityDate")),
                "valid_until": _short_date(o.get("endValidityDate")),
            }
        )

    return unique


def get_compact_coupons() -> list[dict[str, Any]]:
    settings = get_settings()
    lidl = _get_lidl_client()
    raw = lidl.coupons(settings.lidl_store_id)
    sections = raw.get("sections", []) if isinstance(raw, dict) else []

    coupons: list[dict[str, Any]] = []
    seen: set[str] = set()

    for section in sections:
        promos = section.get("promotions") or section.get("coupons") or []
        for c in promos:
            if not isinstance(c, dict):
                continue
            avail = c.get("availability") or {}
            if avail.get("apologizeStatus") is True:
                continue

            cid = str(c.get("id") or "")
            if cid and cid in seen:
                continue
            if cid:
                seen.add(cid)

            disc = c.get("discount") or {}
            disc_parts = [
                str(disc.get("title") or "").strip(),
                str(disc.get("description") or "").strip(),
            ]
            disc_text = " - ".join([p for p in disc_parts if p]) or "Descuento Lidl Plus"

            validity = c.get("validity") or {}
            coupons.append(
                {
                    "id": cid,
                    "title": str(c.get("title") or "").strip(),
                    "brand": str(c.get("brand") or "").strip(),
                    "discount": disc_text,
                    "is_activated": bool(c.get("isActivated", False)),
                    "valid_until": _short_date(
                        validity.get("end") or c.get("endValidityDate")
                    ),
                }
            )

    return coupons


def activate_lidl_coupon(coupon_id: str) -> dict[str, Any]:
    lidl = _get_lidl_client()
    lidl.activate_coupon(coupon_id)
    return {"coupon_id": coupon_id, "status": "activated"}
