"""``LLM_PROVIDER=reference``: the rule-based reference analyst as an offline provider.

The same analyst the offline eval scores (``agent/evals/reference.py``), behind the provider
interface. Phase 7's end-to-end run and key-less demos use it. It sees exactly what a language
model would see, goes through the same scrubber, ledger, citation checker and guardrails, and its
block requests still wait for an admin's approval. Reports and ``agent_runs`` name it (provider
``reference``, model ``reference-1``) so it is never mistaken for a language model. It costs
nothing.

Unlike the test-only ``ScriptedLlm``, it keeps no record of the requests (it runs inside a
long-lived backend).
"""

from __future__ import annotations

from agent.evals.reference import reference_script
from agent.llm.base import LlmRequest, LlmResponse


class ReferenceLlm:
    name = "reference"

    async def complete(self, req: LlmRequest) -> LlmResponse:
        return reference_script(req, 0)
