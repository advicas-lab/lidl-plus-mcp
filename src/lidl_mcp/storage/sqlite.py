from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any

from lidl_mcp.storage.base import (
    aggregate_spending,
    compute_price_stats,
    make_doc_id,
    normalize_name,
    strip_accents,
)


class SQLiteStorage:
    """Backend local sin dependencias externas usando sqlite3 de la stdlib."""

    def __init__(self, db_path: str = "~/.lidl-mcp/lidl.db") -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tickets_procesados (
                    ticket_id TEXT PRIMARY KEY,
                    ticket_date TEXT,
                    items_count INTEGER NOT NULL DEFAULT 0,
                    total_amount REAL,
                    processed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS habituales (
                    doc_id TEXT PRIMARY KEY,
                    art_id TEXT,
                    raw_name TEXT NOT NULL,
                    normalized_name TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    last_price REAL,
                    last_seen TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id TEXT NOT NULL,
                    art_id TEXT,
                    ticket_id TEXT NOT NULL,
                    ticket_date TEXT NOT NULL,
                    unit_price REAL NOT NULL,
                    UNIQUE(doc_id, ticket_id)
                );

                CREATE TABLE IF NOT EXISTS notificaciones (
                    dedup_key TEXT PRIMARY KEY,
                    offer_id TEXT,
                    source TEXT,
                    offer_title TEXT,
                    habitual_ticket_name TEXT,
                    valid_until TEXT,
                    notified_at TEXT NOT NULL
                );
                """
            )
            # Migración segura para bases de datos creadas en v0.1.0
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(tickets_procesados)").fetchall()
            }
            if "total_amount" not in cols:
                conn.execute("ALTER TABLE tickets_procesados ADD COLUMN total_amount REAL")

    def get_processed_ticket_ids(self) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT ticket_id FROM tickets_procesados").fetchall()
        return {str(row["ticket_id"]) for row in rows}

    def save_ticket_items(
        self,
        ticket_id: str,
        ticket_date: str,
        items: list[dict[str, Any]],
        total_amount: float | None = None,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        seen_date = ticket_date or now_iso[:10]
        total_val = round(float(total_amount), 2) if total_amount is not None else None

        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM tickets_procesados WHERE ticket_id = ?",
                (str(ticket_id),),
            ).fetchone()
            if exists:
                return

            conn.execute(
                """
                INSERT INTO tickets_procesados (ticket_id, ticket_date, items_count, total_amount, processed_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (str(ticket_id), str(ticket_date or ""), len(items), total_val, now_iso),
            )

            for item in items:
                raw_name = str(item.get("name") or "").strip()
                norm = normalize_name(raw_name)
                if not norm:
                    continue

                art_id = str(item.get("art_id") or "").strip()
                key_seed = f"art:{art_id}" if art_id else f"name:{norm}"
                doc_id = make_doc_id(key_seed)

                unit_price = item.get("unit_price")
                if unit_price is None:
                    unit_price = item.get("price")
                price_val = round(float(unit_price), 2) if unit_price is not None else None

                current = conn.execute(
                    "SELECT raw_name, last_price, last_seen FROM habituales WHERE doc_id = ?",
                    (doc_id,),
                ).fetchone()

                if current is None:
                    conn.execute(
                        """
                        INSERT INTO habituales
                        (doc_id, art_id, raw_name, normalized_name, count, last_price, last_seen, updated_at)
                        VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (doc_id, art_id, raw_name, norm, price_val, seen_date, now_iso),
                    )
                else:
                    prev_seen = str(current["last_seen"] or "")
                    is_newer = not prev_seen or (seen_date >= prev_seen)
                    new_name = raw_name if is_newer else current["raw_name"]
                    new_price = (
                        price_val
                        if (is_newer and price_val is not None)
                        else current["last_price"]
                    )
                    new_seen = seen_date if is_newer else prev_seen
                    conn.execute(
                        """
                        UPDATE habituales
                        SET art_id = ?, raw_name = ?, normalized_name = ?,
                            count = count + 1, last_price = ?, last_seen = ?, updated_at = ?
                        WHERE doc_id = ?
                        """,
                        (art_id, new_name, norm, new_price, new_seen, now_iso, doc_id),
                    )

                if price_val is not None:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO price_history
                        (doc_id, art_id, ticket_id, ticket_date, unit_price)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (doc_id, art_id, str(ticket_id), seen_date[:10], price_val),
                    )

    def get_frequent_products(
        self,
        min_purchases: int = 2,
        limit: int = 150,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT art_id, raw_name AS name, count, last_price, last_seen
                FROM habituales
                WHERE count >= ?
                ORDER BY count DESC, raw_name ASC
                LIMIT ?
                """,
                (int(min_purchases), int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_spending_summary(self, year_month: str | None = None) -> dict[str, Any]:
        prefix = (year_month or "").strip()
        with self._connect() as conn:
            if prefix:
                rows = conn.execute(
                    """
                    SELECT ticket_id, ticket_date, total_amount
                    FROM tickets_procesados
                    WHERE ticket_date LIKE ?
                    """,
                    (f"{prefix}%",),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT ticket_id, ticket_date, total_amount FROM tickets_procesados"
                ).fetchall()
        return aggregate_spending([dict(r) for r in rows], year_month=prefix or None)

    def get_price_history(
        self,
        product_query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        needle = strip_accents(product_query)
        if not needle:
            return []

        with self._connect() as conn:
            products = conn.execute(
                """
                SELECT doc_id, art_id, raw_name, count, last_price, last_seen
                FROM habituales
                ORDER BY count DESC, raw_name ASC
                """
            ).fetchall()

            matched = [
                p for p in products
                if needle in strip_accents(p["raw_name"])
                or (p["art_id"] and needle == strip_accents(p["art_id"]))
            ][: int(limit)]

            results: list[dict[str, Any]] = []
            for prod in matched:
                hist_rows = conn.execute(
                    """
                    SELECT ticket_date AS date, unit_price AS price
                    FROM price_history
                    WHERE doc_id = ?
                    ORDER BY ticket_date ASC, id ASC
                    """,
                    (prod["doc_id"],),
                ).fetchall()
                history = [dict(r) for r in hist_rows]
                if not history and prod["last_price"] is not None:
                    history = [
                        {
                            "date": str(prod["last_seen"] or "")[:10],
                            "price": prod["last_price"],
                        }
                    ]

                stats = compute_price_stats(history)
                results.append(
                    {
                        "art_id": prod["art_id"] or "",
                        "name": prod["raw_name"],
                        "count": prod["count"],
                        **stats,
                    }
                )
        return results

    def filter_unnotified(self, matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not matches:
            return []
        keys = [
            make_doc_id(f"{m['source']}|{m['offer_id']}|{m['valid_until']}")
            for m in matches
        ]
        placeholders = ",".join("?" for _ in keys)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT dedup_key FROM notificaciones WHERE dedup_key IN ({placeholders})",
                keys,
            ).fetchall()
        already_sent = {row["dedup_key"] for row in rows}
        pending: list[dict[str, Any]] = []
        for match, key in zip(matches, keys):
            if key not in already_sent:
                match["_dedup_key"] = key
                pending.append(match)
        return pending

    def mark_as_notified(self, matches: list[dict[str, Any]]) -> None:
        if not matches:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        rows = [
            (
                m.get("_dedup_key")
                or make_doc_id(f"{m['source']}|{m['offer_id']}|{m['valid_until']}"),
                str(m.get("offer_id") or ""),
                str(m.get("source") or ""),
                str(m.get("offer_title") or ""),
                str(m.get("habitual_ticket_name") or ""),
                str(m.get("valid_until") or ""),
                now_iso,
            )
            for m in matches
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO notificaciones
                (dedup_key, offer_id, source, offer_title, habitual_ticket_name, valid_until, notified_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
