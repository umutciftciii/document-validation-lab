# syntax=docker/dockerfile:1
FROM astral/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c AS uv

FROM python:3.13.18-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/venv
WORKDIR /src
# Bağımlılıklar kod değişince yeniden kurulmasın.
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/
COPY apps/worker/pyproject.toml apps/worker/
COPY packages/contracts/pyproject.toml packages/contracts/
COPY packages/core/pyproject.toml packages/core/
COPY packages/validation/pyproject.toml packages/validation/
ARG PACKAGE
RUN uv sync --locked --no-dev --no-install-workspace --package "$PACKAGE"
COPY packages/contracts packages/contracts
COPY packages/core packages/core
COPY packages/validation packages/validation
COPY apps/api apps/api
COPY apps/worker apps/worker
RUN uv sync --locked --no-dev --no-editable --package "$PACKAGE"

FROM python:3.13.18-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS runtime
RUN useradd --system --uid 10001 --no-create-home docflow
COPY --from=build /venv /venv
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001

# Sürümü ve özeti sabit OCR modelleri (Apache 2.0, TEC-41). Belge işlenirken ağa çıkılmaz.
FROM scratch AS models
WORKDIR /models
ADD --chmod=444 --checksum=sha256:a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d \
    https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_det_onnx/resolve/e6f4fa85f00e168c862bc462aebca69eef9b3d3d/inference.onnx \
    PP-OCRv5_mobile_det.onnx
ADD --chmod=444 --checksum=sha256:7888113072263cb471b93f66dd5e2ad70548dc526fa1ace760d0d973dd121498 \
    https://huggingface.co/PaddlePaddle/latin_PP-OCRv5_mobile_rec_onnx/resolve/89d3a50e2c27e2e7cceeab0e944c25c807d5db4f/inference.onnx \
    latin_PP-OCRv5_mobile_rec.onnx

FROM runtime AS worker
COPY --from=models /models /models

FROM runtime
