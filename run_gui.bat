@echo off
rem Launch the Facematte In-Between Generator (Windows).
rem Arguments (keyframes, folders or a .fmsession file) are passed on.
set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
    echo The Python environment is missing. Run setup.bat first.
    pause
    exit /b 1
)
rem pythonw runs without a console window; errors go to %TEMP%\facematte_gen.log
start "" "%PYW%" "%~dp0facematte_gui.py" %*
