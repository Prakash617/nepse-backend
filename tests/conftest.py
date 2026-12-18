import pytest
from django.core.cache import cache
from django.test import RequestFactory


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    cache.clear()


@pytest.fixture
def request_factory() -> RequestFactory:
    return RequestFactory()
