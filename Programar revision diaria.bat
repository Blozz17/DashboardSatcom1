@echo off
rem Programa (o quita) la "Revision diaria" en el Programador de tareas de Windows, solo para tu usuario.
rem No necesita administrador. La tarea corre "Revision diaria.bat" (solo lectura: no envia nada) y abre el Informe del dia.
setlocal
cd /d "%~dp0"
set TAREA=Satcom - Revision diaria
echo.
echo   1) Programar la revision diaria
echo   2) Quitarla
echo   3) Correrla ahora
echo.
set /p OP=Elige 1, 2 o 3: 
if "%OP%"=="2" goto quitar
if "%OP%"=="3" goto ahora
set HORA=08:30
set /p HORA=Hora de cada dia (HH:MM, Enter = 08:30): 
schtasks /Create /F /SC DAILY /ST %HORA% /TN "%TAREA%" /TR "\"%~dp0Revision diaria.bat\""
if errorlevel 1 ( echo No se pudo programar. & pause & exit /b 1 )
echo Listo: cada dia a las %HORA% se abre el Informe del dia (si el PC esta encendido y con tu sesion abierta).
pause
exit /b 0
:quitar
schtasks /Delete /F /TN "%TAREA%"
pause
exit /b 0
:ahora
schtasks /Run /TN "%TAREA%" || call "Revision diaria.bat"
pause
