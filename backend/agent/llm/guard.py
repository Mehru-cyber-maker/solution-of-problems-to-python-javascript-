"""Provider chain and data minimisation around every LLM call (FR-48, NFR-20, T8).

- :class:`FallbackLlm` tries providers in order; one that is unavailable is skipped for a cool-down,
  so an outage costs one timeout, not one per call. A refusal is final (not retried elsewhere).
- :class:`Scrubber` removes secret values from the environment and e-mail addresses from everything
  Sentinel writes into a request (system prompt, user turns, tool results) before it leaves the
  machine. Assistant turns are passed back unchanged (they came from the model).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from os import environ
from urllib.parse import urlsplit

from agent.llm.base import (
    LlmClient,
    LlmRequest,
    LlmResponse,
    LlmUnavailable,
    ToolResultsTurn,
    UserTurn,
)
from app.config import PLACEHOLDER_SECRETS

log = logging.getLogger("backend.agent.llm")

SECRET_KEY_RE = re.compile(r"(SECRET|PASSWORD|PASSWD|TOKEN|API_KEY|_KEY$|_DSN$|^DSN$)")
URL_KEYS = ("DATABASE_URL", "REDIS_URL", "MLFLOW_TRACKING_URI", "TEST_DATABASE_URL")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
MIN_SECRET_LEN = 6
REDACTED = "[redacted]"
REDACTED_EMAIL = "[redacted-email]"


class Scrubber:
    def __init__(self, secrets: Sequence[str]) -> None:
        # Longest first, so a secret that contains another is replaced whole.
        self.secrets = sorted(
            {s for s in secrets if len(s) >= MIN_SECRET_LEN}, key=len, reverse=True
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Scrubber:
        e = environ if env is None else env
        found: list[str] = []
        for key, value in e.items():
            value = value.strip()
            if not value or value in PLACEHOLDER_SECRETS:
                continue
            if SECRET_KEY_RE.search(key.upper()):
                found.append(value)
            if key.upper() in URL_KEYS:
                parts = urlsplit(value)
                if parts.password:
                    found.append(parts.password)
        return cls(found)

    def __call__(self, text: str) -> str:
        for secret in self.secrets:
            if secret in text:
                text = text.replace(secret, REDACTED)
        return EMAIL_RE.sub(REDACTED_EMAIL, text)

    def request(self, req: LlmRequest) -> LlmRequest:
        turns = []
        for t in req.turns:
            if isinstance(t, UserTurn):
                turns.append(UserTurn(self(t.text)))
            elif isinstance(t, ToolResultsTurn):
                turns.append(
                    ToolResultsTurn([replace(r, content=self(r.content)) for r in t.results])
                )
            else:
                turns.append(t)
        return replace(req, system=self(req.system), turns=turns)


class GuardedLlm:
    """Scrubs every request, then delegates."""

    def __init__(self, inner: LlmClient, scrubber: Scrubber) -> None:
        self.inner = inner
        self.scrubber = scrubber
        self.name = inner.name

    async def complete(self, req: LlmRequest) -> LlmResponse:
        return await self.inner.complete(self.scrubber.request(req))


class FallbackLlm:
    def __init__(
        self,
        providers: Sequence[LlmClient],
        *,
        cooldown_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not providers:
            raise ValueError("at least one provider")
        self.providers = list(providers)
        self.cooldown_s = cooldown_s
        self.clock = clock
        self._down_until: dict[str, float] = {}
        self.name = "+".join(p.name for p in self.providers)

    async def complete(self, req: LlmRequest) -> LlmResponse:
        reasons: list[str] = []
        now = self.clock()
        for p in self.providers:
            if self._down_until.get(p.name, 0.0) > now:
                reasons.append(f"{p.name}: cooling down after a failure")
                continue
            try:
                resp = await p.complete(req)
            except LlmUnavailable as exc:
                self._down_until[p.name] = self.clock() + self.cooldown_s
                reasons.append(str(exc))
                log.warning("llm provider unavailable", extra={"provider": p.name})
                continue
            self._down_until.pop(p.name, None)
            return resp
        raise LlmUnavailable("; ".join(reasons))
