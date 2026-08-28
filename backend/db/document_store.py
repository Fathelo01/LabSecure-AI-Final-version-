"""
LabSecure AI v2 — Document-store client over the local SQLite database.

A small document-oriented client — collections, documents, queries, batches —
over `LocalStore`. The repository layer talks to this and nothing else.

The API shape (collection/document/where/stream) is a deliberate, conventional
choice for document storage; it is implemented entirely locally and depends on
no external service.

Supported surface:
    db.collection(name).document()            -> new ref with generated id
    db.collection(name).document(doc_id)      -> ref
    db.collection(name).where(filter=...)     -> query
    db.collection(name).limit(n).stream()     -> snapshots
    ref.set(data) / .update(data) / .delete() / .get()
    snapshot.to_dict() / .id / .exists / .reference
    db.batch() -> .set() / .update() / .delete() / .commit()

Sentinels: `DELETE_FIELD` removes a field; `SERVER_TIMESTAMP` resolves to the
current UTC time.
"""

import logging
import secrets
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

logger = logging.getLogger(__name__)


class _Sentinel:
    """A named marker value, compared by identity."""

    __slots__ = ("_name",)

    def __init__(self, name: str):
        self._name = name

    def __repr__(self) -> str:
        return f"<{self._name}>"


# Write sentinels, recognised by identity in set()/update() payloads.
DELETE_FIELD = _Sentinel("DELETE_FIELD")
SERVER_TIMESTAMP = _Sentinel("SERVER_TIMESTAMP")


class FieldFilter:
    """
    A single query condition: field, operator, value.

    Used as `where(filter=FieldFilter("active", "==", True))`.
    """

    __slots__ = ("field_path", "op_string", "value")

    def __init__(self, field_path: str, op_string: str, value: Any):
        self.field_path = field_path
        self.op_string = op_string
        self.value = value

    def __repr__(self) -> str:
        return f"FieldFilter({self.field_path!r}, {self.op_string!r}, {self.value!r})"


def _resolve_sentinels(data: dict) -> dict:
    """Apply SERVER_TIMESTAMP; leave DELETE_FIELD for the caller to strip."""
    return {
        key: (datetime.now(timezone.utc) if value is SERVER_TIMESTAMP else value)
        for key, value in data.items()
    }


def _is_delete_field(value: Any) -> bool:
    return value is DELETE_FIELD


class LocalDocumentSnapshot:
    """One document as returned by a query or a document read."""

    def __init__(self, doc_id: str, data: Optional[dict], reference: "LocalDocumentRef"):
        self.id = doc_id
        self._data = data
        self.reference = reference

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> Optional[dict]:
        if self._data is None:
            return None
        # `id` is carried on the snapshot, not inside the document body — the
        # repositories construct models as Model(id=doc.id, **doc.to_dict()),
        # which raises on a duplicate keyword.
        return {k: v for k, v in self._data.items() if k != "id"}


class LocalDocumentRef:
    def __init__(self, store, collection: str, doc_id: str):
        self._store = store
        self._collection = collection
        self.id = doc_id

    def get(self) -> LocalDocumentSnapshot:
        return LocalDocumentSnapshot(
            self.id, self._store.get_document(self._collection, self.id), self
        )

    def set(self, data: dict, merge: bool = False) -> None:
        payload = _resolve_sentinels(dict(data))
        if merge:
            existing = self._store.get_document(self._collection, self.id) or {}
            existing.update(payload)
            payload = existing
        payload["id"] = self.id
        self._store.save_document(self._collection, self.id, payload)

    def update(self, data: dict) -> None:
        existing = self._store.get_document(self._collection, self.id)
        if existing is None:
            raise KeyError(f"No document {self._collection}/{self.id} to update")

        for key, value in _resolve_sentinels(dict(data)).items():
            if _is_delete_field(value):
                existing.pop(key, None)
            else:
                existing[key] = value

        existing["id"] = self.id
        self._store.save_document(self._collection, self.id, existing)

    def delete(self) -> None:
        self._store.delete_document(self._collection, self.id)


class LocalQuery:
    """A filtered, optionally limited view over one collection."""

    def __init__(self, store, collection: str, filters: Optional[list] = None,
                 limit_n: Optional[int] = None):
        self._store = store
        self._collection = collection
        self._filters = list(filters or [])
        self._limit = limit_n

    def where(self, field_path: str = None, op_string: str = None, value: Any = None,
              *, filter: Any = None) -> "LocalQuery":
        if filter is not None:
            field_path = getattr(filter, "field_path", None)
            op_string = getattr(filter, "op_string", None)
            value = getattr(filter, "value", None)
        return LocalQuery(
            self._store, self._collection,
            self._filters + [(field_path, op_string, value)], self._limit,
        )

    def limit(self, count: int) -> "LocalQuery":
        return LocalQuery(self._store, self._collection, self._filters, count)

    order_by = lambda self, *a, **k: self  # noqa: E731 — ordering handled by callers

    @staticmethod
    def _matches(doc: dict, field: str, op: str, expected: Any) -> bool:
        actual = doc.get(field)
        try:
            if op in ("==", "eq"):
                return actual == expected
            if op in ("!=", "ne"):
                return actual != expected
            if actual is None:
                return False
            if op == "<":
                return actual < expected
            if op == "<=":
                return actual <= expected
            if op == ">":
                return actual > expected
            if op == ">=":
                return actual >= expected
            if op == "in":
                return actual in expected
            if op == "array_contains":
                return isinstance(actual, list) and expected in actual
        except TypeError:
            # Mixed types (e.g. naive vs aware datetimes) simply do not match.
            return False
        logger.warning(f"Unsupported query operator {op!r}; treating as no match.")
        return False

    def stream(self) -> Iterator[LocalDocumentSnapshot]:
        docs = self._store.get_all_documents(self._collection)
        count = 0
        for doc in docs:
            if not all(self._matches(doc, f, o, v) for f, o, v in self._filters):
                continue
            doc_id = doc.get("id")
            if not doc_id:
                continue
            yield LocalDocumentSnapshot(
                doc_id, doc, LocalDocumentRef(self._store, self._collection, doc_id)
            )
            count += 1
            if self._limit is not None and count >= self._limit:
                return

    def get(self) -> list:
        return list(self.stream())


class LocalCollection(LocalQuery):
    def document(self, doc_id: Optional[str] = None) -> LocalDocumentRef:
        # Generate a 20-character id when none is supplied.
        return LocalDocumentRef(
            self._store, self._collection, doc_id or secrets.token_urlsafe(15)[:20]
        )


class LocalBatch:
    """Batched writes. Applied sequentially on commit."""

    def __init__(self):
        self._ops: list = []

    def set(self, ref: LocalDocumentRef, data: dict, merge: bool = False):
        self._ops.append(("set", ref, data, merge))

    def update(self, ref: LocalDocumentRef, data: dict):
        self._ops.append(("update", ref, data, None))

    def delete(self, ref: LocalDocumentRef):
        self._ops.append(("delete", ref, None, None))

    def commit(self):
        for op, ref, data, merge in self._ops:
            try:
                if op == "set":
                    ref.set(data, merge=merge)
                elif op == "update":
                    ref.update(data)
                else:
                    ref.delete()
            except Exception as e:
                logger.warning(f"Batch {op} failed for {ref.id}: {e}")
        self._ops.clear()


class DocumentStore:
    """Document-oriented client backed by LocalStore."""

    def __init__(self, store=None):
        if store is None:
            from backend.db.local_store import get_local_store
            store = get_local_store()
        self._store = store

    def collection(self, name: str) -> LocalCollection:
        return LocalCollection(self._store, name)

    def batch(self) -> LocalBatch:
        return LocalBatch()
