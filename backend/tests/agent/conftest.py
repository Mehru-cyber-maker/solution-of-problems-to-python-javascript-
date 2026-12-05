"""The mini dataset's legitimate system. Its model bundle (``mini_model_dir``) and messages
(``mini_entries``) are fixtures in ``tests/conftest.py``, shared with the integration tests."""

from __future__ import annotations

from dronenet_common.features import FeatureContext
from tests.conftest import MINI

__all__ = ["MINI", "MINI_CTX"]
# The mini dataset's legitimate system: 2 drones on 14580/14581, the GCS on 14550 (sys_id 255).
MINI_CTX = FeatureContext(
    known_sys_ids=frozenset({1, 2, 255}),
    known_endpoints=frozenset({("127.0.0.1", 14580), ("127.0.0.1", 14581), ("127.0.0.1", 14550)}),
)
