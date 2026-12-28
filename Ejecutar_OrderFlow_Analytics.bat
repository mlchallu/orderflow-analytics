@echo off
setlocal
cd /d "%~dp0"
echo ==========================================
echo   OrderFlow Analytics - Apapacho
echo ==========================================
echo.
"C:\ProgramData\miniconda3\envs\DScienceEnv\python.exe" "%~dp0analytics_menu.py"
echo.
echo ------------------------------------------
echo Proceso terminado. Presiona una tecla para cerrar.
pause >nul

