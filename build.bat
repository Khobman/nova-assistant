@echo off
REM Builds dist\Nova.exe. Double-click this file on Windows (needs Python 3.10+ installed).
REM The security tests run first - if any fail, no .exe is built.
cd /d "%~dp0"
echo [1/4] Creating virtual environment...
if not exist .venv python -m venv .venv || goto :err
call .venv\Scripts\activate.bat
echo [2/4] Installing packages...
python -m pip install --upgrade pip >nul
pip install -r requirements-dev.txt || goto :err
echo [3/4] Running security tests...
python -m pytest -q || goto :testfail
echo [4/4] Building Nova.exe...
pyinstaller --noconfirm --onefile --windowed --name Nova ^
  --icon assets\nova.ico ^
  --add-data "assets;assets" ^
  --collect-all customtkinter ^
  --collect-all vosk ^
  --collect-all _sounddevice_data ^
  --collect-all ddgs --collect-all primp --collect-all lxml ^
  --hidden-import pyttsx3.drivers --hidden-import pyttsx3.drivers.sapi5 ^
  main.py || goto :err
echo.
echo Done! Your app is at dist\Nova.exe
echo Your settings and logs live in %%APPDATA%%\Nova
pause
exit /b 0
:testfail
echo.
echo Security tests FAILED - not building. Fix the failing test first.
pause
exit /b 1
:err
echo Build failed - see the error above.
pause
exit /b 1
