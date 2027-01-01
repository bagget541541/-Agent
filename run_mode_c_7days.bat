@echo off
chcp 65001 >nul 2>nul
set PYTHONIOENCODING=utf-8
set PYTHONLEGACYWINDOWSSTDIO=utf-8
title Mode C - Bank Announcements - Last 7 Days

cd /d "%~dp0"
echo ============================================================
echo   Mode C: Bank announcements from the last 7 days
echo ============================================================
echo.
echo Running: python -X utf8 _agent.py --mode c --bank-days 7
echo.
python -X utf8 _agent.py --mode c --bank-days 7

echo.
echo Exit code: %ERRORLEVEL%
pause
