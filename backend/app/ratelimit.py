"""Rate limiting (NFR-16, ADR-0008): sliding-window counters, answered with 429 + ``Retry-After``.

Limits (per minute, from the environment; 0 switches a limit off):

=============  =====================================  ===========  =====================
name           routes                                 key          default
=============  =====================================  ===========  =====================
login          POST /api/auth/login                   client IP    5  (NFR-16)
login_account  failed POST /api/auth/login            e-mail       10 (guesses spread over
                                                                   many addresses)
refresh        POST /api/auth/refresh                 client IP    30
chat           POST /api/agent/chat, /api/agent/runs  user         20 (NFR-16; spends LLM tokens)
approvals      approval requests and decisions,       user         30
               unblock, renew
settings       PATCH /api/settings                    user         30
=============  =====================================  ===========  =====================

``login_account`` counts only failed attempts and is checked before the password is verified, so
a locked e-mail answers 429 whether or not the account exists. An attacker can keep one account's
logins waiting a minute at a time; that is the price of bounding distributed guessing.

The counters live in the backend process, on the app's clock, so they are per backend instance;
compose runs one. Scaling the backend out needs a shared store (Redis) behind the same
``RateLimiter.hit`` interface. Behind a reverse proxy, run uvicorn with ``--proxy-headers`` so the
client IP is the caller's, not the proxy's.
"""

from __future__ import annotations

import logging
import math
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import Depends, HTTPException, Request, status

from app.deps import AppState, Principal, State, client_ip, current_principal

log = logging.getLogger("backend.ratelimit")

WINDOW_S = 60.0
MAX_KEYS = 100_000  # bound memory: the least recently used keys are forgotten first


@dataclass(frozen=True)
class Rule:
    per_minute: int
    key: Literal["ip", "user", "account"]


class RateLimiter:
    def __init__(self, clock: Callable[[], float], window_s: float = WINDOW_S) -> None:
        self.clock = clock
        self.window_s = window_s
        self._hits: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()

    def hit(self, name: str, key: str, per_window: int, *, record: bool = True) -> float | None:
        """Count one request; None if allowed, else the seconds until the next one is.

        ``record=False`` only asks (nothing is counted): the per-account login limit checks before
        verifying the password and counts only the attempts that fail.
        """
        if per_window <= 0:
            return None
        now = self.clock()
        k = (name, key)
        q = self._hits.get(k)
        if q is None:
            if not record:
                return None
            q = self._hits[k] = deque()
            if len(self._hits) > MAX_KEYS:
                self._hits.popitem(last=False)
        else:
            self._hits.move_to_end(k)
        while q and q[0] <= now - self.window_s:
            q.popleft()
        if len(q) >= per_window:
            return max(q[0] + self.window_s - now, 0.001)
        if record:
            q.append(now)
        return None


def rules(state: AppState) -> dict[str, Rule]:
    c = state.cfg
    return {
        "login": Rule(c.rate_limit_login_per_min, "ip"),
        "login_account": Rule(c.rate_limit_login_account_per_min, "account"),
        "refresh": Rule(c.rate_limit_refresh_per_min, "ip"),
        "chat": Rule(c.rate_limit_chat_per_min, "user"),
        "approvals": Rule(c.rate_limit_approvals_per_min, "user"),
        "settings": Rule(c.rate_limit_settings_per_min, "user"),
    }


def _limiter(state: AppState) -> RateLimiter:
    if state.limiter is None:
        state.limiter = RateLimiter(state.clock)
    return state.limiter  # type: ignore[no-any-return]


def _check(state: AppState, name: str, key: str, *, record: bool = True) -> None:
    rule = rules(state)[name]
    retry = _limiter(state).hit(name, key, rule.per_minute, record=record)
    if retry is None:
        return
    state.metrics.rate_limited.labels(name).inc()
    log.warning("rate limit exceeded", extra={"limit": name, "key_kind": rule.key})
    raise HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"rate limit exceeded: {rule.per_minute} requests per minute ({name})",
        headers={"Retry-After": str(math.ceil(retry))},
    )


def account_key(email: str) -> str:
    return email.strip().lower()


def check_login_account(state: AppState, email: str) -> None:
    """429 if this e-mail already had too many failed logins this minute (from any address)."""
    _check(state, "login_account", account_key(email), record=False)


def count_failed_login(state: AppState, email: str) -> None:
    rule = rules(state)["login_account"]
    _limiter(state).hit("login_account", account_key(email), rule.per_minute)


def limit(name: str) -> Callable[..., Any]:
    """A route dependency enforcing the named limit."""
    if name in ("login", "refresh"):

        async def by_ip(request: Request, state: State) -> None:
            _check(state, name, client_ip(request) or "unknown")

        return by_ip

    async def by_user(
        state: State, principal: Annotated[Principal, Depends(current_principal)]
    ) -> None:
        _check(state, name, str(principal.user_id))

    return by_user
