# Musik-Player (README.md): Google Chrome mit Apples Web-Player, PulseAudio, AirPlay.
# Google Chrome statt Chromium, weil nur dort der Kopierschutz (Widevine) dabei ist, den Apple Music
# verlangt. Chrome gibt es als Paket nur für amd64.
FROM python:3.12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl ffmpeg fonts-noto-core pulseaudio pulseaudio-utils xvfb \
    && curl -fsSLo /tmp/chrome.deb \
        https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
    && apt-get install -y --no-install-recommends /tmp/chrome.deb \
    && rm -rf /tmp/chrome.deb /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 HOME=/tmp MUSIC_DATA=/data PORT=8098
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY musicplayer ./musicplayer
RUN useradd --system --uid 10001 musik && mkdir /data && chown musik /data
USER musik
EXPOSE 8098
HEALTHCHECK --interval=60s --timeout=5s --start-period=15s \
    CMD ["/app/.venv/bin/python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8098/health', timeout=3)"]
CMD ["/app/.venv/bin/python", "-m", "musicplayer"]
