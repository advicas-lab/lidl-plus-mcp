from pathlib import Path

from lidl_mcp.config import get_settings
from lidl_mcp.core.lidl_client import _HtmlReceiptParser
from lidl_mcp.core.matcher import (
    _filter_product_coupons,
    _find_exact_id_matches,
    match_offers,
)
from lidl_mcp.storage.sqlite import SQLiteStorage


def test_sqlite_storage_lifecycle(tmp_path: Path) -> None:
    db = SQLiteStorage(str(tmp_path / "lidl.db"))

    db.save_ticket_items(
        "T-001",
        "2026-11-10",
        [
            {"art_id": "5706571", "name": "PASTA", "unit_price": 0.75},
            {"art_id": "0080615", "name": "AGUACATE", "unit_price": 4.89},
        ],
    )
    # Un ticket ya procesado no debe volver a sumarse
    db.save_ticket_items(
        "T-001",
        "2026-11-10",
        [{"art_id": "5706571", "name": "PASTA", "unit_price": 0.75}],
    )
    db.save_ticket_items(
        "T-002",
        "2026-12-01",
        [{"art_id": "5706571", "name": "PASTA", "unit_price": 0.79}],
    )

    assert db.get_processed_ticket_ids() == {"T-001", "T-002"}

    habituales = db.get_frequent_products(min_purchases=2)
    assert len(habituales) == 1
    assert habituales[0]["art_id"] == "5706571"
    assert habituales[0]["count"] == 2
    assert habituales[0]["last_price"] == 0.79
    assert habituales[0]["last_seen"] == "2026-12-01"

    matches = [
        {
            "offer_id": "offer-1",
            "source": "oferta",
            "offer_title": "Aguacate granel",
            "habitual_ticket_name": "AGUACATE",
            "valid_until": "2026-12-20",
        }
    ]
    assert len(db.filter_unnotified(matches)) == 1
    db.mark_as_notified(matches)
    assert db.filter_unnotified(matches) == []


def test_html_receipt_parser_deduplicates_bulk_lines() -> None:
    sample_html = """
    <div>
      <span class="article" data-art-id="0080615" data-art-description="AGUACATE" data-unit-price="4,89 €"></span>
      <span class="article" data-art-id="0080615" data-art-description="AGUACATE" data-unit-price="4,89 €"></span>
      <span class="article" data-art-id="5706571" data-art-description="PASTA" data-unit-price="0.75"></span>
    </div>
    """
    parser = _HtmlReceiptParser()
    parser.feed(sample_html)

    assert len(parser.items) == 2
    assert parser.items[0] == {"art_id": "0080615", "name": "AGUACATE", "unit_price": 4.89}
    assert parser.items[1] == {"art_id": "5706571", "name": "PASTA", "unit_price": 0.75}


def test_matcher_exact_id_and_coupon_filtering(monkeypatch) -> None:
    monkeypatch.setenv("LIDL_REFRESH_TOKEN", "dummy-token")
    monkeypatch.setenv("LIDL_STORE_ID", "ES0000")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("APP_CONFIG", raising=False)
    get_settings.cache_clear()

    habituales = [
        {"art_id": "0080615", "name": "AGUACATE", "count": 4, "last_price": 4.89}
    ]
    offers = [
        {
            "id": "off-1",
            "title": "Aguacate granel",
            "brand": "",
            "price": "3.79 € (-22%)",
            "price_numeric": 3.79,
            "old_price": "4.89 €",
            "discount": "-22%",
            "product_ids": ["80615"],  # Sin ceros a la izquierda
            "valid_until": "2026-12-20",
        }
    ]
    coupons = [
        {"id": "c1", "title": "Cupón Online", "brand": "", "discount": "-10€ - Compra min. 30€", "valid_until": "2026-12-31"},
        {"id": "c2", "title": "Pasta tiburón", "brand": "", "discount": "-15% - Descuento", "valid_until": "2026-12-20"},
    ]

    filtered = _filter_product_coupons(coupons)
    assert [c["id"] for c in filtered] == ["c2"]

    exact, matched_ids = _find_exact_id_matches(habituales, offers)
    assert matched_ids == {"off-1"}
    assert exact[0]["estimated_savings"] == "-1.10 € (-22%)"

    # Sin GEMINI_API_KEY debe degradar limpiamente y devolver solo las exactas
    combined = match_offers(habituales, offers, coupons)
    assert len(combined) == 1
    assert combined[0]["offer_id"] == "off-1"
    get_settings.cache_clear()
