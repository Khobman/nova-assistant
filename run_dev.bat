@echo off
REM Runs Nova from source (faster for testing changes than rebuilding the .exe).
cd /d "%~dp0"
if not exist .venv (python -m venv .venv && .venv\Scripts\pip install -r requirements.txt)
.venv\Scripts\python main.py
