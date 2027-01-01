.DEFAULT_GOAL := help
.PHONY: exam-engines ocr-benchmark smoke help setup lint typecheck test build secrets audit security check format up down stack-test samples

help: ## Komutları listele
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "%-14s %s\n", $$1, $$2}'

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

up: ## Yerel ortamı aç (http://localhost:3000, http://localhost:8000/readyz)
	python3 scripts/dev_env.py
	docker compose up --build --detach --wait

down: ## Yerel ortamı kapat; veriler birimlerde kalır
	docker compose down

stack-test: ## Compose testleri; geçici ayrı ortam açar, sonunda siler
	uv run pytest -m stack tests/stack

smoke: ## Açık ortamda curl ile tam akış: make smoke FILE=samples/01-klasik-sade.pdf
	scripts/smoke.sh $(FILE)

ocr-benchmark: ## Yerel OCR karşılaştırması; rapor ocr-sonuc/ klasörüne yazılır
	docker build --file tests/ocr_benchmark/Dockerfile --tag docflow-ocr-benchmark .
	mkdir -p ocr-sonuc
	docker run --rm --network none --volume "$(CURDIR)/ocr-sonuc:/out" docflow-ocr-benchmark --output /out

exam-engines: ## Sınav için ürünün okuma modellerini ve model servisini hazırla (tests/exam)
	docker build --file infra/docker/python.Dockerfile --target models --output modeller .
	docker compose build model
	docker run --detach --rm --name docflow-exam-model --publish 127.0.0.1:8080:8080 \
		--memory 6g --env LLAMA_ARG_THREADS=4 docflow-model

samples: ## Cevabı bilinen 30 sentetik faturayı samples/ klasörüne üret
	uv run python -m tests.samples.generate samples

build: ## Web derlemesi
	pnpm build

secrets: ## Git geçmişinde gizli anahtar ara
	scripts/check_secrets.sh

audit: ## Lisans ve zafiyet denetimi
	uv run python scripts/check_licenses.py --python --node
	uv run python scripts/audit_python.py
	pnpm audit --audit-level high

security: secrets audit

check: lint typecheck test build security ## Public CI'ın çalıştırdığı her şey
