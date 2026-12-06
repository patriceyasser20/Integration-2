@echo off
rem The dashboard with made-up sample clinics, in Linux (like Render), on your computer only. In the project folder:
rem   docker-dashboard
rem then open  http://127.0.0.1:8765/dashboard  and sign in with the demo admin it prints. Stop: Ctrl+C.
rem No real patients, no keys, no calls to GHL / Oryx / Open Dental: tools/run_dashboard_local.py makes sample data.
docker build -q -f Dockerfile.tests -t profound-connector-tests . >nul || exit /b 1
docker run --rm -it -p 127.0.0.1:8765:8765 -e DASHBOARD_IN_DOCKER=1 -v "%cd%":/app profound-connector-tests python tools/run_dashboard_local.py
