FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OMP_NUM_THREADS=8

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl fonts-dejavu-core && rm -rf /var/lib/apt/lists/*

COPY requirements.txt constraints.txt ./
RUN pip install --retries 10 torch==2.15.0 torchvision==0.29.2 --index-url https://download.pytorch.org/whl/cpu \
 && pip install --retries 10 -r requirements.txt -c constraints.txt

# Kepemilikan diatur saat COPY (chown -R menyalin ulang seluruh /app, termasuk ±1 GB model, ke lapisan baru), dan kode
# disalin paling akhir agar perubahan kode tidak membangun ulang lapisan model.
RUN useradd --system --uid 10001 --home /app eco && chown eco /app
COPY --chown=eco:root models ./models
COPY --chown=eco:root samples ./samples
COPY --chown=eco:root unduhan ./unduhan
COPY --chown=eco:root scripts/enkripsi_objek.py ./scripts/
COPY --chown=eco:root app ./app
USER eco

EXPOSE 8000
ENV APP_PORT=8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 CMD curl -fs "http://127.0.0.1:${APP_PORT}/healthz" >/dev/null || exit 1
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${APP_PORT} --workers 2 --proxy-headers"]
