@echo off
rem Tests ship detection on this computer. Needs no installation and no network.
setlocal
cd /d "%~dp0"
"python\python.exe" -I -B -m shipdet_worker.cli selftest --models models --report result.txt
echo.
echo The result is in result.txt in this folder.
pause
