"""Run Alembic migrations programmatically (``python -m app migrate``) and from tests."""

from __future__ import annotations

from importlib.resources import files

from alembic import command
from alembic.config import Config

from app.config import TimescaleMode


def alembic_config(
    database_url: str,
    *,
    timescale: TimescaleMode = TimescaleMode.REQUIRED,
    retention_days: int = 7,
) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(files("app") / "migrations"))
    cfg.attributes["database_url"] = database_url
    cfg.attributes["timescale"] = timescale.value
    cfg.attributes["retention_days"] = retention_days
    return cfg


def upgrade(database_url: str, revision: str = "head", **options: object) -> None:
    """Blocking (runs its own event loop): call it from sync code or a worker thread."""
    command.upgrade(alembic_config(database_url, **options), revision)  # type: ignore[arg-type]


def downgrade(database_url: str, revision: str = "base", **options: object) -> None:
    command.downgrade(alembic_config(database_url, **options), revision)  # type: ignore[arg-type]
