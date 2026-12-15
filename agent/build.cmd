@echo off
rem Builds ProfoundAgent.exe (one file, Python included) into agent\dist\
rem Run from the project folder:   agent\build.cmd
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller requests pymysql || goto :fail
rem WinSW runs the agent as a Windows service; it is packed inside ProfoundAgent.exe (downloaded once)
if not exist WinSW-x64.exe curl -L -o WinSW-x64.exe https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe || goto :fail
python -m PyInstaller --onefile --console --hidden-import pymysql --hidden-import installer --add-data "%~dp0WinSW-x64.exe;." --name ProfoundAgent --distpath dist --workpath build --specpath build profound_agent.py || goto :fail
copy /y agent.example.json dist\agent.example.json >nul
copy /y ProfoundAgentService.xml dist\ProfoundAgentService.xml >nul
echo.
echo Built: %~dp0dist\ProfoundAgent.exe
goto :eof
:fail
echo Build failed.
exit /b 1
