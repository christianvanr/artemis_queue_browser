@echo off
rem Installs the Artemis Queue Browser: creates .venv and installs requirements.txt.
rem   install.cmd              create the venv (if needed) and install/update the packages
rem   install.cmd --clean      remove .venv first and build it from scratch
rem   install.cmd --no-pause   do not wait for a key at the end (used by start.cmd)
rem Run it again after a "git pull" that changed requirements.txt.
setlocal
cd /d "%~dp0"

set "CLEAN="
set "NOPAUSE="
:args
if "%~1"=="" goto args_done
if /i "%~1"=="--clean" set "CLEAN=1"
if /i "%~1"=="--no-pause" set "NOPAUSE=1"
shift
goto args
:args_done

rem Find Python 3.9+: prefer the "py" launcher, fall back to "python".
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo Python 3.9 or newer was not found.
    echo Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^)
    echo or run:  winget install Python.Python.3.12
    goto failed
)
for /f "delims=" %%v in ('%PY% -c "import sys; print(sys.version.split()[0])"') do echo Using Python %%v

if defined CLEAN if exist ".venv" (
    echo Removing existing .venv ...
    rmdir /s /q ".venv" || goto failed
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment in .venv ...
    %PY% -m venv .venv || goto failed
)

echo Installing packages from requirements.txt ...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check --upgrade pip || goto failed
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || goto failed

rem Quick check that the app can be imported.
".venv\Scripts\python.exe" -c "import textual, requests, artemis_browser" || goto failed

echo.
echo Installation complete. Start the browser with start.cmd
if not defined NOPAUSE pause
exit /b 0

:failed
echo.
echo Installation failed.
if not defined NOPAUSE pause
exit /b 1
