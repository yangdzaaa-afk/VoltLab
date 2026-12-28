@echo off
setlocal
cd /d "%~dp0"
if exist "D:\Python\Python313\python.exe" (
    "D:\Python\Python313\python.exe" -X utf8 -m voltlab %*
) else (
    where.exe python.exe >nul 2>&1
    if errorlevel 1 (
        py -3 -X utf8 -m voltlab %*
    ) else (
        python -X utf8 -m voltlab %*
    )
)
set "status=%errorlevel%"
if not "%status%"=="0" if "%~1"=="" pause
exit /b %status%
