@echo off
setlocal
cd /d "%~dp0.."

if /i "%~1"=="/nopause" set "NOPAUSE=1"

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")

%PY% --version
if errorlevel 1 (
    echo Python 3.10+ not found. Install it from python.org and try again.
    if not defined NOPAUSE pause
    exit /b 1
)

echo [1/4] Installing build requirements...
%PY% -m pip install --upgrade -r requirements.txt
if errorlevel 1 goto :fail

echo [2/4] Building with PyInstaller (onedir, noconsole, no UPX, icon). Version comes from VERSION file...
%PY% tools\make_version_info.py
if errorlevel 1 goto :fail
%PY% -m PyInstaller --noconfirm --clean scripts\PCCleaner.spec
if errorlevel 1 goto :fail

echo [3/4] Self-test (import all modules including ssl)...
set "ST=%TEMP%\pccleaner-selftest.log"
if exist "%ST%" del "%ST%"
dist\PCCleaner\PCCleaner.exe --selftest
set "EC=%ERRORLEVEL%"
if exist "%ST%" type "%ST%"
if not "%EC%"=="0" (
    echo Self-test FAILED, exit code %EC%.
    goto :fail
)
if exist "%ST%" (
    findstr /B /C:"PASS" "%ST%" >nul
    if errorlevel 1 (
        echo Self-test log does not start with PASS.
        goto :fail
    )
) else (
    echo Self-test log was not written: %ST%
    goto :fail
)
if exist "%ST%" del "%ST%"
echo Self-test passed.

echo [4/4] Done: dist\PCCleaner\PCCleaner.exe
echo Copy the whole dist\PCCleaner folder, not only the exe.
echo Tip: check dist\PCCleaner\PCCleaner.exe on virustotal.com before sharing (see README).
if not defined NOPAUSE pause
exit /b 0

:fail
echo Build FAILED. See messages above.
echo If PyInstaller does not support your Python version yet, install Python 3.13 and run: py -3.13 -m ...
if not defined NOPAUSE pause
exit /b 1
