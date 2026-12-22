FROM node:22-bookworm-slim AS web2-build
WORKDIR /web2
COPY web2.0/package.json web2.0/package-lock.json ./
RUN npm ci
COPY web2.0 ./
ARG DAEP_BUILD_REVISION
RUN DAEP_WEB_BUILD_REVISION="$DAEP_BUILD_REVISION" npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic
COPY app ./app
ARG DAEP_BUILD_VERSION
ARG DAEP_BUILD_REVISION
RUN python -m app.core.build_info
COPY daep_mcp ./daep_mcp
COPY daep_worker ./daep_worker
COPY daep_agent_bridge ./daep_agent_bridge
COPY deploy/postgres ./deploy/postgres
COPY --from=web2-build /web2/dist ./web2.0/dist
RUN addgroup --system daep && adduser --system --ingroup daep daep
USER daep
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=3)" || exit 1
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
