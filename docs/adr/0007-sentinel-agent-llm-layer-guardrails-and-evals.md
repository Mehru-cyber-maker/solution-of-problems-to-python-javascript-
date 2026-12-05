# ADR-0007: Sentinel agent — LLM layer, graph, guardrails, run records and the eval set

- Status: Accepted (2026-12-04, Phase 5). The project owner approved the plan; options A/A/A were
  chosen for the LLM layer, the eval cases and the server-side refusal fallback.
- Context: Phase 5 builds the LangGraph agent. CLAUDE.md fixes the rules: approval-only actions,
  a block target taken from the evidence, untrusted data, cited numbers, step and token limits, a
  deterministic fallback, Anthropic or Ollama. It does not fix how the LLM is called, how far the
  model's freedom goes inside the graph, how runs are recorded and deduplicated, how cost is
  tracked, or how "expected decisions" for the eval set are obtained.

## Decision
1. **Our own `LlmClient` interface; LangGraph only for the graph.** Providers:
   - `AnthropicLlm`: the official `anthropic` SDK, async. Adaptive thinking with an explicit
     `ANTHROPIC_EFFORT`, `tool_choice: auto`, structured outputs for the analysis JSON, and
     prompt caching (system prompt, then automatic). The assistant's raw content blocks are
     passed back unchanged.
   - `OllamaLlm`: plain HTTP `POST /api/chat`.
   - `ScriptedLlm`: deterministic, for the tests and the eval.

   `FallbackLlm` tries `LLM_PROVIDER`, then `LLM_FALLBACK`. A provider that is unavailable is
   skipped for `LLM_PROVIDER_COOLDOWN_S`, so one outage costs one timeout. A refusal is final: the
   request is not re-sent to another provider. `GuardedLlm` scrubs every request before it leaves
   the process: secret values from the environment, URL passwords, and e-mail addresses.
2. **Server-side refusal fallback on by default** (beta `server-side-fallback-2026-07-01`,
   `fallbacks: "default"`). If the model declines, the API re-runs the request on its fallback
   model. A refusal that survives degrades the run to the deterministic report.
   `ANTHROPIC_SERVER_FALLBACK=off` disables it.
3. **A fixed graph with bounded model freedom.**
   - Investigation: `receive_alert → gather_evidence → analyze → decide → [request_approval] →
     write_report`.
   - `gather_evidence` always makes the 5 baseline calls in code: evidence packets, 5 s of context
     packets, 60 s stats, model re-score, similar incidents. It then lets the model make at most
     `AGENT_MAX_EXTRA_TOOL_CALLS` read-only calls. `block_sender` and `generate_report` are never
     offered to the model, and a call to them is refused with a guardrail step.
   - `analyze` is a fresh request with no tools, so the model sees exactly the evidence ledger.
   - Chat: `receive_question → answer (read-only tool loop) → check_answer`.
4. **Code decides; the model recommends** (`agent/decide.py`). None of the checks below read
   model text.
   - `block_sender` stands only if all of these hold:
     - the alert is an attack;
     - its score reaches the active threshold;
     - the alert's evidence packets include a sender that is not a configured drone or GCS
       endpoint;
     - the checker has no unresolved problem.
   - `dismiss` stands only if every evidence packet comes from a configured endpoint. It changes no
     alert status.
   - Without a model analysis (outage, budget, refusal) the decision is `monitor`.

   The block target is computed by the Phase 4 `block_sender` tool from the evidence packets.
   Consequence for prompt injection: the most an injected instruction can achieve is a more
   conservative `monitor`. It cannot change the target, cause a state change, or dismiss an alert
   that has an unknown sender.
5. **Evidence ledger and checker.**
   - Every tool result gets a ref (`R1`, `R2`, …; `alert`). It is shown to the model as JSON
     inside `<untrusted_data>` blocks, with `<` and `>` escaped and control characters stripped.
   - Citations are `[msg:<stream id>]`, `[R<n>]` and `[alert]`.
   - Numbers in a finding must match the sources it cites, at the precision written. Numbers in
     free text must match any ledger value.
   - IP addresses must appear in the evidence.
   - One revision with the problems as feedback; anything still unresolved is flagged in the
     report, never dropped.
6. **Budgets.**
   - A step is one LLM call or one model-requested tool call; baseline calls made by code do not
     count. Tokens count input, output and cache tokens.
   - The admin settings `agent.max_steps` / `agent.token_budget` override the environment.
   - The budget is checked before each call, so one call's input can overshoot it.
   - Reaching either limit degrades the run to the deterministic report.
7. **Run records** (migration 0002, `agent_runs`).
   - Each row holds: mode, trigger, status, decision, provider/model, token counts, `cost_usd`,
     `degraded_reason`, the checker result, `report_id`, and the chat question and answer.
   - A partial unique index allows one *automatic* investigation per alert. The trigger reads
     `mav:alerts` with its own consumer group `agent` and inserts the run row in the batch
     transaction. It spawns the run only after commit and ack, so a redelivered alert never starts
     a second run. Manual runs (`POST /api/agent/runs`) are not deduplicated.
   - `AGENT_CONCURRENCY` bounds parallel runs.
   - Runs left `running` by a crash are marked `failed` after 15 min, and their alerts reopened.
8. **Cost per investigation.**
   - A built-in list-price table (USD per million tokens, as of 2026-11) can be overridden with
     `LLM_PRICES_JSON`. A model with no known price is reported as "price unknown", never guessed.
     Ollama and scripted runs cost $0.
   - The cost line appears in the report's Investigation section, in the run row and in the final
     step.
9. **Eval set from labels, not from the agent.**
   - 20 alerts are recorded by running the ML engine over the committed mini recording. Expected
     decisions come from the attack labels and the evidence endpoints (see
     `backend/agent/evals/README.md`).
   - Offline modes run in CI: a rule-based reference analyst (must score 100 %) and the no-LLM
     baseline (must never block).
   - The live mode calls the configured LLM; run it when `PROMPT_VERSION` changes.

## Consequences
- The agent depends on two SDK surfaces (`anthropic`, `langgraph`) and not on LangChain's model
  wrappers. Swapping providers needs one class.
- Server-side fallback is a beta feature. If the API changes it, `ANTHROPIC_SERVER_FALLBACK=off`
  keeps Sentinel working, and a surviving refusal degrades safely either way.
- Strict tool-input schemas are not sent to the API. Tool arguments are validated by the Pydantic
  models before any tool runs, and invalid calls are returned to the model as errors.
- A run can overshoot the token budget by one request's input. The report shows the real usage.
- A crash between committing an automatic run row and spawning it leaves the alert un-investigated
  for up to 15 minutes, until recovery marks the run failed. An analyst can start a manual run at
  any time.
- The reference analyst's perfect score is a pipeline regression check, not a model-quality
  claim. Its rules were written knowing the simulated attacks. The model's quality (M-9) comes
  only from `make eval-live`, which needs an API key and costs money, so it is not part of CI.
- The `dismiss` cases were recorded at a lowered threshold (xgb 0.3), because at its own threshold
  the mini model raises no false positive whose evidence comes only from configured endpoints.
