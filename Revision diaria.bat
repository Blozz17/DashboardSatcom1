@echo off
rem Revision diaria (Pendientes, solo lectura): busca lo que quedo mal y abre el Informe del dia en el navegador.
rem Usa el mySatcom.config del perfil (o pasalo: "Revision diaria.bat" --config C:\MySatcom\mySatcom.config).
rem Para que corra solo cada manana: Programador de tareas > Crear tarea basica > Diariamente 7:30 > Iniciar programa > este .bat
cd /d "%~dp0"
python pendientes.py --ensayo --html --dias 2 %*
if errorlevel 1 pause
