# Zogan field image: headless detection, tracking and alerting on CPU (amd64 and arm64, e.g. Raspberry Pi 5).
#
#   docker build -t zogan .
#   docker run -d --restart unless-stopped --stop-timeout 30 --name zogan --device /dev/video0 \
#     --env-file .env -v "$PWD/config:/app/config" -v "$PWD/logs:/app/logs" zogan
#
# --device: a USB camera; for an IP camera leave it out and add `run --headless --source rtsp://...` at the end.
# --env-file: TELEGRAM_BOT_TOKEN and other secrets; never bake them into the image.
# --stop-timeout: on `docker stop`, time to send queued alerts and finish the open clip (Docker's default is 10 s).
# config/: device.yaml (zones, thresholds, channels). logs/: alert log, delivery queue, clips, uncertain frames.
#
# Weights in models/ are AGPL-3.0 (see NOTICE): an image that ships them carries that licence.

# ---- build: install into a venv, so compilers and pip caches stay out of the final image
FROM python:3.11-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
# CPU-only PyTorch first: the default wheels bundle CUDA (gigabytes) that a CPU field box never uses.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY pyproject.toml README.md LICENSE NOTICE /src/
COPY src /src/src
RUN pip install --no-cache-dir --no-deps /src

# ---- runtime
FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 zogan \
    && usermod -aG video zogan
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY --chown=zogan:zogan models /app/models
COPY --chown=zogan:zogan config/*.example.yaml /app/config/
RUN mkdir -p /app/logs && chown -R zogan:zogan /app
ENV PATH=/opt/venv/bin:$PATH \
    ZOGAN_HOME=/app \
    PYTHONUNBUFFERED=1 \
    YOLO_CONFIG_DIR=/tmp/ultralytics
USER zogan
VOLUME ["/app/logs"]
ENTRYPOINT ["zogan"]
CMD ["run", "--headless"]
