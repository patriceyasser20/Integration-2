#!/bin/sh
# Same as docker-server.cmd, for Mac / Linux / Git Bash:  ./docker-server.sh
# Builds the server image from deploy/ (run python prepare_deploy.py first) and starts it with NO keys and a made-up
# clinic id, so nothing is synced: real clinics stay on Render only. Open http://127.0.0.1:10000/health . Ctrl+C stops.
docker build -t profound-connector . || exit 1
exec docker run --rm -it -p 127.0.0.1:10000:10000 -e CLINICS=trydocker profound-connector
