@echo off
rem PC Cleaner 2.6 - zapusk s fleshki ot imeni administratora
cd /d "%~dp0"
net session >nul 2>&1
if %errorlevel%==0 goto run
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" >nul 2>&1
if errorlevel 1 (
  echo Ne udalos zapustit ot imeni administratora. Nazhmite PRAVOJ knopkoj na PCCleaner.exe -^> Zapusk ot imeni administratora.
  pause
)
exit /b
:run
start "" "%~dp0PCCleaner.exe"
