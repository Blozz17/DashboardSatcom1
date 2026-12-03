@echo off
rem Corre las pruebas automaticas de las herramientas (pruebas\test_*.py). Solo usa Python, sin librerias extra.
cd /d "%~dp0"
set PY=
where py >nul 2>&1 && set PY=py
if "%PY%"=="" set PY=python
%PY% pruebas\correr_todas.py
if errorlevel 1 ( echo. & echo HAY PRUEBAS QUE FALLAN. ) else ( echo. & echo Todas las pruebas pasan. )
pause
