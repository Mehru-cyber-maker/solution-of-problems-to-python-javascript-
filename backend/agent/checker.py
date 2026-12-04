"""Citation and number checker (FR-44, metric M-10).

Rules, applied to the analysis (and to chat answers):

1. Every citation (``msg:<stream id>``, ``R<n>``, ``alert``) must resolve in the ledger.
2. Every finding must cite at least one source, and every number in its claim must equal a value in
   the sources it cites (or the alert), after rounding to the decimals written; ``97%`` may quote
   ``0.97``. List lengths count as values ("3 endpoints").
3. Numbers in free text (summary, rationale, chat answers) must equal a value somewhere in the
   ledger.
4. Every IPv4 address must appear in the evidence.

Not checked as numbers: citations, UUIDs, dates and clock times, hex, version-like and
identifier-embedded digits (``GPS_RAW_INT``, ``iat_std_1s``). ``0`` and ``1`` are always allowed.
The graph allows one revision with the problems as feedback; whatever still fails is flagged in the
report (never silently dropped).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from agent.ledger import Ledger

CITE_ITEM = r"(?:msg:\d+-\d+|R\d+|alert)"
CITATION_RE = re.compile(rf"\[\s*{CITE_ITEM}(?:\s*[,;]\s*{CITE_ITEM})*\s*\]")
CITE_ITEM_RE = re.compile(CITE_ITEM)
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
DATETIME_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?)?\b"
    r"|\b\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?\b"
)
HEX_RE = re.compile(r"\b0x[0-9a-fA-F]+\b")
# A sentence-ending dot after an address is punctuation, not part of the number.
IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
NUMBER_RE = re.compile(r"(?<![\w.:/-])([-+]?\d{1,3}(?:,\d{3})+|[-+]?\d+)(\.\d+)?(%?)(?![\w])")
ALWAYS_OK = {0.0, 1.0}


@dataclass
class CheckResult:
    problems: list[str] = field(default_factory=list)
    citations: int = 0
    numbers: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "problems": self.problems,
            "citations": self.citations,
            "numbers": self.numbers,
        }


def citations_in(text: str) -> list[str]:
    return [m for block in CITATION_RE.findall(text) for m in CITE_ITEM_RE.findall(block)]


def _strip(text: str) -> str:
    for rx in (CITATION_RE, UUID_RE, DATETIME_RE, HEX_RE):
        text = rx.sub(" ", text)
    return text


def numbers_in(text: str) -> list[tuple[float, int, bool, str]]:
    """(value, decimals written, is percent, raw) for each standalone number."""
    text = IPV4_RE.sub(" ", _strip(text))
    out = []
    for m in NUMBER_RE.finditer(text):
        whole, frac, pct = m.group(1), m.group(2) or "", m.group(3)
        raw = whole + frac + pct
        value = float(whole.replace(",", "") + frac)
        out.append((value, len(frac) - 1 if frac else 0, bool(pct), raw))
    return out


def _matches(value: float, decimals: int, percent: bool, allowed: Iterable[float]) -> bool:
    if abs(value) in ALWAYS_OK:
        return True
    tol = 0.5 * 10**-decimals + 1e-9
    for v in allowed:
        candidates = (v, v * 100) if percent else (v,)
        if any(abs(c - value) <= tol for c in candidates):
            return True
    return False


class Checker:
    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger

    def _check_citations(self, cites: Sequence[str], where: str, res: CheckResult) -> None:
        for c in cites:
            res.citations += 1
            if self.ledger.resolve(c) is None:
                res.problems.append(f"{where}: citation {c!r} does not match any evidence")

    def _check_numbers(self, text: str, allowed: set[float], where: str, res: CheckResult) -> None:
        for value, decimals, percent, raw in numbers_in(text):
            res.numbers += 1
            if not _matches(value, decimals, percent, allowed):
                res.problems.append(
                    f"{where}: the number {raw} is not in the cited evidence "
                    "(quote values exactly as the tools returned them)"
                )
        known_ips = self.ledger.ips()
        for ip in IPV4_RE.findall(_strip(text)):
            if ip not in known_ips:
                res.problems.append(f"{where}: the address {ip} does not appear in the evidence")

    def check_text(
        self,
        text: str,
        where: str,
        res: CheckResult | None = None,
        extra_numbers: set[float] | None = None,
    ) -> CheckResult:
        res = res or CheckResult()
        self._check_citations(citations_in(text), where, res)
        self._check_numbers(text, self.ledger.numbers() | (extra_numbers or set()), where, res)
        return res

    def check_analysis(self, analysis: dict[str, Any]) -> CheckResult:
        res = CheckResult()
        for i, f in enumerate(analysis.get("findings") or [], start=1):
            claim = str(f.get("claim", ""))
            cites = [str(c) for c in f.get("citations") or []] + citations_in(claim)
            where = f"finding {i}"
            if not cites:
                res.problems.append(f"{where}: no citation (cite msg:<id>, R<n> or alert)")
            self._check_citations(cites, where, res)
            self._check_numbers(claim, self.ledger.cited_numbers(cites), where, res)
        if not analysis.get("findings"):
            res.problems.append("analysis: no findings (each finding needs evidence)")
        for key in ("summary", "rationale"):
            self.check_text(str(analysis.get(key, "")), key, res)
        return res

    def check_answer(self, answer: str, question: str = "") -> CheckResult:
        """A chat answer; numbers the analyst wrote in the question may be repeated."""
        asked = {v for v, *_ in numbers_in(question)}
        res = self.check_text(answer, "answer", extra_numbers=asked)
        new_facts = [
            v for v, *_ in numbers_in(answer) if v not in asked and abs(v) not in ALWAYS_OK
        ]
        if new_facts and not res.citations:
            res.problems.append("answer: states numbers without citing evidence")
        return res
