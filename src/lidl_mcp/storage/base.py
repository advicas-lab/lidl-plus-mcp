import hashlib
import re
import unicodedata
from typing import Any, Protocol


def normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip().upper())


def strip_accents(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def make_doc_id(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


def aggregate_spending(
    tickets: list[dict[str, Any]],
    year_month: str | None = None,
) -> dict[str, Any]:
    prefix = (year_month or "").strip()
    filtered = [
        t for t in tickets
        if not prefix or str(t.get("ticket_date") or "").startswith(prefix)
    ]

    priced_amounts: list[float] = []
    by_month_map: dict[str, dict[str, Any]] = {}

    for t in filtered:
        t_date = str(t.get("ticket_date") or "")
        month = t_date[:7] if len(t_date) >= 7 else "unknown"
        bucket = by_month_map.setdefault(
            month, {"month": month, "tickets_count": 0, "total_spent": 0.0}
        )
        bucket["tickets_count"] += 1

        amount = t.get("total_amount")
        if amount is not None:
            val = float(amount)
            priced_amounts.append(val)
            bucket["total_spent"] = round(bucket["total_spent"] + val, 2)

    total_spent = round(sum(priced_amounts), 2)
    avg = round(total_spent / len(priced_amounts), 2) if priced_amounts else None
    by_month = sorted(by_month_map.values(), key=lambda x: x["month"], reverse=True)

    return {
        "period": prefix or "all",
        "tickets_count": len(filtered),
        "tickets_with_amount": len(priced_amounts),
        "tickets_without_amount": len(filtered) - len(priced_amounts),
        "total_spent": total_spent,
        "average_ticket": avg,
        "by_month": by_month,
    }


def compute_price_stats(history: list[dict[str, Any]]) -> dict[str, Any]:
    cleaned = [
        {"date": str(h.get("date") or "")[:10], "price": round(float(h["price"]), 2)}
        for h in history
        if h.get("price") is not None
    ]
    cleaned.sort(key=lambda x: x["date"])

    if not cleaned:
        return {
            "min_price": None,
            "max_price": None,
            "first_price": None,
            "last_price": None,
            "price_change_pct": None,
            "history": [],
        }

    prices = [entry["price"] for entry in cleaned]
    first_price = prices[0]
    last_price = prices[-1]
    if len(prices) >= 2 and first_price > 0:
        change_pct: float | None = round(((last_price - first_price) / first_price) * 100, 1)
    else:
        change_pct = None

    return {
        "min_price": min(prices),
        "max_price": max(prices),
        "first_price": first_price,
        "last_price": last_price,
        "price_change_pct": change_pct,
        "history": cleaned,
    }


class StorageBackend(Protocol):
    """Contrato común para backends de persistencia (SQLite local o Firestore GCP)."""

    def get_processed_ticket_ids(self) -> set[str]:
        ...

    def save_ticket_items(
        self,
        ticket_id: str,
        ticket_date: str,
        items: list[dict[str, Any]],
        total_amount: float | None = None,
    ) -> None:
        ...

    def get_frequent_products(
        self,
        min_purchases: int = 2,
        limit: int = 150,
    ) -> list[dict[str, Any]]:
        ...

    def get_spending_summary(
        self,
        year_month: str | None = None,
    ) -> dict[str, Any]:
        ...

    def get_price_history(
        self,
        product_query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        ...

    def filter_unnotified(self, matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ...

    def mark_as_notified(self, matches: list[dict[str, Any]]) -> None:
        ...
