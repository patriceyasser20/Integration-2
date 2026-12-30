@echo off
rem Builds ProfoundAgent.exe (one file, Python included) into agent\dist\
rem Run from the project folder:   agent\build.cmd
cd /d "%~dp0"
rem an open ProfoundAgent.exe can't be replaced: said now, not after minutes of building
if exist dist\ProfoundAgent.exe del /f /q dist\ProfoundAgent.exe >nul 2>nul
if exist dist\ProfoundAgent.exe (
  echo ProfoundAgent.exe is still open. Close its window ^(press Enter in it^), then run this again.
  exit /b 1
)
python -m pip install --upgrade pyinstaller requests pymysql || goto :fail
rem WinSW runs the agent as a Windows service; it is packed inside ProfoundAgent.exe (downloaded once)
if not exist WinSW-x64.exe curl -L -o WinSW-x64.exe https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe || goto :fail
rem ProfoundOD.exe works the clinic's own Open Dental on a hidden desktop (no API); packed inside too. If this fails with
rem "being used by another process": agent\odbridge\ProfoundOD.exe ui-serve stop
call "%~dp0odbridge\build.cmd" || goto :fail
rem ProfoundNotice.exe shows the message with the countdown on the clinic's screen; packed inside too
call "%~dp0screen\build.cmd" || goto :fail
rem ProfoundOryx.exe is the hidden Oryx window of an Oryx clinic, with Microsoft's WebView2 files; packed inside too
call "%~dp0oryx\build.cmd" || goto :fail
rem --hide-console: the installer has a window of its own (setup_window.py); no black window next to it
python -c "import tkinter" || (echo Python's window part ^(tkinter^) isn't installed: run Python's installer, Modify, tick "tcl/tk and IDLE". & goto :fail)
rem --uac-admin: Windows asks for administrator rights at once (Dec 15), the service runs it with full rights anyway
python -m PyInstaller --onefile --console --hide-console hide-early --uac-admin --icon "%~dp0..\dashboard\static\favicon.ico" --hidden-import pymysql --hidden-import installer --hidden-import health --hidden-import own_moves --hidden-import hidden_od --hidden-import notice --hidden-import oryx_window --hidden-import setup_window --hidden-import tkinter --hidden-import tkinter.ttk --hidden-import tkinter.messagebox --add-data "%~dp0..\dashboard\static\profound-tile.png;." --add-data "%~dp0WinSW-x64.exe;." --add-data "%~dp0odbridge\ProfoundOD.exe;." --add-data "%~dp0screen\ProfoundNotice.exe;." --add-data "%~dp0oryx\ProfoundOryx.exe;." --add-data "%~dp0oryx\Microsoft.Web.WebView2.Core.dll;." --add-data "%~dp0oryx\Microsoft.Web.WebView2.WinForms.dll;." --add-data "%~dp0oryx\WebView2Loader.dll;." --add-data "%~dp0..\problem_help.py;." --name ProfoundAgent --distpath dist --workpath build --specpath build profound_agent.py || goto :fail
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
