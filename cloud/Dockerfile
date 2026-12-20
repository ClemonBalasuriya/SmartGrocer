# SmartGrocer Cloud server (3.7). Build from the repository root:
#   docker compose -f cloud/docker-compose.yml up -d --build
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SG_DATA_DIR=/data
WORKDIR /srv
COPY cloud/requirements.txt /srv/requirements.txt
RUN pip install --no-cache-dir -r /srv/requirements.txt
COPY smartgrocer_cloud /srv/smartgrocer_cloud
RUN useradd --create-home sg && mkdir -p /data && chown sg /data
USER sg
EXPOSE 8800
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8800/health', timeout=3)"
CMD ["python", "-m", "smartgrocer_cloud"]
