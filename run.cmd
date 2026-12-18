@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYTHON_WITHOUT_DEPS="

call :probe ".\.venv\Scripts\python.exe"
if not errorlevel 1 goto :run
call :probe python.exe
if not errorlevel 1 goto :run
call :probe py.exe -3
if not errorlevel 1 goto :run
call :probe python3.exe
if not errorlevel 1 goto :run

if defined PYTHON_WITHOUT_DEPS (
    echo Dipendenze Python mancanti. Esegui dalla cartella Melixsa:
    echo %PYTHON_WITHOUT_DEPS% -m pip install -r requirements.txt
) else (
    echo Python 3.10 o successivo non trovato. Installa Python per Windows e riapri il terminale.
    echo Per la configurazione di Melixsa consulta README.it.md.
)
popd
exit /b 1

:run
"%MELIXSA_PYTHON%" %MELIXSA_PYTHON_OPTION% selfbot.py %*
set "MELIXSA_EXIT=%ERRORLEVEL%"
popd
exit /b %MELIXSA_EXIT%

:probe
"%~1" %2 -B Cogs\core\python_check.py >nul 2>&1
if "%ERRORLEVEL%"=="0" (
    set "MELIXSA_PYTHON=%~1"
    set "MELIXSA_PYTHON_OPTION=%2"
    exit /b 0
)
if "%ERRORLEVEL%"=="3" if not defined PYTHON_WITHOUT_DEPS set "PYTHON_WITHOUT_DEPS=%~1 %2"
exit /b 1
