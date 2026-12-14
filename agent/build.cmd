@echo off
rem Builds ProfoundAgent.exe (one file, Python included) into agent\dist\
rem Run from the project folder:   agent\build.cmd
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller requests pymysql || goto :fail
python -m PyInstaller --onefile --console --hidden-import pymysql --name ProfoundAgent --distpath dist --workpath build --specpath build profound_agent.py || goto :fail
copy /y agent.example.json dist\agent.example.json >nul
copy /y ProfoundAgentService.xml dist\ProfoundAgentService.xml >nul
echo.
echo Built: %~dp0dist\ProfoundAgent.exe
goto :eof
:fail
echo Build failed.
exit /b 1
