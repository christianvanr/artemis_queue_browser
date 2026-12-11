@echo off
rem Builds a single-file executable with PyInstaller: dist\artemis-browser.exe
rem Build it on Windows for Windows (PyInstaller cannot cross-compile).
rem config.dat / exports / backups live next to the .exe.
rem   build.cmd --no-pause   do not wait for a key at the end
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    call install.cmd --no-pause || goto failed
)

".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check pyinstaller || goto failed
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --name artemis-browser ^
    --collect-all textual --collect-all rich run_artemis_browser.py || goto failed

echo.
echo Built dist\artemis-browser.exe (copy it to any folder; it keeps config.dat next to itself).
if /i not "%~1"=="--no-pause" pause
exit /b 0

:failed
echo.
echo Build failed.
if /i not "%~1"=="--no-pause" pause
exit /b 1
