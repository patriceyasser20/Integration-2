@echo off
rem Builds ProfoundAgent.exe (one file, Python included) into agent\dist\
rem Run from the project folder:   agent\build.cmd
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller requests pymysql || goto :fail
rem WinSW runs the agent as a Windows service; it is packed inside ProfoundAgent.exe (downloaded once)
if not exist WinSW-x64.exe curl -L -o WinSW-x64.exe https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe || goto :fail
rem ProfoundOD.exe works the clinic's own Open Dental on a hidden desktop (no API); packed inside too. If this fails with
rem "being used by another process": agent\odbridge\ProfoundOD.exe ui-serve stop
call "%~dp0odbridge\build.cmd" || goto :fail
rem --uac-admin: Windows asks for administrator rights at once (Dec 15), the service runs it with full rights anyway
python -m PyInstaller --onefile --console --uac-admin --hidden-import pymysql --hidden-import installer --hidden-import health --hidden-import own_moves --hidden-import hidden_od --add-data "%~dp0WinSW-x64.exe;." --add-data "%~dp0odbridge\ProfoundOD.exe;." --name ProfoundAgent --distpath dist --workpath build --specpath build profound_agent.py || goto :fail
rem the file to upload on the dashboard's Clinic program page carries its version in its name
for /f %%v in ('python -c "import profound_agent; print(profound_agent.VERSION)"') do set VER=%%v
copy /y dist\ProfoundAgent.exe dist\ProfoundAgent-%VER%.exe >nul
copy /y agent.example.json dist\agent.example.json >nul
copy /y ProfoundAgentService.xml dist\ProfoundAgentService.xml >nul
echo.
echo Built: %~dp0dist\ProfoundAgent.exe  (version %VER%; to update the clinics, upload dist\ProfoundAgent-%VER%.exe on the dashboard's Clinic program page)
goto :eof
:fail
echo Build failed.
exit /b 1
