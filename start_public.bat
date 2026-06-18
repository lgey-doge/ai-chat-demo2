@echo off
REM ==========================================================
REM   Start Public Service in Terminal (ASCII only)
REM ==========================================================
chcp 65001 >nul
cd /d "%~dp0"

set PORT=8000

REM --- activate venv (optional) ---
if exist .venv\Scripts\activate.bat (
    call .venv\Scripts\activate.bat
) else (
    echo [INFO] No .venv found, using system python.
)

REM --- check / download cloudflared ---
if not exist tools\ (
    mkdir tools
)
if not exist tools\cloudflared.exe (
    echo [1/3] Downloading cloudflared (~30MB, first run only)...
    curl -L --max-time 60 -o tools\cloudflared.exe https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe
    if errorlevel 1 (
        echo [ERROR] cloudflared download failed.
        echo Please download manually from:
        echo   https://github.com/cloudflare/cloudflared/releases
        echo and place cloudflared.exe in tools\
        pause
        exit /b 1
    )
    echo       Downloaded.
)

REM --- start uvicorn in background ---
echo [2/3] Starting FastAPI on 0.0.0.0:%PORT%...
start "uvicorn" /min cmd /c "python -m uvicorn backend.main:app --host 0.0.0.0 --port %PORT% > uvicorn.log 2>&1"
timeout /t 2 /nobreak >nul

REM --- start cloudflared in foreground (with log file so the GUI can tail it) ---
echo [3/3] Starting Cloudflare tunnel...
echo.
echo ============================================================
echo   Public URL will appear below. Copy it to share.
echo   Press Ctrl+C to stop the tunnel (and uvicorn).
echo ============================================================
echo.
tools\cloudflared.exe tunnel --url http://localhost:%PORT% > cloudflared.log 2>&1

REM --- cleanup on Ctrl+C ---
taskkill /F /IM cloudflared.exe 2>nul
echo.
echo Tunnel stopped.
pause
