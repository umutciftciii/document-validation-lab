.DEFAULT_GOAL := help
.PHONY: help setup lint typecheck test build secrets audit security check format

help: ## Komutları listele
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "%-10s %s\n", $$1, $$2}'

setup: ## Bağımlılıkları kilit dosyalarından kur
	uv sync --locked --all-packages
	pnpm install --frozen-lockfile

format: ## Python kodunu biçimlendir
	uv run ruff format .
	uv run ruff check --fix .

lint: ## Biçim ve lint denetimi
	uv run ruff format --check .
	uv run ruff check .
	pnpm lint

typecheck: ## Tip denetimi; TypeScript tiplerini sözleşmeden üretir
	uv run mypy
	pnpm typecheck

test: ## Birim ve sözleşme testleri
	uv run pytest
	pnpm test

build: ## Web derlemesi
	pnpm build

secrets: ## Git geçmişinde gizli anahtar ara
	scripts/check_secrets.sh

audit: ## Lisans ve zafiyet denetimi
	@mkdir -p .tools
	uv run python scripts/check_licenses.py --python --node
	uv export --locked --all-packages --no-emit-workspace --format requirements-txt --quiet --output-file .tools/requirements.txt
	uv run pip-audit --requirement .tools/requirements.txt --disable-pip --require-hashes
	pnpm audit --audit-level high

security: secrets audit

check: lint typecheck test build security ## Public CI'ın çalıştırdığı her şey
