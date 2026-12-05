# ADR-0013: Dashboard pages — an in-browser mock backend, one mock timeline, PDFs in the browser, and 8c in two parts

- Status: Accepted (2026-12-05). The project owner chose options 1, 1, 1, 1 below when Phase 8c was planned
  (branch `phase-8c-pages`, based on `phase-8b-airspace`).
- Context: Phase 8c builds the Network Graph, Alerts + Agent panel, Forensics/Replay and Reports pages
  (FR-51, FR-54, FR-55, FR-58; citations FR-44). The whole UI must also run on mock data with no backend
  (FR-52), and these pages are not read-only: an admin approves or rejects blocks, renews or lifts them, and
  changes alert status; an analyst requests blocks and chats with Sentinel. CLAUDE.md does not say:
  - how mock mode answers REST calls that change state, and keeps the answers consistent with the live feed;
  - how a report becomes a PDF;
  - where the refresh token lives once the pages talk to the real backend (ADR-0011 kept tokens in memory and
    deferred the cookie to 8c);
  - whether the real-backend wiring lands in the same pull request as the pages.

## Decision
1. **A stateful mock backend in the browser, behind one API interface.** `web/src/lib/api/sentinel.ts`
   defines `SentinelApi` with the backend's OpenAPI types (`AlertOut`, `ApprovalOut`, `BlockOut`,
   `ReportOut`, …). Pages call only this interface. In mock mode `MockServer`
   (`web/src/lib/data/mock/server.ts`) implements it with the same rules as `backend/app/approvals.py`:
   - admin only for approve, reject, renew and unblock; a reason of 3–500 characters for every decision;
   - four-eyes: whoever requested a block cannot approve it (HTTP 403);
   - a configured drone or GCS endpoint is never blocked; the target comes from the alert's evidence packets;
   - approvals expire after 15 min (the alert goes back to open), blocks after 1 h; `_settle_alert` is ported;
   - a status change on an alert that is awaiting approval is refused (409); lists are newest first, at most 500.
   `server.test.ts` validates every response against the backend's `openapi.json` components, so the mock
   cannot drift from the real API. Mock state is in memory, per tab, and resets on reload.
2. **One mock timeline for the feed and the server.** In mock mode the live feed and `MockServer` share one
   `MockTimeline` that starts five 60 s cycles before sign-in. The server can answer history queries (alerts,
   runs, reports, messages) for the last five minutes. The feed starts reading at sign-in, so the first attacks
   still arrive about 6, 21, 36 and 50 s later. What people change goes back into the feed as an overlay
   (`web/src/lib/data/mock/overlay.ts`), sent to the worker as `mock-overlay` and `mock-inject` messages:
   - an approved block drops that sender's frames from the moment it is approved, and an episode whose attacker
     is blocked when it starts raises no alert and starts no investigation (the attack visibly stops);
   - a status set by a person sticks, even when the script would move the alert later;
   - chat answers and status changes reach the page as `agent_steps` / `alerts` on the feed, the same path the
     backend's `/ws/live` uses.
3. **PDFs are built in the browser with `@react-pdf/renderer` (4.9.2, pinned), loaded on demand.** The report
   Markdown is parsed once (`web/src/lib/reports/markdown.ts`: headings, paragraphs, tables, lists, quotes)
   and rendered as text nodes only, both on the page and in the PDF. It is never parsed as HTML, because a
   report quotes untrusted packet data. The PDF uses the built-in Helvetica and Courier fonts, so characters
   outside Latin-1 are replaced. The library is about 0.44 MB gzipped and loads only when someone clicks
   "Download PDF". It needs no backend change and works in mock mode.
4. **8c ships as two pull requests.** 8c-1 (this ADR): the five pages on mock data, with e2e and accessibility
   tests. 8c-2: a REST client that implements `SentinelApi` against the backend, the refresh token in an
   httpOnly `SameSite=Strict` cookie (its own ADR), an offline banner, and e2e against the real stack. Until
   8c-2 is merged, these pages show "available with the backend in Phase 8c-2" in live mode.

Also part of this phase (follow from CLAUDE.md, not separate choices):
- Network graph: `react-force-graph-3d` 1.29.3 (pinned; it uses the app's single copy of three.js), loaded only
  for the 3D view. The 2D view is SVG. A flagged sender is red **and** an octahedron or triangle with a ⚠ label.
  A node list beside the graph carries the same information for keyboards and screen readers.
- Forensics: the window around an alert (its end clamped to now) is replayed in the airspace view through a
  `ReplayScope`, which has its own store and pipeline and is fed by `createReplaySource` instead of the live feed.
  Alerts replay as they were raised. The investigation steps arrive at the time they were taken and are shown
  under the replay up to the current position. Seeking or restarting rebuilds the scope.
- Citations (`msg:<id>`) are buttons that open the packet inspector, except inside a `<summary>`, which is
  already interactive and where they stay text.

## Consequences
- The mock data is display data: nothing is sent anywhere, and no attack parameter comes from the UI.
- Mock state does not survive a reload or a second tab: each tab has its own server and timeline. In the demo, an
  approval made in one tab is not visible in another.
- In mock mode, four-eyes can only be shown with a request the admin made themselves, because both demo users
  share the tab's server. Blocks the agent requests can be approved by the admin. The analyst path (request,
  but no approve button) is covered by its own test.
- Mock mode has no PCAP files. The Forensics page says so; 8c-2 lists and downloads the sensor's PCAPs through
  pre-signed URLs.
- PDFs use built-in fonts only: non-Latin-1 text (for example a STATUSTEXT in another script) appears as `?`
  in the PDF. The page shows it unchanged.
