@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo Social Video Knowledge - Windows dependency setup
echo This installs into this folder's .venv only. Python 3.11 or 3.12 is recommended.
echo No account login, ASR model or scheduled task will be created.
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3.12 -c "import sys" >nul 2>nul
if not errorlevel 1 goto use_py312
py -3.11 -c "import sys" >nul 2>nul
if not errorlevel 1 goto use_py311
py -3 -B "scripts\setup_env.py" --media --douyin
goto check_result
:use_py312
py -3.12 -B "scripts\setup_env.py" --media --douyin
goto check_result
:use_py311
py -3.11 -B "scripts\setup_env.py" --media --douyin
goto check_result
:use_python
python -B "scripts\setup_env.py" --media --douyin
:check_result
if errorlevel 1 goto failed
echo.
echo Dependency setup completed. Read README.md for WorkBuddy import and first use.
echo If Edge/Chrome is unavailable, run setup_env.py with --douyin --browser.
pause
exit /b 0
:failed
echo.
echo Setup failed. Read the error above. No successful installation is claimed.
echo Install Python 3.11/3.12 if missing, then retry. Nothing was deleted.
pause
exit /b 1
