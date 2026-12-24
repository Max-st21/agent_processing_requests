FROM python:3.12-slim AS build
WORKDIR /app
ENV POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_NO_INTERACTION=1
RUN pip install --no-cache-dir poetry==2.5.1
COPY pyproject.toml poetry.lock ./
RUN poetry sync --only main --no-root
COPY README.md ./
COPY ticket_router ./ticket_router
COPY data ./data
RUN poetry install --only-root

FROM python:3.12-slim
WORKDIR /app
ENV TICKET_DB=/app/var/tickets.sqlite3 \
    PYTHONUNBUFFERED=1
RUN groupadd --system ticketrouter && useradd --system --gid ticketrouter ticketrouter \
    && install -d -o ticketrouter -g ticketrouter /app/var
COPY --from=build /app/.venv /app/.venv
COPY --chmod=644 --from=build /app/ticket_router/*.py /app/ticket_router/
COPY --chmod=644 --from=build /app/data/*.csv /app/data/
RUN chmod 755 /app/ticket_router /app/data
USER ticketrouter
ENTRYPOINT ["/app/.venv/bin/ticket-router"]
