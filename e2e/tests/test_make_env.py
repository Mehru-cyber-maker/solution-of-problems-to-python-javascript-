"""scripts/make_env.py: a demo .env with fresh secrets and no placeholders."""

from __future__ import annotations

import importlib.util
import re
import stat
from pathlib import Path

import pytest

from e2e.config import ROOT

_spec = importlib.util.spec_from_file_location("make_env", ROOT / "scripts" / "make_env.py")
assert _spec is not None
assert _spec.loader is not None
make_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make_env)

TEMPLATE = (ROOT / ".env.example").read_text()


def _values(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in map(make_env.LINE.match, text.splitlines()) if m}


def test_every_placeholder_is_replaced_and_the_urls_agree() -> None:
    text, _ = make_env.generate(TEMPLATE)
    v = _values(text)
    assert not [k for k, val in v.items() if "CHANGE_ME" in val]
    pw = v["POSTGRES_PASSWORD"]
    assert v["DATABASE_URL"] == f"postgresql+asyncpg://sentinel:{pw}@localhost:5432/sentinel"
    assert v["E2E_DATABASE_URL"] == f"postgresql+asyncpg://sentinel:{pw}@127.0.0.1:5432/sentinel"
    redis = [v[f"REDIS_{u}_PASSWORD"] for u in make_env.REDIS_USERS]
    assert len(set(redis)) == len(redis)
    assert all(re.fullmatch(r"[0-9a-f]{48}", p) for p in redis)
    assert len(v["JWT_SECRET"]) >= 32
    assert len(v["BOOTSTRAP_ADMIN_PASSWORD"]) >= 12
    assert v["CORS_ORIGIN"] == "http://127.0.0.1:3000"
    # comments and every other setting are kept
    assert len(text.splitlines()) == len(TEMPLATE.splitlines())
    assert v["SENSOR_DRONES"] == _values(TEMPLATE)["SENSOR_DRONES"]


def test_two_runs_give_different_secrets() -> None:
    a, b = (_values(make_env.generate(TEMPLATE)[0]) for _ in range(2))
    assert a["JWT_SECRET"] != b["JWT_SECRET"]
    assert a["POSTGRES_PASSWORD"] != b["POSTGRES_PASSWORD"]


def test_without_a_key_the_agent_uses_the_offline_reference_analyst() -> None:
    v = _values(make_env.generate(TEMPLATE)[0])
    assert (v["LLM_PROVIDER"], v["LLM_FALLBACK"]) == ("reference", "none")
    assert v["ANTHROPIC_API_KEY"] == ""


def test_with_a_key_the_agent_uses_anthropic_and_falls_back_offline() -> None:
    v = _values(make_env.generate(TEMPLATE, api_key="sk-test")[0])  # pragma: allowlist secret
    assert (v["LLM_PROVIDER"], v["LLM_FALLBACK"]) == ("anthropic", "reference")
    assert v["ANTHROPIC_API_KEY"] == "sk-test"  # pragma: allowlist secret


def test_main_keeps_an_existing_env_unless_forced(tmp_path: Path) -> None:
    out = tmp_path / ".env"
    assert make_env.main(["--out", str(out), "--quiet"]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    first = out.read_text()
    assert make_env.main(["--out", str(out), "--quiet"]) == 0
    assert out.read_text() == first
    assert make_env.main(["--out", str(out), "--quiet", "--force"]) == 0
    assert out.read_text() != first
    assert (tmp_path / ".env.bak").read_text() == first


def test_a_template_without_a_required_line_is_refused() -> None:
    with pytest.raises(SystemExit, match="JWT_SECRET"):
        make_env.generate(TEMPLATE.replace("JWT_SECRET=", "# JWT_SECRET="))
