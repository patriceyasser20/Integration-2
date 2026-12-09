@echo off
rem Builds the server's Docker image (profound-connector) from deploy/ and starts it on your computer to check it
rem works. Run  python prepare_deploy.py  first, so deploy/ has the latest code. In the project folder:
rem   docker-server
rem then open  http://127.0.0.1:10000/health . Stop: Ctrl+C.
rem It starts with a made-up clinic id and NO keys, so no clinic is synced: real clinics stay on Render only (two
rem servers syncing the same clinic would create everything twice). Nothing on Render is changed.
docker build -t profound-connector . || exit /b 1
docker run --rm -it -p 127.0.0.1:10000:10000 -e CLINICS=trydocker profound-connector
