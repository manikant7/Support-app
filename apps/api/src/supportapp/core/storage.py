from functools import lru_cache

from obstore.store import ObjectStore, from_url

from supportapp.core.config import get_settings


@lru_cache
def get_store() -> ObjectStore:
    return from_url(get_settings().storage_url)


async def check_storage() -> None:
    """Raise if the bucket cannot be listed."""
    async for _ in get_store().list(chunk_size=1):
        break
