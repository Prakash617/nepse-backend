"""Reusable Redis + HTTP Cache-Control helpers for high-traffic read views."""

import hashlib
from typing import Any

from django.core.cache import cache
from rest_framework.request import Request
from rest_framework.response import Response


class CachedListMixin:
    """Cache serialized GET list responses in Redis and attach Cache-Control headers.

    Intended for public, non-user-specific read endpoints (indices, sectors, price history).
    """

    cache_key_prefix: str = ""
    cache_timeout: int = 300
    cache_control_max_age: int = 60
    cache_control_swr: int = 300

    def _build_cache_key(self, request: Request, *args: Any, **kwargs: Any) -> str:
        raw = f"{self.cache_key_prefix}:{request.get_full_path()}"
        digest = hashlib.md5(raw.encode("utf-8"), usedforsecurity=False).hexdigest()
        return f"api_cache:{self.cache_key_prefix}:{digest}"

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        cache_key = self._build_cache_key(request, *args, **kwargs)
        cached = cache.get(cache_key)
        if cached is not None:
            response = Response(cached)
        else:
            response = super().list(request, *args, **kwargs)  # type: ignore[misc]
            if response.status_code == 200:
                cache.set(cache_key, response.data, timeout=self.cache_timeout)

        if response.status_code == 200:
            response["Cache-Control"] = (
                f"public, max-age={self.cache_control_max_age}, "
                f"stale-while-revalidate={self.cache_control_swr}"
            )
        return response
