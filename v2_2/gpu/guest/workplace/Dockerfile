FROM python:3.12.11-slim@sha256:47ae396f09c1303b8653019811a8498470603d7ffefc29cb07c88f1f8cb3d19f
COPY requirements.lock /requirements.lock
RUN pip install --no-cache-dir -r /requirements.lock
RUN useradd --uid 10001 --create-home app
WORKDIR /app
USER app
