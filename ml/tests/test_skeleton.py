"""Placeholder tests until Phase 3c: the packages install and import."""

import ml
from dronenet_common import SCHEMA_VERSION
from ml.__main__ import main


def test_packages_import() -> None:
    assert ml.__version__


def test_shared_contracts_available() -> None:
    assert SCHEMA_VERSION == 1


def test_entry_point_runs() -> None:
    assert main() == 0
