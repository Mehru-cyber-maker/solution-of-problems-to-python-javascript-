# Final report: draft outline

A chapter-by-chapter plan for the final-year report. For each chapter it lists the questions the chapter
answers, the evidence already in this repository, and the figures to include. Every number in the report
should come from `docs/evaluation.md` (offline: model `xgb-2026-12-05-1ce0`; end to end: run
`e2e-20261205T190444Z-a4dd`), so a reader can trace each one to a committed result file.

Suggested length: about 12,000 words without appendices. Word counts per chapter are a guide only.

## Abstract (250 words)

- The problem: MAVLink, the common drone ↔ ground-station protocol, is unauthenticated by default.
- What was built: an inline sensor that detects attacks with ML, an LLM analyst that explains each one with cited
  evidence, and human-approved blocking.
- The headline results, from `docs/evaluation.md`:
  - every one of 160 live attack runs (8 types × 20) was detected with the correct type;
  - worst-type p95 latency was 180 ms, against a 500 ms target;
  - there were 0 false alarms in 10 min of normal flight;
  - offline macro-F1 is 0.980, against 0.425 for the rule baseline.
- The main limitation: the traffic is simulated.

## 1. Introduction (1,000)

- Motivation: drones and their ground stations trust every packet they receive; give one concrete scenario (a force-disarm command from an unknown sender).
- Aim and objectives: copy them from `docs/requirements.md` §2 and §9 (success metrics M-1 to M-17).
- Contributions: (1) an inline, fail-open MAVLink proxy that can enforce blocks; (2) one feature
  implementation shared by training and serving; (3) an agent whose only state-changing action is a request
  that a human must approve; (4) an end-to-end evaluation harness that measures each requirement.
- Scope: MAVLink-level attacks in PX4 SITL only; RF, hardware and firmware threats are background only (CLAUDE.md "Safety and scope").
- Report structure.

## 2. Background and literature review (2,000)

The repository holds no literature. Search for these topics, read the sources, and cite only sources you have
read yourself:

- MAVLink v1/v2 message format, signing, and why signing is rarely deployed (protocol specification; PX4 and
  ArduPilot documentation).
- Known attacks on UAV command links: injection, replay, DoS, spoofing, GPS manipulation (survey papers on UAV
  security).
- Intrusion detection for UAVs and CAN/IoT networks: rule-based vs. anomaly vs. supervised; public datasets and
  why they did not fit (`docs/dataset_card.md` explains why the dataset was generated).
- Tree ensembles and SHAP explanations for intrusion detection; evaluation pitfalls (random row splits leak
  adjacent windows, unrealistic base rates).
- LLM agents in security operations: tool use, hallucination, prompt injection through untrusted data, and
  human-in-the-loop control.
- Gap: no system combines inline enforcement, per-alert explanations with evidence, and human approval for
  MAVLink.

## 3. Requirements and methodology (1,500)

- Stakeholders, use cases, functional and non-functional requirements: `docs/requirements.md` (65 FR, 34 NFR,
  17 metrics, each traced to a phase and a test; `make check-docs`).
- Development method: ten phases, each with acceptance criteria (`PROMPTS.md`), its own branch and PR, CI, and
  ADRs for decisions (`docs/adr/0001` to `0018`). Progress is logged in `docs/progress.md`.
- Threat model: `docs/drone-anatomy.md` (components → threats → MAVLink messages → detection → mitigations).
  The threat model of Sentinel itself (STRIDE) is in `docs/requirements.md` §10.
- Evaluation method, defined before the results were known:
  - a run-level, time-aware split with held-out seeds (ADR-0004);
  - a rule baseline;
  - per-class metrics, false alarms per hour, and detection latency;
  - the end-to-end harness (ADR-0010).

## 4. Design (1,500)

- Architecture: the five views in `docs/architecture.md` (context, containers, data flow, sequence, deployment).
- Key decisions and their alternatives:
  - an inline proxy, not a passive sniffer (ADR-0003);
  - contracts as JSON Schemas (ADR-0001);
  - built-in TreeSHAP (ADR-0005);
  - sliding windows from integer hop indices (ADR-0009);
  - approvals, transactional outbox, Redis ACLs (ADR-0008);
  - the agent's guardrails (ADR-0007, ADR-0016).
- Security design: roles, JWT and refresh cookie (ADR-0014), an append-only audit log, rate limits, and
  per-service Redis ACLs.
- Figures:
  - the container diagram;
  - the alert → approval → block sequence;
  - the agent graph (all from `docs/architecture.md`).

## 5. Implementation (2,000)

One section per service. For each: its responsibility, its interesting code, and how it is tested.

| Section | Code | Tests |
|---|---|---|
| Sensor proxy | `sensor/sensor/proxy.py`, `publisher.py`, `metrics.py` | `sensor/tests/` (66) |
| Attack simulator and its safety guard | `attacks/attacks/guard.py`, `runner.py`, `scenarios/` | `attacks/tests/` (128) |
| Features and models | `common/dronenet_common/features.py`, `physics.py`; `ml/ml/rules.py`, training and inference | `common/tests/` (181), `ml/tests/` (120) |
| Backend and approvals | `backend/app/approvals.py`, `consumers.py`, `live.py` | `backend/tests/` (339) |
| Sentinel agent | `backend/agent/graph.py`, `decide.py`, `checker.py`, `untrusted.py`, `fallback.py` | `backend/tests/agent/`, eval set `backend/agent/evals/` |
| Web dashboard | `web/src/` (airspace, alerts, anatomy), Web Worker data path | `web` unit (166), Playwright on mock data and against the real stack |
| Evaluation harness and demo | `e2e/e2e/` | `e2e/tests/`, `make demo-smoke` in CI |

Include two short code listings at most: the fail-open forward path, and `decide`'s refusal rules.

## 6. Results (1,500)

Report the results without interpreting them; Chapter 7 interprets them. Copy the tables from `docs/evaluation.md`:

- offline targets M-1 to M-6, per-class precision/recall/F1/ROC-AUC, the baseline comparison, confusion matrices
  and ROC curves (`docs/img/eval/`);
- false alarms per hour with the 95 % upper bound (0.34 / h, bound 1.59, over 2.985 h);
- generalisation to unseen parameter sets and unseen attack types;
- end-to-end detection per attack type, latency per hop (`docs/img/eval/e2e_latency.png`), blocks, resilience, load;
- agent results: 230/230 reports passed the checker; on the eval set, the reference analyst scored 100 % and the no-LLM baseline 27 %.

## 7. Evaluation and discussion (1,500)

- Requirements met and not met, with the reason for each. Include the fast-path rule (b) offline p95 of 979 ms:
  it is bounded by the 1 Hz GCS heartbeat.
- The Phase 7 → 9-2 story: what the first e2e run missed, why, and how it was fixed without tuning on the test set.
  - `spoofed_sysid` detection went from 3/20 to 20/20.
  - Worst-type p95 went from 2,110 ms to 180 ms.
  - The main cause was test traffic that did not look like PX4's (`docs/evaluation.md`, *Phase 9-2: before and after*).
- Trade-offs: the final model is slightly worse offline (macro-F1 0.989 → 0.980) and better live. Generalisation to an
  unseen flood got worse (0.532 → 0.358).
- Threats to validity:
  - all traffic is synthetic;
  - everything runs on one host;
  - the analyst is the offline reference provider (no live-LLM eval yet);
  - the evaluation was designed by the same person who built the system.

## 8. Limitations (700)

- No recorded PX4 SITL or real flight traffic was used for training or evaluation.
- The live-LLM eval (M-9, M-11) has not been run; it needs an API key.
- The inline proxy is a single point of failure for the link. It fails open, but a crashed proxy still drops packets until it restarts.
- Blocks are matched by IP, port and sys_id; an attacker who changes port gets a new alert and a new request.
- Out of scope: RF, hardware and firmware attacks; MAVLink 2 signing is the real prevention.

## 9. Legal, social, ethical and professional issues (700)

- Dual use: the simulator can only send to localhost or the compose subnet. A tested guard enforces this, together with rate and duration caps and a kill switch. RF and firmware attacks appear only as documentation.
- Human oversight: the AI never acts alone. Every approval and rejection is audited with its actor and reason. Approvals and blocks expire.
- Data protection: no personal data is processed. Packet data sent to an LLM provider is simulation data, wrapped as untrusted; secrets come only from the environment.
- Accessibility: WCAG AA contrast; colour is never the only signal; reduced motion; a 2D fallback.
- Professional conduct: honest reporting of every result, including the ones that missed their target (BCS Code of Conduct).

## 10. Conclusion and future work (600)

- Restate the aim and the results against M-1 to M-17.
- Future work:
  - train and evaluate on recorded PX4 SITL and real flight logs;
  - deploy MAVLink 2 signing alongside detection;
  - run the live-LLM evaluation, with a larger and independent eval set;
  - deploy the sensor on a companion computer;
  - correlate alerts across several drones;
  - support adaptive attackers who change endpoints.

## Appendices

- A. Requirements traceability matrix (`docs/requirements.md` §12).
- B. ADR index (`docs/adr/`).
- C. Dataset card (`docs/dataset_card.md`) and model card (`ml/model_card.md`).
- D. Full evaluation report (`docs/evaluation.md`) and the e2e result file.
- E. Agent eval reports (`docs/evals/`).
- F. User guide: `README.md`, `docs/demo.md`, `docs/demo-fallback.md`.
- G. Senior review and its fixes (`docs/review.md`).
