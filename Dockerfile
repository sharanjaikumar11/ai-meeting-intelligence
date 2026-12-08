FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/runtime/models/huggingface

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.lock.txt ./
RUN python -m pip install --no-cache-dir torch==2.9.1+cpu torchaudio==2.9.1+cpu --index-url https://download.pytorch.org/whl/cpu \
    && python -m pip install --no-cache-dir -r requirements.lock.txt \
    && python -m pip check
COPY meeting_intelligence ./meeting_intelligence
RUN useradd --create-home --uid 10001 meeting \
    && mkdir -p /runtime && chown meeting:meeting /runtime
USER meeting
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health/live', timeout=3)"
CMD ["python", "-m", "meeting_intelligence.web", "--environment-root", "/runtime", "--host", "0.0.0.0", "--port", "8001"]
