# Ægis as a container – for x86-64 and ARM64 (Raspberry Pi 3/4/5 and Zero 2 W with a 64-bit system).
#
#   docker compose up -d                                      # builds and starts
#   docker build --build-arg OCR=0 -t aegis .                 # smaller: without local OCR (Tesseract)
#   docker build --build-arg VOICE=0 -t aegis .               # without ffmpeg (voice only for common formats)
#   docker buildx build --platform linux/arm64 -t aegis .     # build the image for the Pi on another computer
FROM python:3.12-slim

# Tesseract and Poppler are optional: local OCR as a fallback without a Mistral key (~60 MB)
ARG OCR=1
RUN if [ "$OCR" = "1" ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-deu poppler-utils \
      && rm -rf /var/lib/apt/lists/*; \
    fi

# ffmpeg: voice messages in any format and the sound of videos for speech recognition (Voxtral)
ARG VOICE=1
RUN if [ "$VOICE" = "1" ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends ffmpeg \
      && rm -rf /var/lib/apt/lists/*; \
    fi

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Fewer memory arenas: noticeably less RAM on small devices
    MALLOC_ARENA_MAX=2

WORKDIR /app
COPY requirements.txt .
# Only ready-made packages (wheels) – nothing is compiled, not even on ARM64
RUN pip install --only-binary=:all: -r requirements.txt
COPY aegis ./aegis
# Compile in advance: the service may not write to /app and starts faster this way
RUN python -m compileall -q aegis

RUN useradd --create-home aegis && mkdir /data && chown aegis /data
USER aegis
ENV AEGIS_DATA_DIR=/data AEGIS_HOST=0.0.0.0 AEGIS_PORT=8000
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
CMD ["python", "-m", "aegis"]
