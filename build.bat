@echo off
REM Builds dist\Nova.exe. Double-click this file on Windows (needs Python 3.10+ installed).
cd /d "%~dp0"
echo [1/3] Creating virtual environment...
python -m venv .venv || goto :err
call .venv\Scripts\activate.bat
echo [2/3] Installing packages...
python -m pip install --upgrade pip >nul
pip install -r requirements.txt || goto :err
echo [3/3] Building Nova.exe...
pyinstaller --noconfirm --onefile --windowed --name Nova ^
  --icon assets\nova.ico ^
  --add-data "assets;assets" ^
  --collect-all customtkinter ^
  --hidden-import pyttsx3.drivers --hidden-import pyttsx3.drivers.sapi5 ^
  main.py || goto :err
echo.
echo Done! Your app is at dist\Nova.exe
echo First launch creates config.json next to it - edit that to add apps, sites and accounts.
pause
exit /b 0
:err
echo Build failed - see the error above.
pause
exit /b 1
