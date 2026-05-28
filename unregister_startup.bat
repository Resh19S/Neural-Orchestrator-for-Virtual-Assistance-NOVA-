@echo off
:: Removes the NOVA auto-start task from Task Scheduler.
set TASK_NAME=NOVA Voice Assistant

schtasks /Delete /TN "%TASK_NAME%" /F
if %errorlevel% == 0 (
    echo [OK] NOVA startup task removed.
) else (
    echo [FAIL] Task not found or could not be removed.
)
pause
