@echo off
where wt >nul 2>&1
if %errorlevel% == 0 (
    wt --title "NOVA" cmd /k "cd /d C:\projects\NOVA && venv\Scripts\activate.bat && python main.py"
) else (
    title NOVA
    cd /d "C:\projects\NOVA"
    call venv\Scripts\activate.bat
    python main.py
    pause
)
