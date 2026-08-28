"""
LabSecure AI v2 — Persistent Local Fallback Store
Provides zero-latency, quota-immune local storage using SQLite.
The system of record for a deployment: users, schedules, permissions,
audit events, and encrypted biometric templates.
"""

import json
import sqlite3
import logging
from pathlib import Path
from typing import Optional, Any
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

def _configured_db_path() -> Path:
    """
    Resolve the database location from config, falling back to the historical
    default so an existing deployment keeps its data after an upgrade.
    """
    default = Path(__file__).parent / "local_store.db"
    try:
        from backend.config import get_config
        configured = (get_config("database") or {}).get("sqlite_path")
    except Exception:
        return default

    if not configured:
        return default

    path = Path(configured)
    if not path.is_absolute():
        path = Path(__file__).parent.parent.parent / path

    # Never silently switch away from a database that holds data. An empty or
    # missing file at the configured path is not a reason to abandon the real
    # one — that would present an existing deployment as a blank system.
    def has_data(candidate: Path) -> bool:
        return candidate.exists() and candidate.stat().st_size > 0

    if has_data(default) and not has_data(path):
        logger.warning(
            f"Configured database {path} is empty; using existing {default}. "
            "Move the file deliberately if you meant to relocate it."
        )
        return default
    return path


DB_PATH = _configured_db_path()


class LocalStore:
    """
    SQLite-backed local document store.
    Document-oriented storage for every collection in the system.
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

            # Events get a dedicated table rather than the generic document
            # store. They are the highest-volume collection by far, and the
            # audit log is queried by time, user, type and severity — filtering
            # that in Python after loading every row does not survive a real
            # deployment's event volume.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    timestamp REAL NOT NULL,
                    type TEXT,
                    severity TEXT,
                    user_id TEXT,
                    camera_id TEXT,
                    data_json TEXT NOT NULL
                )
            """)
            for column in ("timestamp", "type", "severity", "user_id", "camera_id"):
                conn.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_events_{column} ON events({column})"
                )
            # Covers the common "recent events, newest first, filtered by type".
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_type_time ON events(type, timestamp DESC)"
            )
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


    # ── Events ────────────────────────────────────────────────
    #
    # Kept separate from the generic document store so the audit log can be
    # queried by SQL with indexes rather than loaded wholesale into Python.

    @staticmethod
    def _to_epoch(value: Any) -> float:
        """Normalise a timestamp to a UTC epoch float for indexed comparison."""
        if isinstance(value, datetime):
            dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                dt = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
                return dt.timestamp()
            except ValueError:
                pass
        return datetime.now(timezone.utc).timestamp()

    def save_events(self, events: list[dict]) -> int:
        """Insert or replace a batch of event documents."""
        if not events:
            return 0

        rows = []
        for event in events:
            event_id = event.get("id")
            if not event_id:
                continue
            rows.append((
                event_id,
                self._to_epoch(event.get("timestamp")),
                event.get("type"),
                event.get("severity"),
                event.get("user_id"),
                event.get("camera_id"),
                json.dumps(event, default=self._json_serial),
            ))

        if not rows:
            return 0

        try:
            with self._get_connection() as conn:
                conn.executemany(
                    "INSERT OR REPLACE INTO events "
                    "(id, timestamp, type, severity, user_id, camera_id, data_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                conn.commit()
            return len(rows)
        except Exception as e:
            logger.warning(f"LocalStore save_events error: {e}")
            return 0

    def query_events(
        self,
        event_type: Optional[str] = None,
        severity: Optional[str] = None,
        camera_id: Optional[str] = None,
        user_id: Optional[str] = None,
        from_time: Optional[Any] = None,
        to_time: Optional[Any] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        """Query the audit log. Filtering and ordering happen in SQL."""
        clauses: list[str] = []
        params: list[Any] = []

        for column, value in (
            ("type", event_type),
            ("severity", severity),
            ("camera_id", camera_id),
            ("user_id", user_id),
        ):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)

        if from_time is not None:
            clauses.append("timestamp >= ?")
            params.append(self._to_epoch(from_time))
        if to_time is not None:
            clauses.append("timestamp <= ?")
            params.append(self._to_epoch(to_time))

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([max(0, int(limit)), max(0, int(offset))])

        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    f"SELECT data_json FROM events {where} "
                    "ORDER BY timestamp DESC LIMIT ? OFFSET ?",
                    params,
                )
                return [json.loads(row["data_json"]) for row in cursor.fetchall()]
        except Exception as e:
            logger.warning(f"LocalStore query_events error: {e}")
            return []

    def count_events(self) -> int:
        try:
            with self._get_connection() as conn:
                return conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
        except Exception:
            return 0

    def purge_events_before(self, cutoff: Any) -> int:
        """Delete events older than `cutoff`. Returns the number removed."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "DELETE FROM events WHERE timestamp < ?", (self._to_epoch(cutoff),)
                )
                conn.commit()
                return cursor.rowcount or 0
        except Exception as e:
            logger.warning(f"LocalStore purge_events_before error: {e}")
            return 0

# Singleton instance
_local_store = LocalStore()


def get_local_store() -> LocalStore:
    """Get the global LocalStore singleton instance."""
    return _local_store
