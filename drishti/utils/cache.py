import hashlib
import logging
import json
from typing import Optional, Any
from drishti.utils.db_connections import redis_client

logger = logging.getLogger("drishti.cache")

def fingerprint_query(query: str) -> str:
    """
    Fingerprints a query by tokenizing, stripping whitespace, lowercasing,
    and sorting tokens to get a stable, semantically equivalent cache key.
    """
    clean_query = query.strip().lower()
    # Simple tokenization by splitting on space/punctuation
    for char in [".", ",", "?", "!", "-", "_", "(", ")"]:
        clean_query = clean_query.replace(char, " ")
    tokens = sorted([t for t in clean_query.split() if len(t) > 1])
    canonical = " ".join(tokens)
    return hashlib.md5(canonical.encode("utf-8")).hexdigest()

class CacheManager:
    def __init__(self):
        self.redis = redis_client.get_client()

    def get(self, key: str) -> Optional[Any]:
        try:
            val = self.redis.get(key)
            if val is not None:
                try:
                    return json.loads(val)
                except ValueError:
                    return val
            return None
        except Exception as e:
            logger.warning(f"Cache get failed for key {key}: {e}")
            return None

    def set(self, key: str, value: Any, ex: int = 300):
        try:
            serialized = json.dumps(value)
            self.redis.set(key, serialized, ex=ex)
        except Exception as e:
            logger.warning(f"Cache set failed for key {key}: {e}")

    def delete(self, key: str):
        try:
            self.redis.delete(key)
        except Exception as e:
            logger.warning(f"Cache delete failed for key {key}: {e}")

# Singleton cache manager
cache_manager = CacheManager()
