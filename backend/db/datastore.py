"""
LabSecure AI v2 — Datastore access.

A deployment is a self-contained appliance: all data lives in a local SQLite
database on the customer's own hardware, and never leaves the premises. There is
no cloud datastore, no vendor-held copy of anyone's biometric data, and no
network dependency in the path between a face and a door.

`get_datastore()` returns a document-oriented client over that database.
"""

import logging
from typing import Optional

from backend.db.document_store import (  # re-exported for call sites
    DELETE_FIELD,
    SERVER_TIMESTAMP,
    FieldFilter,
    DocumentStore,
)

logger = logging.getLogger(__name__)

_client: Optional[DocumentStore] = None


def get_datastore() -> DocumentStore:
    """Return the shared datastore client."""
    global _client
    if _client is None:
        _client = DocumentStore()
        logger.info("Datastore: local SQLite")
    return _client



def reset_datastore() -> None:
    """Drop the cached client. Used by tests that swap the underlying store."""
    global _client
    _client = None


__all__ = [
    "get_datastore",
    "reset_datastore",
    "FieldFilter",
    "DELETE_FIELD",
    "SERVER_TIMESTAMP",
]
