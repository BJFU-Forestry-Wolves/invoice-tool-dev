FROM node:22-bookworm-slim AS web
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY index.html tsconfig.json vite.config.ts ./
COPY web ./web
COPY desktop/theme-engine.mjs desktop/theme-engine.d.mts desktop/palette.mjs desktop/palette.d.mts desktop/theme.schema.json desktop/Endfield-Standard-v2.json desktop/Endfield-Nightshift-v2.json ./desktop/
RUN npm run build

FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 INVOICE_MODE=server INVOICE_DATA_ROOT=/data HOME=/data
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libgl1 libglib2.0-0 postgresql-client && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements-platform.txt requirements-runtime.txt requirements-ci.txt ./
RUN pip install --no-cache-dir -r requirements-platform.txt -r requirements-runtime.txt pypdfium2==5.15.1
# Match the server major version: pg_dump 15 cannot back up PostgreSQL 17.
# Official PGDG repository, scoped signing key and pinned fingerprint.
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates gpg \
    && mkdir -p /usr/share/postgresql-common/pgdg \
    && curl --fail --show-error --location https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && mkdir -m 700 /tmp/pgdg-verify \
    && gpg --homedir /tmp/pgdg-verify --show-keys --with-colons /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc | grep -q '^fpr:::::::::B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8:' \
    && echo 'deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main' > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/*
COPY . .
COPY --from=web /build/dist/web ./dist/web
RUN useradd --uid 10001 --create-home worker && mkdir -p /data && chown worker:worker /data
USER 10001:10001
EXPOSE 8765
CMD ["python","-m","platform_app.cli","serve","--port","8765"]
