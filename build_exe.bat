@echo off
setlocal
cd /d "%~dp0"

REM Build Print Studio for Windows. Run this script from any working directory.
where py >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python Launcher (py) was not found. Install Python 3.10+ first.
    pause
    exit /b 1
)

py -3 -m pip install --upgrade pip
if errorlevel 1 goto :error
py -3 -m pip install -r requirements-dev.txt
if errorlevel 1 goto :error

py -3 -m pytest -q
if errorlevel 1 goto :error

py -3 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "Print Studio" --icon "print_studio.ico" ^
  --collect-all pypdfium2 print_studio.py
if errorlevel 1 goto :error

echo.
echo [SUCCESS] Build created: dist\Print Studio.exe
pause
exit /b 0

:error
echo.
echo [ERROR] Build failed. Review the error messages above.
pause
exit /b 1
