FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade libzstd1 libssl3t64 openssl openssl-provider-legacy libc6 libc-bin \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check \
    && python -m pip uninstall -y pip \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin portal \
    && install -d -o portal -g portal /data \
    && touch /data/.volume \
    && chown portal:portal /data/.volume
LABEL org.opencontainers.image.licenses="PolyForm-Noncommercial-1.0.0"
COPY LICENSE manage.py ./
COPY portal ./portal
COPY output/pdf/*.pdf ./output/pdf/
RUN chmod -R a+rX /app
USER portal
EXPOSE 8000
CMD ["sh", "-ec", "python manage.py init_db && exec gunicorn --no-control-socket --workers 1 --threads 4 --bind 0.0.0.0:8000 portal.wsgi:application"]
