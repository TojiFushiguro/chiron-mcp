# syntax=docker/dockerfile:1
#
# One image for both Python services in deploy/compose.yml:
#   chiron  Chiron's own Django app (gunicorn), plus the one-time demo bootstrap
#   ask     the Ask server, which runs the Claude Code CLI with chiron-mcp as its tools
#
# Build context is the repository root:  docker compose -f deploy/compose.yml build

# Base images by digest (the list for every platform, so a Mac and a server build the same):
# a rebuild uses exactly these until they are raised on purpose, like the pins in
# constraints.txt. Raised 19 Dec 2026.
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS node

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Debian's security updates published since the base image was made.
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*

# Node, only because the Claude Code CLI is an npm package (npm itself is removed once the
# CLI is in: nothing installs packages at run time, and npm's own parts had known holes). Copied from the official
# image rather than installed from a third-party apt repository; both are Debian
# bookworm, so the binary's libc matches.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
# Pinned to the version Ask was tested with: it relies on this CLI's flags (--tools "",
# --setting-sources "", --strict-mcp-config) and its stream-json events. Raise it on
# purpose, then run check.py. The CLI needs Node 22 or newer.
ARG CLAUDE_CODE_VERSION=2.1.283
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && npm install -g --no-audit --no-fund "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
 && npm cache clean --force \
 && rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
           /usr/local/bin/npm /usr/local/bin/npx /root/.npm

WORKDIR /app

# Python dependencies first, for layer caching. Everything here ships as a wheel for
# both amd64 and arm64, so no compiler is needed.
# constraints.txt pins the exact versions everything was tested with.
COPY vendor/is4r-chiron/requirements/base.txt /app/vendor/is4r-chiron/requirements/base.txt
COPY constraints.txt /app/constraints.txt
RUN pip install -c /app/constraints.txt \
      -r /app/vendor/is4r-chiron/requirements/base.txt "mcp>=2.0.0" gunicorn

COPY vendor/is4r-chiron /app/vendor/is4r-chiron
COPY pyproject.toml README.md /app/
COPY chiron_mcp /app/chiron_mcp
COPY scripts /app/scripts
COPY tests /app/tests
# Ask's docs, served at /ask/docs/ (the "Learn more about Ask" link); read-only to Ask
COPY docs/site /app/docs/site
COPY deploy/templates /app/deploy/templates
COPY deploy/security/checks.py /app/deploy/security/checks.py
COPY deploy/entrypoint-chiron.sh deploy/mint_session.py deploy/import_dataset.py \
     deploy/count_subjects.py deploy/settings_custom.py /app/deploy/
# Chiron's settings.py ends with `from .settings_custom import *`; this is how the
# deployment's database, secret key and host settings get in without forking Chiron.
COPY deploy/settings_custom.py /app/vendor/is4r-chiron/test_project/project/settings_custom.py

# Installs the chiron-mcp console script next to python, which is where the Ask server
# looks for it when it writes each question's MCP config.
# pip goes too once everything is in, as in the code boxes: nothing can be installed in a
# running container, and pip's own known holes are gone with it.
RUN pip install --no-deps -e /app \
 && pip uninstall -y pip

# Run as an ordinary user. HOME is a volume in compose: it keeps the Claude login and
# the Ask server's conversation state across restarts.
# /run/ask-runner is where the code runner keeps its socket (a volume the runner and Ask
# share, compose.yml): made here, for the app user only, so the volume starts out that way.
RUN useradd --create-home --uid 1000 app \
 && mkdir -p /app/static /run/ask-runner \
 && chown -R app:app /app/static /app/vendor/is4r-chiron/test_project /run/ask-runner \
 && chmod 700 /run/ask-runner \
 && chmod +x /app/deploy/entrypoint-chiron.sh
USER app
ENV HOME=/home/app \
    CHIRON_MCP_CHIRON_SRC=/app/vendor/is4r-chiron

EXPOSE 8000 8900
