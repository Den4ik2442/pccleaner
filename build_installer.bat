@echo off
setlocal EnableExtensions
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
rem Builds PCCleaner.exe (PyInstaller, ssl bundled, self-test) and then the installer PCCleaner_X_Y_Setup.exe.
rem The version is read once from the VERSION file in the project root.
rem Needs: Python 3.10+ and Inno Setup (free: https://jrsoftware.org/isdl.php).

for /f "usebackq delims=" %%V in ("%~dp0VERSION") do set "VER=%%V"
if not defined VER (
    echo VERSION file is missing or empty.
    goto :fail
)
for /f "delims=" %%S in ('%PY% tools\make_version_info.py --short') do set "VER_US=%%S"
if not defined VER_US goto :fail
echo Version: %VER%

call "%~dp0build_exe.bat" /nopause
if errorlevel 1 goto :fail

set "ISCC="
rem 1) standard folders, any version
for /d %%D in ("%ProgramFiles(x86)%\Inno Setup*" "%ProgramFiles%\Inno Setup*" "%LocalAppData%\Programs\Inno Setup*") do (
    if exist "%%~D\ISCC.exe" set "ISCC=%%~D\ISCC.exe"
)
rem 2) uninstall records in the registry
if not defined ISCC call :fromreg
rem 3) PATH
if not defined ISCC (
    for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do set "ISCC=%%I"
)
rem 4) ask the user
if not defined ISCC (
    echo.
    echo Inno Setup compiler ISCC.exe was not found automatically.
    echo Find the folder where Inno Setup is installed, for example
    echo   C:\Program Files ^(x86^)\Inno Setup 6
    set /p "ISDIR=Paste that folder path here and press Enter: "
    if defined ISDIR if exist "%ISDIR:"=%\ISCC.exe" set "ISCC=%ISDIR:"=%\ISCC.exe"
)
if not defined ISCC (
    echo ISCC.exe not found. Install Inno Setup from https://jrsoftware.org/isdl.php and run this file again.
    goto :fail
)

echo Using: %ISCC%
echo Building installer...
"%ISCC%" /DAppVersion=%VER% /DAppVerShort=%VER_US% installer\PCCleaner.iss
if errorlevel 1 goto :fail

echo Generating SHA256SUMS.txt and version.json for GitHub Releases...
%PY% updater.py --metadata installer\Output\PCCleaner_%VER_US%_Setup.exe %VER% installer\Output
if errorlevel 1 goto :fail

echo.
echo DONE: installer\Output\PCCleaner_%VER_US%_Setup.exe
echo Also upload installer\Output\SHA256SUMS.txt (and version.json) to the GitHub release.
echo Check it on virustotal.com before sharing (see README).
pause
exit /b 0

:fromreg
for %%K in ("HKLM\SOFTWARE\WOW6432Node" "HKLM\SOFTWARE" "HKCU\SOFTWARE") do (
    for %%V in (7 6 5) do (
        for /f "tokens=2,*" %%A in ('reg query "%%~K\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup %%V_is1" /v InstallLocation 2^>nul ^| find "InstallLocation"') do (
            if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
        )
    )
)
exit /b 0

:fail
echo.
echo FAILED. Take a screenshot of this window.
pause
exit /b 1
