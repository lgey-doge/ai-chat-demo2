@echo off
REM ==========================================================
REM   Stop All Services
REM ==========================================================
chcp 65001 >nul
echo Stopping all services...
taskkill /F /IM cloudflared.exe 2>nul
taskkill /F /FI "WINDOWTITLE eq uvicorn*" 2>nul
echo Done.
timeout /t 2 /nobreak >nul
