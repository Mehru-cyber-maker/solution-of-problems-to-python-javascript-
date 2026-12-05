"""Placeholder tests until Phase 3b: the packages install and import."""

import attacks
from attacks.__main__ import main
from dronenet_common import SCHEMA_VERSION


def test_packages_import() -> None:
    assert attacks.__version__


def test_shared_contracts_available() -> None:
    assert SCHEMA_VERSION == 1


def test_entry_point_runs() -> None:
    assert main() == 0
