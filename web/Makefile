.PHONY: install lint test fmt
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
