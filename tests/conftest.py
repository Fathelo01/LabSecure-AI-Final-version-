"""
Shared test fixtures.

The critical one is `isolate_datastore`, which is autouse: without it the suite
writes into the real `backend/db/local_store.db`. Several tests seed fixture
documents directly into the store, and any test that exercises a delete path
does so against live records. A test run should never be able to touch
production data.
"""

import pytest


@pytest.fixture(autouse=True)
def isolate_datastore(tmp_path, monkeypatch):
    """Point every datastore access at a throwaway SQLite file for each test."""
    from backend.db import local_store as local_store_module
    from backend.db.local_store import LocalStore
    from backend.db import datastore as datastore_module
    from backend.db import document_store as document_store_module

    store = LocalStore(db_path=tmp_path / "test_store.db")

    monkeypatch.setattr(local_store_module, "_local_store", store)
    monkeypatch.setattr(local_store_module, "get_local_store", lambda: store)

    # Modules that imported the symbol directly keep their own reference.
    for module_path in (
        "backend.db.repositories",
        "backend.services.backup",
        "backend.services.retention",
    ):
        try:
            module = __import__(module_path, fromlist=["get_local_store"])
        except ImportError:
            continue
        if hasattr(module, "get_local_store"):
            monkeypatch.setattr(module, "get_local_store", lambda: store)

    # The datastore client caches the store it was built with.
    datastore_module.reset_datastore()
    monkeypatch.setattr(
        document_store_module.DocumentStore,
        "__init__",
        lambda self, s=None: setattr(self, "_store", store),
    )

    yield store

    datastore_module.reset_datastore()


@pytest.fixture(autouse=True)
def clear_caches():
    """Stop cached reads leaking between tests."""
    from backend.db.cache import get_cache

    cache = get_cache()
    for prefix in ("users", "guests", "schedules", "permissions",
                   "rooms", "cameras", "admins", "events"):
        cache.invalidate_prefix(prefix)
    yield
    for prefix in ("users", "guests", "schedules", "permissions",
                   "rooms", "cameras", "admins", "events"):
        cache.invalidate_prefix(prefix)


@pytest.fixture(autouse=True)
def isolate_photo_storage(tmp_path):
    """Keep enrollment photographs out of the real photo directory."""
    from backend.services.photo_storage import LocalPhotoStorage, set_photo_storage

    set_photo_storage(LocalPhotoStorage(root=tmp_path / "photos"))
    yield
    set_photo_storage(None)
