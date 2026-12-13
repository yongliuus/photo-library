@echo off
setlocal
set "PHOTO_APP_PY=%~dp0.venv\Scripts\pythonw.exe"
if exist "%PHOTO_APP_PY%" goto launch
set "PHOTO_APP_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
if exist "%PHOTO_APP_PY%" goto launch
where pythonw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0app.py"
    exit /b
)
echo Python was not found. See README.md for setup instructions.
pause
exit /b 1
:launch
start "" "%PHOTO_APP_PY%" "%~dp0app.py"
