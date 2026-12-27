@echo off
rem Ends the scheduled alarm and any alarm started with --wake.
schtasks /End /TN "WebcamAlarm"
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%%'\" | Where-Object CommandLine -like '*%~dp0alarm.py*' | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo Da tat bao thuc.
timeout /t 2 >nul
