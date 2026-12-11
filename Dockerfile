FROM python:3.14-slim AS build

ENV POETRY_VIRTUALENVS_IN_PROJECT=true
WORKDIR /opt/weather

RUN python -m pip install --no-cache-dir poetry==2.3.2
COPY pyproject.toml ./
RUN poetry install --only main --no-root --no-interaction --no-ansi

COPY app ./app
RUN .venv/bin/python -m pip install --no-cache-dir --no-deps . \
    && .venv/bin/python -m pip uninstall --yes pip setuptools wheel

FROM python:3.14-slim AS run

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MICRONAUT_SERVER_HOST=0.0.0.0 MICRONAUT_SERVER_PORT=8080 \
    PATH="/opt/weather/.venv/bin:${PATH}"

WORKDIR /opt/weather
RUN /usr/local/bin/python -m pip uninstall --yes pip setuptools wheel
COPY --from=build /opt/weather/.venv /opt/weather/.venv

USER 10001:10001
EXPOSE 8080
CMD ["weather-outlook"]
