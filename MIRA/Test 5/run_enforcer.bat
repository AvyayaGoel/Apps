@echo off
cd /d "%~dp0"
python -m mira.enforcer_server --data-dir data
pause
