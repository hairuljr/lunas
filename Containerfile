# The lunas app image: the CLI, the mock MCP servers (started by the CLI over stdio) and
# gapura, with the synthetic dataset generated at build time. Built for arm64 and amd64.
#   podman compose --profile app build
#   podman compose run --rm app run --limit 5
# Secrets come from the environment only: .env is not copied into the image.
FROM docker.io/python:3.14.10-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app
RUN useradd --create-home --uid 10001 lunas && chown lunas /app
USER lunas

# Dependencies first, so a code change does not reinstall them.
COPY --chown=lunas pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/home/lunas/.cache/uv,uid=10001 \
    uv sync --locked --no-dev --no-install-project

COPY --chown=lunas README.md ./
COPY --chown=lunas src ./src
COPY --chown=lunas prompts ./prompts
COPY --chown=lunas policies ./policies
COPY --chown=lunas data ./data
RUN --mount=type=cache,target=/home/lunas/.cache/uv,uid=10001 \
    uv sync --locked --no-dev && python data/generate.py

# The compose network's Postgres; override for anything else.
ENV LUNAS_DATABASE_URL=postgresql://lunas:lunas@postgres:5432/lunas

ENTRYPOINT ["lunas"]
CMD ["--help"]
