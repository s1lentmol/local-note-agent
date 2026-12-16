FROM ghcr.io/astral-sh/uv:0.9.9 AS uv
FROM python:3.11.14-slim-bookworm AS backend
COPY --from=uv /uv /bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock ./
COPY app ./app
COPY migrate.py ./
COPY migrations ./migrations
RUN uv sync --locked --no-dev --no-editable \
    && useradd --uid 10001 --create-home appuser \
    && mkdir /app/data /models && chown appuser:appuser /app/data /models
ENV PATH="/app/.venv/bin:$PATH"
USER appuser
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.api_app:app", "--host", "0.0.0.0", "--port", "8000"]

FROM debian:bookworm-slim AS whisper
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates cmake curl g++ make \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
RUN curl -fLsS --retry 3 --max-time 120 \
      https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/refs/tags/v1.9.5 -o whisper.tar.gz \
    && echo 'ff1a9053feb509ff9d7729703355541ae9690073a6b1c40eb692c962e0dc1720  whisper.tar.gz' | sha256sum -c - \
    && tar -xzf whisper.tar.gz --strip-components=1 \
    && cmake -S . -B output -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DGGML_NATIVE=OFF -DGGML_METAL=OFF -DWHISPER_BUILD_TESTS=OFF \
    && cmake --build output --target whisper-cli --parallel 2

FROM backend AS asr
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=whisper /build/output/bin/whisper-cli /usr/local/bin/whisper-cli
USER appuser
CMD ["python", "-m", "app.model_clients.asr_service"]
