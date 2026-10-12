@echo off
REM Runs all tests. Do this before every commit.
cd /d "%~dp0"
if not exist .venv (python -m venv .venv && .venv\Scripts\pip install -r requirements-dev.txt)
.venv\Scripts\python -m pytest -q
pause
