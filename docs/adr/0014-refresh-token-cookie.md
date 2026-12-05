# ADR-0014: The web UI keeps its refresh token in an httpOnly, SameSite=Strict cookie

- Status: Accepted (2026-12-05). The project owner approved this as option 1 of the Phase 8c-2 plan
  (branch `phase-8c-backend`, based on `phase-8c-pages`). It completes the deferral in ADR-0011.
- Context: ADR-0011 kept both tokens in page memory, so a reload signed the user out. NFR-14 asks for a
  short-lived access token (≤ 15 min) plus a rotating refresh token. CLAUDE.md asks for secrets that page
  scripts cannot read where possible. Scripts (the e2e harness, the CLI, the agent eval runner) already send
  the refresh token in the JSON body and must keep working. The web UI is at `CORS_ORIGIN`
  (`http://localhost:3000`) and the API at `http://localhost:8000`. Ports do not count for SameSite, so these
  are the same site.

## Decision
1. **Opt in per login.** `POST /api/auth/login` with `"refresh_in_cookie": true` sets the refresh token as the
   cookie `sentinel_refresh` and returns `"refresh_token": null` in the body, so page scripts never see it. The
   cookie is:
   - `HttpOnly`;
   - `SameSite=Strict`;
   - `Path=/api/auth`, so it is sent to the auth endpoints only;
   - `Secure` (switch: `REFRESH_COOKIE_SECURE`, default true; browsers accept Secure cookies from
     `http://localhost`);
   - `Max-Age` = the refresh lifetime.

   Without the flag, login answers as before (the token in the body).
2. **Refresh reads the body first, then the cookie.** A body with `refresh_token` is the script path and works
   as before. With no token in the body:
   - the cookie is rotated, under the same rules (rotation on every use; reuse of a rotated token revokes the
     whole session and is audited);
   - the new token goes back in the cookie.

   Every failed cookie refresh answers 401 and clears the cookie. A cookie refresh from an `Origin` other
   than `CORS_ORIGIN` gets 403, before the token is touched.
3. **Logout clears the cookie** as well as revoking the session.
4. **The access token stays in memory.** The web client sends it as `Authorization: Bearer`. After a reload,
   the page calls refresh once (`credentials: "include"`) to get a new one, so the user stays signed in for
   the refresh lifetime.

## Consequences
- **CSRF:** a cross-site page cannot make the browser send the cookie (SameSite=Strict). A same-site attacker
  is refused by the Origin check, and the refresh answer is readable only from the web origin (CORS with
  credentials). Every other endpoint authenticates with the bearer header, never the cookie, so a cookie
  sent along gives them nothing.
- **XSS:** script injected into the page can still call refresh and get an access token while it runs. It
  cannot take the refresh token away to use elsewhere. Reports and packet data are rendered as text only
  (ADR-0013), which keeps that surface small.
- **Deployment:** the web UI and the API must stay on the same site (localhost, or one registrable domain).
  A different site would need `SameSite=None`, which this project does not allow.
- **API change:** `TokenOut.refresh_token` is now nullable, `RefreshIn.refresh_token` optional, and `LoginIn`
  has `refresh_in_cookie`. Existing clients are unaffected; the typed web client was regenerated.
- **Tests:** in `backend/tests/test_auth.py`, cookie attributes, rotation and reuse through the cookie,
  foreign-origin refusal, the body taking precedence over the cookie, logout clearing the cookie, and the
  config switch. The permission matrix now tells a public route's own 401 (refresh without a token) from the
  auth guard's Bearer challenge. `web/e2e-live/live.spec.ts` checks the cookie's attributes in a real
  browser against the real backend, plus rotation on reload and removal on sign-out.
