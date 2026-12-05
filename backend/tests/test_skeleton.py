"""Placeholder tests until Phase 4 (API) and 5 (agent): the packages install and import."""

import agent
import app
from app.__main__ import main
from dronenet_common import SCHEMA_VERSION


def test_packages_import() -> None:
    assert app.__version__
    assert agent.__version__


def test_shared_contracts_available() -> None:
    assert SCHEMA_VERSION == 1


def test_entry_point_runs() -> None:
    assert main() == 0
