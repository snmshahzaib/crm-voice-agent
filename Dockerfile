# One image: the built UI and the FastAPI process that serves it and drives
# Chromium. Cloud Run compatible — it listens on $PORT and needs no volume.
#
# Based on Playwright's own image because Chromium's shared-library list is
# long, undocumented and changes between releases. Installing it by hand is a
# day of `error while loading shared libraries` for no benefit.

# ---- frontend ------------------------------------------------------------
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- runtime -------------------------------------------------------------
# The tag MUST match the pinned playwright version below. It did not, and the
# container failed with "Executable doesn't exist at
# /ms-playwright/chromium_headless_shell-1255" -- pip resolved a newer
# Playwright than the image's bundled browsers. Playwright's own error message
# names the required tag, which is the only reason this was a two-minute fix.
FROM mcr.microsoft.com/playwright/python:v1.65.2-jammy
WORKDIR /srv

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

COPY pyproject.toml ./
# From pyproject rather than a requirements.txt, so there is one dependency
# list and it cannot drift from the one `uv` resolves locally.
RUN pip install --no-cache-dir \
      "playwright==1.65.2" "fastapi>=0.115" "uvicorn[standard]>=0.32" \
      "httpx>=0.27" "pydantic>=2.9" "pydantic-settings>=2.6"

COPY app/ ./app/
COPY --from=ui /ui/dist ./frontend/dist

# Cloud Run sends $PORT and it is not always 8080.
ENV PORT=8080
EXPOSE 8080

# No --reload, one worker. Browser contexts live in process memory, so a
# second worker would mean a reviewer's WebSocket landing on a process that
# has never heard of their session.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --ws-ping-interval 20 --ws-ping-timeout 60"]
