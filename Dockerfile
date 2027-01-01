FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/browsers HEADLESS=1 BIND_HOST=0.0.0.0
WORKDIR /app

COPY requirements.txt .
# libatomic1: Playwright's own Node needs it, and the slim image leaves it out
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

COPY app.py .
COPY plate_finder plate_finder
COPY static static

RUN useradd --create-home app
USER app
CMD ["python", "app.py"]
