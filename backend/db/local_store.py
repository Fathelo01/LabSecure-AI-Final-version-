"""
LabSecure AI v2 — Persistent Local Fallback Store
Provides zero-latency, quota-immune local storage using SQLite.
Automatically mirrors Firestore data and acts as an offline/quota-exhaustion fallback.
"""

import json
import sqlite3
import logging
from pathlib import Path
from typing import Optional, Any
from datetime import datetime

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent / "local_store.db"


class LocalStore:
    """
    SQLite-backed local document store.
    Mirrors Firestore collections and provides immediate fallback when
    Firebase daily quotas are exhausted or network is unavailable.
    """

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = str(db_path or DB_PATH)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS documents (
                    collection TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (collection, doc_id)
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_collection ON documents(collection)
            """)
            conn.commit()

    @staticmethod
    def _json_serial(obj: Any) -> Any:
        if isinstance(obj, datetime):
            return obj.isoformat()
        if hasattr(obj, "value"):
            return obj.value
        raise TypeError(f"Type {type(obj)} not serializable")

    def save_document(self, collection: str, doc_id: str, data: dict):
        """Save or update a single document in local storage."""
        try:
            now_ts = datetime.now().timestamp()
            data_str = json.dumps(data, default=self._json_serial)
            with self._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO documents (collection, doc_id, data_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(collection, doc_id) DO UPDATE SET
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (collection, doc_id, data_str, now_ts),
                )
                conn.commit()
        except Exception as e:
            logger.debug(f"LocalStore save_document error ({collection}/{doc_id}): {e}")

    def save_documents(self, collection: str, docs: list[dict], id_field: str = "id"):
        """Batch save multiple documents in a single transaction."""
        try:
            now_ts = datetime.now().timestamp()
            entries = []
            for doc in docs:
                doc_id = str(doc.get(id_field) or doc.get("_id") or "")
                if doc_id:
                    entries.append((collection, doc_id, json.dumps(doc, default=self._json_serial), now_ts))

            if entries:
                with self._get_connection() as conn:
                    conn.executemany(
                        """
                        INSERT INTO documents (collection, doc_id, data_json, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(collection, doc_id) DO UPDATE SET
                            data_json = excluded.data_json,
                            updated_at = excluded.updated_at
                        """,
                        entries,
                    )
                    conn.commit()
        except Exception as e:
            logger.debug(f"LocalStore batch save error ({collection}): {e}")

    def get_document(self, collection: str, doc_id: str) -> Optional[dict]:
        """Retrieve a document by ID."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "SELECT data_json FROM documents WHERE collection = ? AND doc_id = ?",
                    (collection, doc_id),
                )
                row = cursor.fetchone()
                if row:
                    data = json.loads(row["data_json"])
                    data["id"] = doc_id
                    return data
        except Exception as e:
            logger.debug(f"LocalStore get_document error ({collection}/{doc_id}): {e}")
        return None

    def get_all_documents(self, collection: str) -> list[dict]:
        """Retrieve all documents in a collection."""
        results = []
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "SELECT doc_id, data_json FROM documents WHERE collection = ? ORDER BY updated_at DESC",
                    (collection,),
                )
                for row in cursor.fetchall():
                    data = json.loads(row["data_json"])
                    data["id"] = row["doc_id"]
                    results.append(data)
        except Exception as e:
            logger.debug(f"LocalStore get_all_documents error ({collection}): {e}")
        return results

    def delete_document(self, collection: str, doc_id: str):
        """Delete a document from local storage."""
        try:
            with self._get_connection() as conn:
                conn.execute(
                    "DELETE FROM documents WHERE collection = ? AND doc_id = ?",
                    (collection, doc_id),
                )
                conn.commit()
        except Exception as e:
            logger.debug(f"LocalStore delete error ({collection}/{doc_id}): {e}")


# Singleton instance
_local_store = LocalStore()


def get_local_store() -> LocalStore:
    """Get the global LocalStore singleton instance."""
    return _local_store
