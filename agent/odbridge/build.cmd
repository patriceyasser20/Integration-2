@echo off
rem Builds ProfoundOD.exe with the C# compiler that comes with Windows (.NET Framework 4.x).
rem 32-bit, because Open Dental's own files are 32-bit.
setlocal
set CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe
if not exist "%CSC%" (
  echo The C# compiler that comes with Windows wasn't found at %CSC%
  exit /b 1
)
rem the same code: the same file is kept, so Microsoft Defender knows it already (agent\unchanged.py)
set SRC="%~dp0ProfoundOD.cs" "%~dp0ProfoundODUI.cs" "%~dp0ProfoundODMark.cs" "%~dp0ProfoundODUia.cs" "%~dp0ProfoundODWho.cs" "%~dp0ProfoundODEdit.cs" "%~dp0ProfoundODShow.cs" "%~dp0ProfoundODJob.cs" "%~dp0ProfoundODMove.cs" "%~dp0ProfoundODConfirm.cs" "%~dp0ProfoundODBreak.cs" "%~dp0ProfoundODNewPat.cs" "%~dp0ProfoundODBirth.cs" "%~dp0ProfoundODProcs.cs" "%~dp0ProfoundODServe.cs" "%~dp0ProfoundODWait.cs" "%~dp0ProfoundODBoot.cs" "%~dp0ProfoundODEyes.cs" "%~dp0ProfoundODFast.cs" "%~dp0build.cmd"
python "%~dp0..\unchanged.py" check "%~dp0ProfoundOD.exe" %SRC%
if not errorlevel 1 (
  echo Unchanged: %~dp0ProfoundOD.exe
  exit /b 0
)
"%CSC%" /nologo /lib:"%WINDIR%\Microsoft.NET\Framework\v4.0.30319\WPF" /platform:x86 /target:exe /optimize+ /r:System.Security.dll /r:System.Drawing.dll /r:System.ServiceProcess.dll /r:UIAutomationClient.dll /r:UIAutomationTypes.dll /r:WindowsBase.dll /out:"%~dp0ProfoundOD.exe" "%~dp0ProfoundOD.cs" "%~dp0ProfoundODUI.cs" "%~dp0ProfoundODMark.cs" "%~dp0ProfoundODUia.cs" "%~dp0ProfoundODWho.cs" "%~dp0ProfoundODEdit.cs" "%~dp0ProfoundODShow.cs" "%~dp0ProfoundODJob.cs" "%~dp0ProfoundODMove.cs" "%~dp0ProfoundODConfirm.cs" "%~dp0ProfoundODBreak.cs" "%~dp0ProfoundODNewPat.cs" "%~dp0ProfoundODBirth.cs" "%~dp0ProfoundODProcs.cs" "%~dp0ProfoundODServe.cs" "%~dp0ProfoundODWait.cs" "%~dp0ProfoundODBoot.cs" "%~dp0ProfoundODEyes.cs" "%~dp0ProfoundODFast.cs"
if errorlevel 1 (
  echo Build FAILED.
  exit /b 1
)
python "%~dp0..\unchanged.py" mark "%~dp0ProfoundOD.exe" %SRC%
echo Built: %~dp0ProfoundOD.exe
