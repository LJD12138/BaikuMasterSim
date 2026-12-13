@echo off
title Baiku Master Simulator - CLI
cd /d "%~dp0"
set mode=
set /p mode="Transport (serial/tcp/demo/virtual, Default: serial): "
if "%mode%"=="" set mode=serial
if /i "%mode%"=="serial" goto serial
if /i "%mode%"=="tcp" goto tcp
if /i "%mode%"=="demo" goto demo
if /i "%mode%"=="virtual" goto virtual
echo Unknown transport: %mode%
goto end

:serial
set port=
set /p port="Enter COM Port (Default: COM1): "
if "%port%"=="" set port=COM1
python main.py --cli --transport serial --port %port% --baud 115200
goto end

:tcp
set bind=
set /p bind="TCP bind (Default: 127.0.0.1:7000): "
if "%bind%"=="" set bind=127.0.0.1:7000
python main.py --cli --transport tcp --tcp-bind %bind%
goto end

:demo
python main.py --cli --transport demo
goto end

:virtual
python main.py --cli --transport virtual
goto end

:end
pause
