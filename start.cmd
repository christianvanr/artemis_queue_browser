@echo off
rem Starts the Artemis Queue Browser using the venv in this folder.
rem   start.cmd                        start and pick a profile
rem   start.cmd --profile production   connect directly to a profile
rem Profiles (url, user, password) are managed in the app; stored encrypted in config.dat.
cd /d "%~dp0"

rem Window size (columns x lines). Adjust as you like.
set COLS=154
set LINES=40

rem Pass all arguments through (e.g. --profile production); --run is internal.
set "EXTRA=%*"
if /i "%~1"=="--run" (
    set "EXTRA="
    if not "%~2"=="" set "EXTRA=%*"
)
if /i "%~1"=="--run" (
    if defined EXTRA set "EXTRA=%EXTRA:*--run =%"
    goto run
)

rem Step 1: restart as administrator (UAC prompt).
net session >nul 2>&1
if errorlevel 1 (
    if defined EXTRA (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%EXTRA%' -Verb RunAs"
    ) else (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    )
    if errorlevel 1 (
        echo Administrator rights were not granted.
        pause
    )
    exit /b
)

rem Step 2: open Windows Terminal with the right size (also runs as administrator).
where wt >nul 2>nul && (
    start "" wt --size %COLS%,%LINES% -d "%~dp0." cmd /c ""%~f0" --run %EXTRA%"
    exit /b
)

rem Classic console window (if Windows Terminal is not installed).
mode con: cols=%COLS% lines=%LINES% >nul 2>nul

:run
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    python -m venv .venv || goto failed
    ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto failed
)
call .venv\Scripts\activate.bat

python -m artemis_browser %EXTRA%

rem Keep the window open on errors so you can read the message.
if errorlevel 1 pause
exit /b

:failed
echo Installation failed.
pause
