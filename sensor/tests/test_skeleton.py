"""Placeholder tests until Phase 3a: the packages install and import."""

import sensor
from dronenet_common import SCHEMA_VERSION
from sensor.__main__ import main


def test_packages_import() -> None:
    assert sensor.__version__


def test_shared_contracts_available() -> None:
    assert SCHEMA_VERSION == 1


def test_entry_point_runs() -> None:
    assert main() == 0
