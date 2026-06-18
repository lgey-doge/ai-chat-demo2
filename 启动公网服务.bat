@echo off
REM ==========================================================
REM   AI Chat Public Launcher (ASCII only)
REM
REM   One-time setup:
REM     1. Ensure cloudflared is downloaded (4-mirror fallback)
REM   Every-time launch:
REM     2. Launch the GUI (no console window)
REM
REM   Closing the GUI returns control to this terminal,
REM   which then auto-closes after 3 seconds.
REM ==========================================================
chcp 65001 >nul
cd /d "%~dp0"

echo ==========================================
echo   AI Chat Launcher
echo ==========================================
echo.

REM --- step 1: ensure venv ---
if not exist .venv\Scripts\pythonw.exe (
    echo [ERROR] .venv\Scripts\pythonw.exe not found.
    echo Please run:
    echo     py -3.12 -m venv .venv
    echo     .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

REM --- step 2: ensure cloudflared (ONE-TIME download) ---
set CLOUDFLARED=tools\cloudflared.exe
if exist "%CLOUDFLARED%" goto launch_gui

echo [1/2] cloudflared not found, downloading ~54MB (one-time)...
echo This shows a progress bar. Trying up to 4 mirrors.
echo.

if not exist tools\ mkdir tools
if exist "%CLOUDFLARED%.tmp" del "%CLOUDFLARED%.tmp" 2>nul

REM --- subroutine: try downloading from a single URL ---
goto try_first

:try_url
REM args: %1=URL, %2=LABEL
echo Trying %~2...
if exist "%CLOUDFLARED%.tmp" del "%CLOUDFLARED%.tmp" 2>nul
where curl >nul 2>&1
if errorlevel 1 (
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
        "try { Invoke-WebRequest -Uri '%~1' -OutFile '%CLOUDFLARED%.tmp' -UseBasicParsing -TimeoutSec 180 } catch { exit 1 }" 2>nul
) else (
    curl -L -# --max-time 180 -o "%CLOUDFLARED%.tmp" "%~1" 2>nul
)
if exist "%CLOUDFLARED%.tmp" (
    echo   OK.
    exit /b 0
)
echo   FAILED.
exit /b 1

REM --- try each mirror in order ---
:try_first
call :try_url "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" "1/4 GitHub official"
if not errorlevel 1 goto download_done
call :try_url "https://gh-proxy.com/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" "2/4 gh-proxy.com"
if not errorlevel 1 goto download_done
call :try_url "https://ghfast.top/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" "3/4 ghfast.top"
if not errorlevel 1 goto download_done
call :try_url "https://mirror.ghproxy.com/https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" "4/4 mirror.ghproxy.com"
if not errorlevel 1 goto download_done

echo.
echo [ERROR] All 4 mirrors failed. Network problem.
echo Please manually download cloudflared-windows-amd64.exe from
echo   https://github.com/cloudflare/cloudflared/releases/latest
echo and place it at: %cd%\%CLOUDFLARED%
echo.
pause
exit /b 1

:download_done
move /y "%CLOUDFLARED%.tmp" "%CLOUDFLARED%" >nul
echo.
echo OK. cloudflared installed at: %CLOUDFLARED%
echo.

:launch_gui
REM --- step 3: launch GUI ---
echo [2/2] Launching GUI...
.venv\Scripts\pythonw.exe launcher.py 2> launcher-error.log

REM When GUI closes, fall through here
echo.
echo GUI closed. (Double-click this bat again to restart.)
timeout /t 3 /nobreak >nul
