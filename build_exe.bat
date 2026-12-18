@echo off
setlocal
cd /d "%~dp0"

echo ==========================================
echo          Print Studio - Windows Build
echo ==========================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python 3.9 or newer was not found.
    echo Install Python and enable "Add Python to PATH".
    pause
    exit /b 1
)

python -m pip install --upgrade pip
if errorlevel 1 goto :error

python -m pip install pypdf pypdfium2 pillow pyinstaller tkinterdnd2 pytest
if errorlevel 1 goto :error

echo.
echo Running automated engine tests...
python -m pytest -q test_print_studio.py
if errorlevel 1 goto :error

echo.
echo Building standalone application...
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "Print Studio" ^
  --icon "print_studio.ico" ^
  --collect-all pypdfium2 ^
  --collect-all PIL ^
  --collect-all tkinterdnd2 ^
  "print_studio.py"
if errorlevel 1 goto :error

echo.
echo BUILD SUCCESSFUL
echo Output: "%~dp0distPrint Studio.exe"
echo.
pause
exit /b 0

:error
echo.
echo BUILD FAILED. Review the error messages above.
pause
exit /b 1
