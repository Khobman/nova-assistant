@echo off
REM Builds dist\Nova\Nova.exe. Double-click this file on Windows (needs Python 3.10+ installed).
REM The security tests run first - if any fail, nothing is built.
cd /d "%~dp0"
echo [1/5] Creating virtual environment...
if not exist .venv python -m venv .venv || goto :err
call .venv\Scripts\activate.bat
echo [2/5] Installing packages (the first time takes a few minutes)...
python -m pip install --upgrade pip >nul
pip install -r requirements-dev.txt || goto :err
echo [3/5] Running security tests...
python -m pytest -q || goto :testfail
echo [4/5] Building Nova...
pyinstaller --noconfirm --onedir --windowed --name Nova ^
  --icon assets\nova.ico ^
  --add-data "assets;assets" ^
  --collect-all customtkinter ^
  --collect-all vosk ^
  --collect-all _sounddevice_data ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all tokenizers --collect-all av ^
  --collect-all playwright ^
  --collect-all uiautomation --collect-submodules comtypes ^
  --collect-all ddgs --collect-all primp --collect-all lxml ^
  --collect-all kokoro_onnx --collect-all espeakng_loader --collect-all phonemizer --collect-all onnxruntime ^
  --collect-all pystray ^
  --hidden-import pyttsx3.drivers --hidden-import pyttsx3.drivers.sapi5 ^
  --hidden-import win32com.client --hidden-import pythoncom ^
  --exclude-module speech_recognition --exclude-module matplotlib ^
  main.py || goto :err
echo [5/5] Checking the build...
dist\Nova\Nova.exe --selftest "%TEMP%\nova-selftest.json"
if errorlevel 1 (
  echo.
  echo Some parts didn't package correctly - see %TEMP%\nova-selftest.json
  type "%TEMP%\nova-selftest.json"
  pause
  exit /b 1
)
echo.
echo Done! Your app is at dist\Nova\Nova.exe  (keep the whole Nova folder together)
echo Tip: right-click Nova.exe - Send to - Desktop (create shortcut)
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
