FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AGENTCLOCK_HOST=0.0.0.0 \
    AGENTCLOCK_PORT=8799 \
    AGENTCLOCK_ROOT=/app \
    AGENTCLOCK_STATE_DIR=/state

WORKDIR /app

COPY pyproject.toml README.md LICENSE NOTICE ./
COPY agentclock ./agentclock
COPY web ./web
COPY docs ./docs

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 1000 agentclock \
    && mkdir -p /state \
    && chown agentclock:agentclock /state

USER agentclock

EXPOSE 8799
VOLUME ["/state"]

CMD ["agentclock-http"]
