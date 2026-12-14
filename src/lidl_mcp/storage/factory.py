from functools import lru_cache

from lidl_mcp.config import get_settings
from lidl_mcp.storage.base import StorageBackend
from lidl_mcp.storage.sqlite import SQLiteStorage


@lru_cache(maxsize=1)
def get_storage() -> StorageBackend:
    settings = get_settings()
    if settings.storage_backend == "firestore":
        try:
            from lidl_mcp.storage.firestore import FirestoreStorage
        except ImportError as exc:
            raise RuntimeError(
                'El backend Firestore requiere instalar los extras de GCP: pip install ".[gcp]"'
            ) from exc
        return FirestoreStorage()

    return SQLiteStorage(settings.sqlite_path)
