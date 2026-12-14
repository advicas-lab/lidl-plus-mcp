from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from lidl_mcp.storage.base import (
    aggregate_spending,
    compute_price_stats,
    make_doc_id,
    normalize_name,
    strip_accents,
)


class FirestoreStorage:
    """Backend serverless en Google Cloud Firestore (compatible con capa gratuita)."""

    def __init__(self) -> None:
        self._db: firestore.Client | None = None

    @property
    def db(self) -> firestore.Client:
        if self._db is None:
            self._db = firestore.Client()
        return self._db

    def get_processed_ticket_ids(self) -> set[str]:
        return {
            doc.id
            for doc in self.db.collection("tickets_procesados").select([]).stream()
        }

    def save_ticket_items(
        self,
        ticket_id: str,
        ticket_date: str,
        items: list[dict[str, Any]],
        total_amount: float | None = None,
    ) -> None:
        batch = self.db.batch()
        now_iso = datetime.now(timezone.utc).isoformat()
        seen_date = (ticket_date or now_iso)[:10]

        ticket_payload: dict[str, Any] = {
            "ticket_date": ticket_date,
            "items_count": len(items),
            "processed_at": now_iso,
        }
        if total_amount is not None:
            ticket_payload["total_amount"] = round(float(total_amount), 2)

        ticket_ref = self.db.collection("tickets_procesados").document(str(ticket_id))
        batch.set(ticket_ref, ticket_payload)

        for item in items:
            raw_name = str(item.get("name") or "").strip()
            norm = normalize_name(raw_name)
            art_id = str(item.get("art_id") or "").strip()
            if not norm:
                continue

            key_seed = f"art:{art_id}" if art_id else f"name:{norm}"
            doc_id = make_doc_id(key_seed)
            prod_ref = self.db.collection("habituales").document(doc_id)

            payload: dict[str, Any] = {
                "art_id": art_id,
                "raw_name": raw_name,
                "normalized_name": norm,
                "count": firestore.Increment(1),
                "last_seen": ticket_date or now_iso,
                "updated_at": now_iso,
            }
            if item.get("unit_price") is not None:
                price_val = round(float(item["unit_price"]), 2)
                payload["last_price"] = price_val
                payload["price_history"] = firestore.ArrayUnion(
                    [{"date": seen_date, "price": price_val}]
                )

            batch.set(prod_ref, payload, merge=True)

        batch.commit()

    def get_frequent_products(
        self,
        min_purchases: int = 2,
        limit: int = 150,
    ) -> list[dict[str, Any]]:
        query = (
            self.db.collection("habituales")
            .where(filter=FieldFilter("count", ">=", min_purchases))
            .order_by("count", direction=firestore.Query.DESCENDING)
            .limit(limit)
        )
        results: list[dict[str, Any]] = []
        for doc in query.stream():
            data = doc.to_dict() or {}
            results.append(
                {
                    "art_id": data.get("art_id", ""),
                    "name": data.get("raw_name"),
                    "count": data.get("count", 0),
                    "last_price": data.get("last_price"),
                    "last_seen": data.get("last_seen"),
                }
            )
        return results

    def get_spending_summary(self, year_month: str | None = None) -> dict[str, Any]:
        prefix = (year_month or "").strip()
        col = self.db.collection("tickets_procesados")
        if prefix:
            query = col.where(
                filter=FieldFilter("ticket_date", ">=", prefix)
            ).where(
                filter=FieldFilter("ticket_date", "<=", f"{prefix}\uf8ff")
            )
            docs = query.stream()
        else:
            docs = col.stream()

        tickets: list[dict[str, Any]] = []
        for doc in docs:
            data = doc.to_dict() or {}
            tickets.append(
                {
                    "ticket_id": doc.id,
                    "ticket_date": data.get("ticket_date", ""),
                    "total_amount": data.get("total_amount"),
                }
            )
        return aggregate_spending(tickets, year_month=prefix or None)

    def get_price_history(
        self,
        product_query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        needle = strip_accents(product_query)
        if not needle:
            return []

        matches: list[dict[str, Any]] = []
        for doc in self.db.collection("habituales").stream():
            data = doc.to_dict() or {}
            raw_name = str(data.get("raw_name") or "")
            art_id = str(data.get("art_id") or "")
            if needle not in strip_accents(raw_name) and needle != strip_accents(art_id):
                continue

            history = data.get("price_history") or []
            if not history and data.get("last_price") is not None:
                history = [
                    {
                        "date": str(data.get("last_seen") or "")[:10],
                        "price": data["last_price"],
                    }
                ]

            stats = compute_price_stats(history)
            matches.append(
                {
                    "art_id": art_id,
                    "name": raw_name,
                    "count": data.get("count", 0),
                    **stats,
                }
            )

        matches.sort(key=lambda x: (-int(x.get("count", 0)), str(x.get("name", ""))))
        return matches[: int(limit)]

    def filter_unnotified(self, matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
        pending: list[dict[str, Any]] = []
        for m in matches:
            dedup_key = make_doc_id(f"{m['source']}|{m['offer_id']}|{m['valid_until']}")
            if not self.db.collection("notificaciones").document(dedup_key).get().exists:
                m["_dedup_key"] = dedup_key
                pending.append(m)
        return pending

    def mark_as_notified(self, matches: list[dict[str, Any]]) -> None:
        if not matches:
            return
        batch = self.db.batch()
        now_iso = datetime.now(timezone.utc).isoformat()
        for m in matches:
            dedup_key = m.get("_dedup_key") or make_doc_id(
                f"{m['source']}|{m['offer_id']}|{m['valid_until']}"
            )
            ref = self.db.collection("notificaciones").document(dedup_key)
            batch.set(
                ref,
                {
                    "offer_id": m["offer_id"],
                    "source": m["source"],
                    "offer_title": m["offer_title"],
                    "habitual_ticket_name": m["habitual_ticket_name"],
                    "valid_until": m["valid_until"],
                    "notified_at": now_iso,
                },
            )
        batch.commit()
