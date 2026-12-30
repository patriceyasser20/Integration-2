@echo off
rem Builds ProfoundOryx.exe, the window that shows Oryx, with the C# compiler that comes with Windows (.NET Framework 4.x).
rem Run from the project folder:   agent\oryx\build.cmd
rem Microsoft's WebView2 files (Edge inside a window) are downloaded once from nuget.org, and used only with Microsoft's
rem signature on them.
setlocal
set HERE=%~dp0
set VER=1.0.3856.49
set CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe
if not exist "%CSC%" (
  echo The C# compiler that comes with Windows wasn't found at %CSC%
  exit /b 1
)
if exist "%HERE%Microsoft.Web.WebView2.Core.dll" if exist "%HERE%Microsoft.Web.WebView2.WinForms.dll" if exist "%HERE%WebView2Loader.dll" goto :signed
echo Downloading Microsoft's WebView2 files...
set TMPD=%TEMP%\profound_webview2_%RANDOM%
mkdir "%TMPD%" || goto :fail
"%WINDIR%\System32\curl.exe" -fsSL -o "%TMPD%\wv.zip" "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/%VER%/microsoft.web.webview2.%VER%.nupkg" || goto :fail
"%WINDIR%\System32\tar.exe" -xf "%TMPD%\wv.zip" -C "%TMPD%" || goto :fail
copy /y "%TMPD%\lib\net462\Microsoft.Web.WebView2.Core.dll" "%HERE%" >nul || goto :fail
copy /y "%TMPD%\lib\net462\Microsoft.Web.WebView2.WinForms.dll" "%HERE%" >nul || goto :fail
copy /y "%TMPD%\runtimes\win-x64\native\WebView2Loader.dll" "%HERE%" >nul || goto :fail
rmdir /s /q "%TMPD%"
:signed
powershell -NoProfile -ExecutionPolicy Bypass -Command "foreach ($n in 'Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll') { $s = Get-AuthenticodeSignature -LiteralPath (Join-Path $env:HERE $n); if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notlike '*O=Microsoft Corporation*') { Write-Host ('Not signed by Microsoft: ' + $n); exit 1 } }"
if errorlevel 1 goto :fail
rem the same code: the same file is kept, so Microsoft Defender knows it already (agent\unchanged.py)
set SRC="%HERE%ProfoundOryx.cs" "%HERE%oryx_page.js" "%HERE%build.cmd" "%HERE%..\..\dashboard\static\favicon.ico" "%HERE%..\..\dashboard\static\profound-tile.png"
python "%HERE%..\unchanged.py" check "%HERE%ProfoundOryx.exe" %SRC%
if not errorlevel 1 (
  echo Unchanged: %HERE%ProfoundOryx.exe
  exit /b 0
)
"%CSC%" /nologo /target:winexe /platform:x64 /optimize+ /win32icon:"%HERE%..\..\dashboard\static\favicon.ico" /resource:"%HERE%oryx_page.js",oryx_page.js /resource:"%HERE%..\..\dashboard\static\profound-tile.png",logo.png /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Security.dll /r:System.Core.dll /r:"%HERE%Microsoft.Web.WebView2.Core.dll" /r:"%HERE%Microsoft.Web.WebView2.WinForms.dll" /out:"%HERE%ProfoundOryx.exe" "%HERE%ProfoundOryx.cs"
if errorlevel 1 goto :fail
python "%HERE%..\unchanged.py" mark "%HERE%ProfoundOryx.exe" %SRC%
echo Built: %HERE%ProfoundOryx.exe
exit /b 0
:fail
echo Build FAILED. If the window is open, close it and run this again.
exit /b 1
