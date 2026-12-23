@echo off
rem Start ePubLib. The first run creates a Python environment and installs Flask.
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
if not exist ".venv\Scripts\python.exe" (
    echo Setting up ePubLib for the first time...
    %PY% -m venv .venv || goto :nopython
)
rem Installs anything new in requirements.txt (quick when everything is already there).
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto :error
:run
".venv\Scripts\python.exe" app.py
rem Code 3 means a software update was installed: install new requirements and start again.
if errorlevel 3 if not errorlevel 4 (
    ".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
    goto :run
)
goto :eof

:nopython
echo.
echo Python was not found. Install Python 3.11 or newer from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" during setup, then run start.bat again.
pause
goto :eof

:error
echo.
echo Something went wrong while installing. See the messages above.
pause
