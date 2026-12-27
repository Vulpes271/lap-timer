@echo off
setlocal
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%~dp0main.py" %*
) else (
    python "%~dp0main.py" %*
)
if errorlevel 1 (
    echo Lap Timer potrebuje Python 3.11 ali novejsi.
    pause
)
