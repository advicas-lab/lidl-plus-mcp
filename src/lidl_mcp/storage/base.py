import hashlib
import re
from typing import Any, Protocol


def normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip().upper())


def make_doc_id(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


class StorageBackend(Protocol):
    """Contrato común para backends de persistencia (SQLite local o Firestore GCP)."""

    def get_processed_ticket_ids(self) -> set[str]:
        """Devuelve los IDs de tickets ya sincronizados."""
        ...

    def save_ticket_items(
        self,
        ticket_id: str,
        ticket_date: str,
        items: list[dict[str, Any]],
    ) -> None:
        """Guarda un ticket y actualiza el contador y último precio de sus productos."""
        ...

    def get_frequent_products(
        self,
        min_purchases: int = 2,
        limit: int = 150,
    ) -> list[dict[str, Any]]:
        """Devuelve productos comprados al menos min_purchases veces."""
        ...

    def filter_unnotified(self, matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Filtra las coincidencias que aún no han sido notificadas."""
        ...

    def mark_as_notified(self, matches: list[dict[str, Any]]) -> None:
        """Marca las coincidencias como notificadas para evitar duplicados."""
        ...
