@echo off
:: Registers NOVA to auto-start when you unlock Windows (via Task Scheduler)
:: Run this ONCE as Administrator to set it up.

set TASK_NAME=NOVA Voice Assistant
set NOVA_DIR=C:\projects\NOVA
set NOVA_BAT=%NOVA_DIR%\launch_nova_text.bat

echo Registering NOVA startup task...

:: Delete old task if it exists (ignore error if it doesn't)
schtasks /Delete /TN "%TASK_NAME%" /F >nul 2>&1

:: Create the task:
::   Trigger: on workstation unlock (event ID 4801 in Security log)
::   Action:  run launch_nova_text.bat
::   Run as:  current user, only when logged on
schtasks /Create ^
  /TN "%TASK_NAME%" ^
  /TR "\"%NOVA_BAT%\"" ^
  /SC ONEVENT ^
  /EC Security ^
  /MO "*[System[EventID=4801]]" ^
  /RL HIGHEST ^
  /IT ^
  /F

if %errorlevel% == 0 (
    echo.
    echo [OK] NOVA will now start automatically when you unlock your PC.
    echo      Task name: %TASK_NAME%
    echo.
    echo To remove it later, run: schtasks /Delete /TN "%TASK_NAME%" /F
) else (
    echo.
    echo [FAIL] Could not create task. Make sure you ran this as Administrator.
    echo        Right-click register_startup.bat and select "Run as administrator".
)
pause
