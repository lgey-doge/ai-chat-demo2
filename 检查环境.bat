@echo off
REM ==========================================================
REM   Diagnostic: check if everything is in place
REM ==========================================================
chcp 65001 >/dev/null
cd /d "%~dp0"

echo.
echo === 1. Working directory ===
echo %cd%
echo.

echo === 2. Python venv ===
if exist .venv\Scripts\python.exe (
    echo OK: .venv\Scripts\python.exe exists
    .venv\Scripts\python.exe --version
) else (
    echo MISSING: .venv\Scripts\python.exe
    echo Please run: py -3.12 -m venv .venv
)
echo.

echo === 3. tkinter ===
.venv\Scripts\python.exe -c "import tkinter; print('OK: tkinter', tkinter.TkVersion)" 2>&1
echo.

echo === 4. Required packages ===
.venv\Scripts\python.exe -c "import fastapi, uvicorn, langchain, qdrant_client, chromadb, sentence_transformers, openai, bcrypt, slowapi; print('OK: all packages installed')" 2>&1
echo.

echo === 5. .env file ===
if exist .env (
    echo OK: .env exists
) else (
    echo MISSING: .env - please copy from .env.example
)
echo.

echo === 6. launcher.py ===
if exist launcher.py (
    echo OK: launcher.py exists
    .venv\Scripts\python.exe -c "import ast; ast.parse(open('launcher.py', encoding='utf-8').read()); print('OK: syntax valid')"
) else (
    echo MISSING: launcher.py
)
echo.

echo === 7. tkinter can actually open a window ===
.venv\Scripts\python.exe -c "import tkinter as tk; r=tk.Tk(); r.withdraw(); r.destroy(); print('OK: tkinter can create + destroy a window')" 2>&1
echo.
echo === Done ===
pause
