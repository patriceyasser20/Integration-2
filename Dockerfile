# The Profound Connector server in a container: the same program as before (the deploy/ folder made by
# prepare_deploy.py), started the same way (python webhook_server.py).
#
# Build it from the project folder, after  python prepare_deploy.py :
#     docker build -t profound-connector .
# On Render: Root Directory empty, Dockerfile Path ./Dockerfile, Docker Build Context Directory . (the project
# folder, so .dockerignore keeps out everything but deploy/, including the Secret Files Render copies there).
# Settings and keys are never put in the image: the host gives them when the container starts (environment
# variables, and the Secret Files at /etc/secrets). There is no ARG line on purpose: Render hands every environment
# variable to the build, and only a declared ARG would use one.
FROM python:3.12.7-slim

# DATA_DIR: Render's own DATA_DIR (/var/data, the disk) replaces this default
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=10000 DATA_DIR=/data

COPY deploy/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && mkdir -p /data

WORKDIR /app
COPY deploy/ /app/

# Runs as root on purpose (no USER line): on Render the Secret Files in /etc/secrets can be readable by root only,
# and the disk keeps the files the Python runtime wrote before; a different user might not be able to read either,
# and the clinics would not start.
# the clinics' saved files (DATA_DIR/<id>/): keep them on a volume so a new container doesn't start from nothing
VOLUME /data
EXPOSE 10000
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '10000'), timeout=8)"

CMD ["python", "webhook_server.py"]
