@echo off
rem Builds ProfoundNotice.exe, the message with the countdown on the clinic's screen (.NET Framework 4.x, nothing to install).
rem To look at it: agent\screen\ProfoundNotice.exe demo
setlocal
set CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe
if not exist "%CSC%" (
  echo The C# compiler that comes with Windows wasn't found at %CSC%
  exit /b 1
)
rem a message that's still open keeps the program in use: closed first
taskkill /f /im ProfoundNotice.exe >nul 2>nul
if exist "%~dp0ProfoundNotice.exe" ping -n 2 127.0.0.1 >nul
"%CSC%" /nologo /target:winexe /optimize+ /win32icon:"%~dp0..\..\dashboard\static\favicon.ico" /resource:"%~dp0..\..\dashboard\static\profound-tile.png",logo.png /r:System.Windows.Forms.dll /r:System.Drawing.dll /out:"%~dp0ProfoundNotice.exe" "%~dp0ProfoundNotice.cs"
if errorlevel 1 (
  echo Build FAILED.
  exit /b 1
)
echo Built: %~dp0ProfoundNotice.exe
