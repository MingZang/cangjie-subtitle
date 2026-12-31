@echo off
setlocal
cd /d "%~dp0"
set "QZ_DIR=%~dp0"

set "QZ_EXE="
for %%F in ("%~dp0*.exe") do if not defined QZ_EXE set "QZ_EXE=%%~fF"
if not defined QZ_EXE (
  echo Launcher exe not found.
  pause
  exit /b 1
)

rem If this script is already elevated, launch directly; otherwise ask UAC to elevate the launcher.
net session >nul 2>&1
if not errorlevel 1 (
  start "" "%QZ_EXE%"
  exit /b 0
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath $env:QZ_EXE -WorkingDirectory $env:QZ_DIR -Verb RunAs"
if errorlevel 1 (
  echo Administrator launch cancelled or failed.
  pause
)
exit /b
