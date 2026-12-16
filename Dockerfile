FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=run.py \
    FLASK_ENV=production

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /app/requirements.txt \
    && pip check && gunicorn --version

COPY . /app

RUN groupadd --gid 1000 casstream \
    && useradd --uid 1000 --gid casstream --shell /bin/bash --create-home casstream \
    && mkdir -p /app/app/static/uploads/streamers /app/instance \
    && chown -R casstream:casstream /app

USER casstream

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/ready || exit 1

CMD ["gunicorn", "-c", "gunicorn.conf.py", "app:create_app('production')"]
