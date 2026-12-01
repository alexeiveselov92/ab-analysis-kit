# ab-analysis-kit — the generic image for `abk serve` (the hosted door, m17 APP-4)
# and for scheduled `abk run` jobs. Built from this repository's source at a
# release tag (.github/workflows/image.yml publishes it to GHCR as
# ghcr.io/alexeiveselov92/ab-analysis-kit:<version>).
#
# It carries no project: mount one (or several) and point --project /
# ABK_SERVE_PROJECTS at them, or build your own image FROM this one and COPY your
# project in. profiles.yml secrets come from the environment (${VAR}
# interpolation); the door tokens are ABK_SERVE_MCP_TOKEN / ABK_SERVE_WEB_TOKEN.
#
#   docker run -e ABK_SERVE_MCP_TOKEN=... -e ABK_SERVE_PROJECTS=/projects/main \
#     -v $PWD:/projects/main:ro -p 8000:8000 ghcr.io/alexeiveselov92/ab-analysis-kit:<version>
FROM python:3.12-slim

ARG EXTRAS="serve,clickhouse,postgres,mysql"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ABK_SERVE_HOST=0.0.0.0 \
    ABK_SERVE_PORT=8000

WORKDIR /src
COPY pyproject.toml README.md MANIFEST.in LICENSE requirements.txt ./
COPY abkit ./abkit
RUN pip install ".[${EXTRAS}]" && rm -rf /src

RUN useradd --create-home --uid 10001 abk
USER abk
WORKDIR /home/abk

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"ABK_SERVE_PORT\", \"8000\")}/health', timeout=4)"

ENTRYPOINT ["abk"]
CMD ["serve"]
