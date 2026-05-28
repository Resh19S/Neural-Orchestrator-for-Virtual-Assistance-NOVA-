@echo off
where wt >nul 2>&1
if %errorlevel% == 0 (
    wt --title "NOVA [TEXT MODE]" cmd /k "cd /d C:\projects\NOVA && venv\Scripts\activate.bat && python main.py --text"
) else (
    title NOVA [TEXT MODE]
    cd /d "C:\projects\NOVA"
    call venv\Scripts\activate.bat
    python main.py --text
    pause
)
