@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
    echo Creating Python 3.12 environment...
    py -3.12 -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import polars,duckdb,pyarrow,fastexcel,frictionless,openpyxl,yaml,chardet,numpy,psutil,ijson" >nul 2>&1
if errorlevel 1 (
    echo Installing pinned dependencies for this project...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
echo Open http://127.0.0.1:8765 in your browser after the server starts.
".venv\Scripts\python.exe" -B main.py serve --port 8765
if errorlevel 1 goto failed
exit /b 0
:failed
echo.
echo DTS failed to start. Check Python 3.12, dependencies, and whether port 8765 is available.
pause
exit /b 1
