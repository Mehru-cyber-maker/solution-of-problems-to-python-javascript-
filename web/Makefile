.PHONY: install lint test fmt build build-live check-generated e2e e2e-live lighthouse serve demo-video demo-web

export NEXT_TELEMETRY_DISABLED := 1
E2E_PORT ?= 3100
# Real-stack e2e (Phase 8c-2): web UI, backend and the stack driver's ready endpoint.
E2E_LIVE_PORT ?= 3300
E2E_VIDEO_PORT ?= 3200
E2E_LIVE_API_PORT ?= 18080
E2E_LIVE_STATE_PORT ?= 18081
PYTHON ?= python
# Chromium for Lighthouse: the one Playwright uses (preinstalled in the cloud container; run
# `npx playwright install chromium` elsewhere). Override with CHROME_PATH=/path/to/chrome.
CHROME_PATH ?= $(shell node -e "console.log(require('playwright').chromium.executablePath())" 2>/dev/null)

node_modules: package.json package-lock.json
	npm ci
	@touch node_modules
install: node_modules
lint: node_modules
	npm run lint
	npm run typecheck
test: node_modules
	npm test
fmt: node_modules
	npm run fmt

# Generated files (contract types, mock flight, drone.glb, headline figures) match their generators.
check-generated: node_modules
	npm run check:generated

# Production build in mock mode: the e2e and Lighthouse checks always run against it (FR-52).
build: node_modules
	NEXT_PUBLIC_DATA_SOURCE=mock npm run build

serve: build
	node scripts/serve-standalone.mjs $(E2E_PORT)

# Playwright on mock data (navigation, mock mode, 2D fallback, landing, axe). Starts its own server.
e2e: build
	E2E_PORT=$(E2E_PORT) npx playwright test --trace off

# Production build in live mode, in .next-live so it never replaces the mock build above.
build-live: node_modules
	NEXT_DIST_DIR=.next-live NEXT_PUBLIC_DATA_SOURCE=live \
		NEXT_PUBLIC_API_URL=http://127.0.0.1:$(E2E_LIVE_API_PORT) \
		NEXT_PUBLIC_WS_URL=ws://127.0.0.1:$(E2E_LIVE_API_PORT)/ws/live npm run build

# Playwright against the real stack (playwright.live.config.ts): Redis and the backend as local processes
# (python -m e2e.webstack) with one seeded attack. Needs redis-server and PostgreSQL 16 with pgvector:
# set E2E_DATABASE_URL or TEST_DATABASE_URL (a throw-away database is created and dropped).
e2e-live: build-live
	PYTHON=$(PYTHON) E2E_LIVE_PORT=$(E2E_LIVE_PORT) E2E_LIVE_API_PORT=$(E2E_LIVE_API_PORT) \
		E2E_LIVE_STATE_PORT=$(E2E_LIVE_STATE_PORT) npx playwright test -c playwright.live.config.ts --trace off

# Lighthouse >= 90 for performance and accessibility on / and /login (NFR-27). Starts its own server;
# the reports go to lighthouse-report/.
lighthouse: build
	CHROME_PATH="$(CHROME_PATH)" node scripts/lighthouse.mjs --serve $(E2E_PORT)

# Demo-day fallback video (Phase 10, docs/demo-fallback.md plan B): a captioned walkthrough on mock data, recorded
# by Playwright to demo-video/sentinel-demo.webm (not committed).
demo-video: build
	E2E_VIDEO_PORT=$(E2E_VIDEO_PORT) npx playwright test -c playwright.video.config.ts --trace off
	@echo "video: $(CURDIR)/demo-video/sentinel-demo.webm"

# The live web UI for `make demo` (local stack: backend on 127.0.0.1:8000): a live-mode build in .next-live, served on
# 127.0.0.1:3000. Use the same host name for both, or the refresh cookie is cross-site.
DEMO_API_PORT ?= 8000
demo-web:
	$(MAKE) build-live E2E_LIVE_API_PORT=$(DEMO_API_PORT)
	NEXT_DIST_DIR=.next-live node scripts/serve-standalone.mjs 3000
