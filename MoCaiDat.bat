@echo off
rem Opens the alarm settings window without a console.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0settings_gui.py"
