@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python -m director
) else (
  py -3 -m director
)
if errorlevel 1 pause

