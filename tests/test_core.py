from pathlib import Path
import sqlite3

from lidl_mcp.config import get_settings
from lidl_mcp.core.lidl_client import _HtmlReceiptParser, _extract_total_amount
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
        total_amount=32.40,
    )
    # Un ticket ya procesado no debe volver a sumarse
    db.save_ticket_items(
        "T-001",
        "2026-11-10",
        [{"art_id": "5706571", "name": "PASTA", "unit_price": 0.75}],
        total_amount=32.40,
    )
    db.save_ticket_items(
        "T-002",
        "2026-12-01",
        [{"art_id": "5706571", "name": "PASTA", "unit_price": 0.90}],
        total_amount=18.60,
    )

    assert db.get_processed_ticket_ids() == {"T-001", "T-002"}

    habituales = db.get_frequent_products(min_purchases=2)
    assert len(habituales) == 1
    assert habituales[0]["art_id"] == "5706571"
    assert habituales[0]["count"] == 2
    assert habituales[0]["last_price"] == 0.90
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


def test_spending_summary_and_price_history(tmp_path: Path) -> None:
    db = SQLiteStorage(str(tmp_path / "analytics.db"))

    db.save_ticket_items(
        "T-1",
        "2026-11-05",
        [{"art_id": "100", "name": "CHAMPIÑON LAMINADO", "unit_price": 1.00}],
        total_amount=40.00,
    )
    db.save_ticket_items(
        "T-2",
        "2026-12-02",
        [{"art_id": "100", "name": "CHAMPIÑON LAMINADO", "unit_price": 1.25}],
        total_amount=20.00,
    )
    db.save_ticket_items(
        "T-3",
        "2026-12-12",
        [{"art_id": "200", "name": "PAN", "unit_price": 0.99}],
        total_amount=30.00,
    )

    all_summary = db.get_spending_summary()
    assert all_summary["tickets_count"] == 3
    assert all_summary["total_spent"] == 90.0
    assert all_summary["average_ticket"] == 30.0
    assert len(all_summary["by_month"]) == 2
    assert all_summary["by_month"][0] == {
        "month": "2026-12",
        "tickets_count": 2,
        "total_spent": 50.0,
    }

    dec_summary = db.get_spending_summary("2026-12")
    assert dec_summary["tickets_count"] == 2
    assert dec_summary["total_spent"] == 50.0
    assert dec_summary["average_ticket"] == 25.0

    # Búsqueda sin tildes ni mayúsculas
    hist = db.get_price_history("champinon")
    assert len(hist) == 1
    assert hist[0]["min_price"] == 1.0
    assert hist[0]["max_price"] == 1.25
    assert hist[0]["price_change_pct"] == 25.0
    assert len(hist[0]["history"]) == 2


def test_sqlite_migration_from_v010_schema(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            """
            CREATE TABLE tickets_procesados (
                ticket_id TEXT PRIMARY KEY,
                ticket_date TEXT,
                items_count INTEGER NOT NULL DEFAULT 0,
                processed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO tickets_procesados VALUES ('OLD-1', '2026-10-01', 5, '2026-10-01T10:00:00Z')"
        )

    db = SQLiteStorage(str(db_file))
    db.save_ticket_items(
        "NEW-1",
        "2026-12-10",
        [{"art_id": "1", "name": "AVENA", "unit_price": 1.15}],
        total_amount=15.50,
    )
    summary = db.get_spending_summary()
    assert summary["tickets_count"] == 2
    assert summary["tickets_with_amount"] == 1
    assert summary["tickets_without_amount"] == 1
    assert summary["total_spent"] == 15.50


def test_extract_total_amount() -> None:
    assert _extract_total_amount({"totalAmount": 24.75}, {}) == 24.75
    assert _extract_total_amount({}, {"totalAmount": "19,90 €"}) == 19.90
    assert (
        _extract_total_amount({"htmlPrintedReceipt": "<span>TOTAL   42,15 EUR</span>"}, {})
        == 42.15
    )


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
            "product_ids": ["80615"],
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

    combined = match_offers(habituales, offers, coupons)
    assert len(combined) == 1
    assert combined[0]["offer_id"] == "off-1"
    get_settings.cache_clear()
