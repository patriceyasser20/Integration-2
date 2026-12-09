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
# the same user as Render's Python runtime (Render Shell: id -> uid=1000(render) gid=1000(render)), so the files on
# the disk (/var/data) stay render's and a switch back to Python 3 can still write them
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
 && groupadd --gid 1000 render && useradd --uid 1000 --gid 1000 --create-home render \
 && mkdir -p /data && chown 1000:1000 /data

WORKDIR /app
COPY --chown=1000:1000 deploy/ /app/

# Not root: render, like on Render today. (The service has no Secret Files; a new one must be readable by render.)
USER 1000:1000
# the clinics' saved files (DATA_DIR/<id>/): keep them on a volume so a new container doesn't start from nothing
VOLUME /data
EXPOSE 10000
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '10000'), timeout=8)"

CMD ["python", "webhook_server.py"]
