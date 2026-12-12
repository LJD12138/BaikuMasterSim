@echo off
title Baiku Master Simulator - GUI
cd /d "%~dp0"
python main.py
if errorlevel 1 pause
