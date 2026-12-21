# CrossStitched: one container, one SQLite file in /data.
#   docker build -t crossstitched .
#   docker run -d -p 8000:8000 -v crossstitched-data:/data crossstitched

# Any Python 3.12 slim image; pass --build-arg PYTHON_IMAGE=... to use a mirror, such as
# public.ecr.aws/docker/library/python:3.12-slim-bookworm.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ${PYTHON_IMAGE} AS build
RUN pip install --no-cache-dir "uv>=0.11,<0.12"
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY LICENSE ./LICENSE
COPY app ./app
COPY data ./data
COPY docs/stitch.schema.json ./docs/stitch.schema.json

FROM ${PYTHON_IMAGE}
RUN useradd --create-home --uid 1000 stitcher && mkdir /data && chown stitcher /data
WORKDIR /app
COPY --from=build --chown=stitcher /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    CROSSSTITCHED_DB=/data/crossstitched.db
USER stitcher
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
# --proxy-headers so links and redirects stay https behind a reverse proxy.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
