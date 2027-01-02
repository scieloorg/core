ARG PYTHON_VERSION=3.11-slim-trixie
FROM python:${PYTHON_VERSION} AS python

FROM python AS python-build-stage
ARG BUILD_ENVIRONMENT=production

RUN apt-get update && apt-get install --no-install-recommends -y \
    git build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY ./requirements /requirements
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --upgrade "pip>=26.2" setuptools pysolr && \
    python -m pip wheel --wheel-dir /wheels "pip>=26.2" -r /requirements/${BUILD_ENVIRONMENT}.txt

FROM python AS python-run-stage
ARG BUILD_ENVIRONMENT=production
ARG APP_HOME=/app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BUILD_ENV=${BUILD_ENVIRONMENT}

WORKDIR ${APP_HOME}

# The repository ships compiled .mo catalogs and psycopg2-binary bundles libpq.
# Installing gettext here would also install the system libxml2 package.
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install --no-install-recommends -y media-types \
    && rm -rf /var/lib/apt/lists/* \
    && addgroup --system --gid 102 django \
    && adduser --system --uid 101 --gid 102 django

RUN --mount=type=bind,from=python-build-stage,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --no-index /wheels/pip-*.whl && \
    python -m pip install --no-cache-dir --no-index /wheels/*.whl && \
    python -m pip check && \
    python -m pip uninstall -y pip

COPY --chown=django:django ./compose/production/django/entrypoint /entrypoint
RUN sed -i 's/\r$//g' /entrypoint
RUN chmod +x /entrypoint


COPY --chown=django:django ./compose/production/django/start /start
RUN sed -i 's/\r$//g' /start
RUN chmod +x /start
COPY --chown=django:django ./compose/production/django/celery/worker/start /start-celeryworker
RUN sed -i 's/\r$//g' /start-celeryworker
RUN chmod +x /start-celeryworker


COPY --chown=django:django ./compose/production/django/celery/beat/start /start-celerybeat
RUN sed -i 's/\r$//g' /start-celerybeat
RUN chmod +x /start-celerybeat


COPY ./compose/production/django/celery/flower/start /start-flower
RUN sed -i 's/\r$//g' /start-flower
RUN chmod +x /start-flower


# copy application code to WORKDIR
COPY --chown=django:django . ${APP_HOME}

# make django owner of the WORKDIR directory as well.
RUN chown django:django ${APP_HOME}

USER django

ENTRYPOINT ["/entrypoint"]
