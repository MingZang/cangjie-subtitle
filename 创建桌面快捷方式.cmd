@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0create-desktop-shortcut.ps1"
if errorlevel 1 (
  echo.
  echo Failed to create the desktop shortcut. See the message above.
) else (
  echo.
  echo Desktop shortcut created.
)
echo.
pause
endlocal
