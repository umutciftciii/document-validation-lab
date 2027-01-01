# syntax=docker/dockerfile:1
# Yerel model servisi: llama.cpp sunucusu ve NuExtract3. Çalışırken ağa çıkmaz.

FROM python:3.13.18-trixie@sha256:c755b9da2bbf247d2ee0b9ea65436657f28b6e16fe086a8f5a3db99eea1d46de AS build
# llama.cpp'nin sürümü sabit kaynağı; PyPI paketi onu olduğu gibi taşır (MIT).
ADD --checksum=sha256:0570c9736b5e2a239b651da18687238eeba7fc2369dcdfd8cbb009dc1321e23f \
    https://files.pythonhosted.org/packages/6c/50/e3eba8a25c3927659da15d80bdc3f5ce8692f4f7cda16eeabde5185e1164/llama_cpp_python-0.3.38.tar.gz \
    /source.tar.gz
RUN pip install --no-cache-dir --only-binary :all: cmake==4.5.2 ninja==1.13.2
RUN mkdir /source && tar --extract --gzip --file /source.tar.gz --strip-components 3 \
    --directory /source --wildcards '*/vendor/llama.cpp/*'
# İşlemciye uygun kod açılışta seçilir; imaj derlendiği makineye bağlı değildir.
RUN cmake -S /source -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON -DGGML_OPENMP=OFF \
      -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_UI=OFF \
      -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_OPENSSL=OFF \
    && cmake --build /build --target llama-server \
    && mkdir /app && cp -P /build/bin/llama-server /build/bin/*.so* /app/

FROM python:3.13.18-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
# /models önceden açılır; yoksa ADD, dosyanın 444 iznini klasöre de verir ve klasöre girilemez.
RUN useradd --system --uid 10001 --no-create-home docflow && mkdir /models
COPY --from=build /app /app
# Apache 2.0; sürümü ve özeti sabit.
ADD --chmod=444 --checksum=sha256:7ee3c0ee9e5699a4391624ae758487f583f73b3242aa4e73dc2bb33e508d703e \
    https://huggingface.co/numind/NuExtract3-GGUF/resolve/28a1aae6288c5d50bdf999ca2e572240966d669b/NuExtract3-Q4_K_M.gguf \
    /models/NuExtract3-Q4_K_M.gguf
ENV LD_LIBRARY_PATH=/app
USER 10001
# Belge metni bellekte bekletilmez (--cache-ram 0) ve günlüğe yazılmaz.
ENTRYPOINT ["/app/llama-server"]
CMD ["--model", "/models/NuExtract3-Q4_K_M.gguf", "--host", "0.0.0.0", "--port", "8080", \
     "--ctx-size", "8192", "--parallel", "1", "--jinja", "--offline", "--no-slots", "--no-ui", \
     "--cache-ram", "0", "--log-verbosity", "1"]
