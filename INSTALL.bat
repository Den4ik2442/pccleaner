@echo off
setlocal
cd /d "%~dp0"
if /i "%~1"=="copy" goto copy

call "%~dp0build_exe.bat" /nopause
if errorlevel 1 goto fail

echo Installing to Program Files. Click YES in the Windows prompt.
set "SELF=%~f0"
powershell -NoProfile -Command "try { $p = Start-Process -FilePath $env:SELF -ArgumentList 'copy' -Verb RunAs -Wait -PassThru -ErrorAction Stop; exit $p.ExitCode } catch { exit 1 }"
if errorlevel 1 goto fail

echo.
echo DONE. PC Cleaner icon is on your desktop.
pause
exit /b 0

:copy
rem This part runs with administrator rights.
set "APP=%ProgramFiles%\PCCleaner"
if not exist "%~dp0dist\PCCleaner\PCCleaner.exe" exit /b 1
taskkill /f /im PCCleaner.exe >nul 2>nul
timeout /t 2 /nobreak >nul
robocopy "%~dp0dist\PCCleaner" "%APP%" /MIR >nul
if errorlevel 8 exit /b 1
powershell -NoProfile -Command "$ErrorActionPreference = 'Stop'; $w = New-Object -ComObject WScript.Shell; foreach ($d in 'CommonDesktopDirectory','CommonPrograms') { $s = $w.CreateShortcut((Join-Path ([Environment]::GetFolderPath($d)) 'PC Cleaner.lnk')); $s.TargetPath = Join-Path $env:APP 'PCCleaner.exe'; $s.WorkingDirectory = $env:APP; $s.Save() }"
if errorlevel 1 exit /b 1
exit /b 0

:fail
echo.
echo FAILED. Take a screenshot of this window.
pause
exit /b 1
