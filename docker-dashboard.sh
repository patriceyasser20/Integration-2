#!/bin/sh
# Same as docker-dashboard.cmd, for Mac / Linux / Git Bash:  ./docker-dashboard.sh
docker build -q -f Dockerfile.tests -t profound-connector-tests . >/dev/null || exit 1
exec docker run --rm -it -p 127.0.0.1:8765:8765 -e DASHBOARD_IN_DOCKER=1 -v "$(pwd)":/app profound-connector-tests python tools/run_dashboard_local.py
