@echo off
rem Runs every test in Linux (like Render) with Docker. Usage, in the project folder:
rem   docker-tests                 all the tests
rem   docker-tests booking         only the tests whose name contains "booking"
rem The first run builds the image (a few minutes); later runs reuse it.
docker build -q -f Dockerfile.tests -t profound-connector-tests . >nul || exit /b 1
docker run --rm -v "%cd%":/app profound-connector-tests python run_tests.py %*
