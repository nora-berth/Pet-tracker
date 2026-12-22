import pytest
from django.core.cache import cache

from pets.assistant.sample_data import create_sample_household


@pytest.fixture
def household(db):
    """Synthetic owner/stranger household for assistant tests (see pets/assistant/sample_data.py)."""
    return create_sample_household()


@pytest.fixture
def clear_throttle_cache():
    """DRF throttles count requests in the cache; reset it so tests don't affect each other."""
    cache.clear()
    yield
    cache.clear()
