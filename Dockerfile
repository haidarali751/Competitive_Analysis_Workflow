# Python 3.13, matching the version the test suite runs under locally.
FROM python:3.13-slim

# PYTHONDONTWRITEBYTECODE: .pyc files in a container are dead weight, and
#   writing them into a read-only layer fails noisily.
# PYTHONUNBUFFERED: without it `docker compose logs api` shows nothing until a
#   buffer fills, which makes a boot failure look like a hang.
# DJANGO_SETTINGS_MODULE: so `manage.py` and `uvicorn` agree without a flag.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=config.settings.dev

WORKDIR /app

# No build toolchain and no libpq-dev. psycopg[binary] bundles its own libpq,
# and reportlab, cryptography and argon2-cffi all ship manylinux wheels -- so
# apt-get install gcc would add ~250 MB and several minutes to build nothing.
# Requirements are copied alone so this layer survives every source edit.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Run as a non-root user. The image is built by root, so ownership has to be
# handed over before the USER switch -- including logs/, which the app appends
# to (and which falls back to console-only logging if it ever cannot).
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/logs \
    && chown -R app:app /app
USER app

EXPOSE 8000

# Overridden by docker-compose.yml, which runs migrations first. This default
# is what `docker run` alone does, so it has to be the safe one.
CMD ["uvicorn", "config.asgi:application", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
