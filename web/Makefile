.PHONY: install lint test fmt build check-generated e2e lighthouse serve

export NEXT_TELEMETRY_DISABLED := 1
E2E_PORT ?= 3100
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

# Lighthouse >= 90 for performance and accessibility on / and /login (NFR-27). Starts its own server;
# the reports go to lighthouse-report/.
lighthouse: build
	CHROME_PATH="$(CHROME_PATH)" node scripts/lighthouse.mjs --serve $(E2E_PORT)
