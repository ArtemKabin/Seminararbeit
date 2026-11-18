@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (echo Python wurde nicht gefunden. Bitte Python 3.10+ installieren. & pause & exit /b 1)
python app.py %*
pause
