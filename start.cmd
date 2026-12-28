@echo off
cd /d "%~dp0"
"D:\Python\Python313\python.exe" -X utf8 app.py
if errorlevel 1 pause
