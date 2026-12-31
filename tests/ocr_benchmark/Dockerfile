# syntax=docker/dockerfile:1
# Ölçüm imajı; ürüne dağıtılmaz. Modeller derlemede indirilir, ölçüm ağ kapalıyken çalışır.
FROM astral/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c AS uv

FROM python:3.13.18-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        libgl1 libglib2.0-0t64 libgomp1 tesseract-ocr tesseract-ocr-eng tesseract-ocr-tur \
    && rm -rf /var/lib/apt/lists/*
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/venv PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PADDLE_PDX_CACHE_HOME=/models
WORKDIR /src
COPY . .
# Seti ve metin katmanını üreten paketler kilitteki sürümde kalır; gerisini PaddleOCR belirler.
RUN uv sync --locked --all-packages \
    && uv pip freeze --python /venv | grep -E '^(pillow|pypdfium2|reportlab)==' >/tmp/kept.txt \
    && uv pip install --python /venv --constraint /tmp/kept.txt \
        -r tests/ocr_benchmark/requirements.txt
RUN python -m tests.ocr_benchmark.run --prepare
ENV PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True
ENTRYPOINT ["python", "-m", "tests.ocr_benchmark.run"]
