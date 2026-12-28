@echo off
setlocal
cd /d "%~dp0"
if exist "D:\Python\Python313\python.exe" (
    "D:\Python\Python313\python.exe" -X utf8 app.py
) else (
    where.exe python.exe >nul 2>&1
    if errorlevel 1 (
        py -3 -X utf8 app.py
    ) else (
        python -X utf8 app.py
    )
)
if errorlevel 1 pause
endlocal
