@echo off
title Baiku Master Simulator - CLI
cd /d "%~dp0"
set /p port="Enter COM Port (Default: COM1): "
if "%port%"=="" set port=COM1
python main.py --cli --port %port% --baud 115200
pause
