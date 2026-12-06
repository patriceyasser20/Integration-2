#!/bin/sh
# Same as docker-tests.cmd, for Mac / Linux / Git Bash:  ./docker-tests.sh [words]
docker build -q -f Dockerfile.tests -t profound-connector-tests . >/dev/null || exit 1
exec docker run --rm -v "$(pwd)":/app profound-connector-tests python run_tests.py "$@"
