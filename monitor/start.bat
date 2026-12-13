@echo off
setlocal
cd /d "%~dp0"

if not exist "%~dp0index.html" (
  echo [ERROR] index.html not found
  pause
  exit /b 1
)

echo ============================================
echo   V100-S23 Realtime Monitor
echo   http://127.0.0.1:8770
echo   Ctrl+C to stop
echo ============================================
echo.

start "" http://127.0.0.1:8770
python server.py

echo.
echo [server stopped]
pause
