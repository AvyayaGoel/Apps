@echo off
cd /d "%~dp0"
python -m mira.main --voice %*
pause
