@echo off
rem Create the Python environment for the Facematte In-Between Generator (Windows).
rem Needs Python 3.12 from python.org (tick "Add python.exe to PATH" or use the py launcher).
setlocal
cd /d "%~dp0"
set "PY="
py -3.12 -c "" >nul 2>nul && set "PY=py -3.12"
if not defined PY (py -3 -c "" >nul 2>nul && set "PY=py -3")
if not defined PY (python -c "" >nul 2>nul && set "PY=python")
if not defined PY (
    echo Python was not found. Install Python 3.12 from https://www.python.org/downloads/
    pause
    exit /b 1
)
echo Using %PY%
%PY% -m venv .venv || goto :error
.venv\Scripts\python.exe -m pip install --upgrade pip || goto :error
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto :error
echo.
echo Done. Start the app with run_gui.bat
pause
exit /b 0
:error
echo.
echo Setup failed, see the messages above.
pause
exit /b 1
