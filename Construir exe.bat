@echo off
rem ==========================================================================
rem  Construir exe.bat  v3.5 - Arma la carpeta SatcomHerramientas (el .exe + sus librerias)
rem  cambio v3.5 (03/12/2026): PySide6 fijo en 6.6.3.1. Qt 6.12 no abre en Windows 10 LTSB 2016 (build 14393),
rem  que es lo que traen los CAPS de Simphony (probado en MARINA). No subirlo sin probar en un CAPS.
rem  Correlo en un equipo CON Python (el de la casa), dentro de esta carpeta.
rem
rem  Que hace distinto a la v1 (para que el antivirus y Windows no desconfien):
rem    - Carpeta (--onedir) en vez de un solo .exe que se descomprime en TEMP al abrir:
rem      ese "auto-extraerse" es lo que mas falsos positivos da en los antivirus.
rem    - Sin UPX (los .exe comprimidos con UPX parecen empaquetados de malware).
rem    - Con icono y datos de version (autor, descripcion, version) en Propiedades.
rem    - Pide permisos normales (no administrador).
rem    - Firma digital opcional (paso 4) y huella SHA256 para comprobar que nadie lo cambio.
rem
rem  v3.4: Construir exe.bat /unico  (o doble clic en "Construir exe unico.bat")
rem    Arma UN SOLO SatcomHerramientas.exe, sin carpeta _internal ni .zip. Es mas comodo de
rem    llevar, pero se descomprime en TEMP al abrir (tarda unos segundos mas y algunos
rem    antivirus lo marcan mas que la carpeta).
rem
rem  v3.6 (15/12/2026): una edicion por armado.  Construir exe.bat /edicion escritorio|servidor
rem    Sin la opcion = escritorio. Lo que lleva cada edicion sale de ediciones.json (armar_edicion.py).
rem    Salen SatcomHerramientas_Escritorio / SatcomHerramientas_Servidor, con edicion.txt al lado del .exe.
rem    Se puede combinar con /unico, /sin-pruebas y /bootloader.
rem
rem  Opcional:  Construir exe.bat /bootloader
rem    Recompila el arranque de PyInstaller en tu equipo (lo recomienda PyInstaller cuando un
rem    antivirus marca el .exe). Necesita "Visual Studio Build Tools" (C++) y correr este .bat
rem    desde "x64 Native Tools Command Prompt".
rem ==========================================================================
rem Archivos de todas las ediciones (referencia; lo que lleva cada una sale de ediciones.json): satcom_app.py satcom_dashboard.py satcom_theme.py satcom_sesion.py satcom_core.py avisos_ui.py visor_json.py ediciones.py ediciones.json estado_documento.py informe_dia.py seguimiento.py resumen_hoy.py cierre.py desofuscar.py consulta_tramas.py reprocesar_opciones.py recomendador.py recomendador_reglas.json zoho_desk.py cr_reemision_nucleo.py reglas_pais.json catalogo_bolivia.json fuentes satcom.ico flip_rx.py mapa_buckets.py reproceso_comprobantes.py doctor_tramas.py in_a_dto.py brujula.py desofuscador.html envio_trama.py reproceso_web.py conciliador.py pendientes.py reprocesador_simphony.py reprocesador_tramas.py rescate_ftp.py reemision_cr.py revisor_simphony.py reenvio_simphony.py diagnostico_mysatcom.py cargar_logs_bd.py pulso_centro.py diagnostico_sp.py micros_carga.py
setlocal EnableExtensions
cd /d "%~dp0"
rem v3.4: opciones en cualquier orden
set UNICO=
set SINPRUEBAS=
set BOOT=
set EDICION=escritorio
:args
if "%~1"=="" goto :args_fin
if /i "%~1"=="/unico" set UNICO=1
if /i "%~1"=="/sin-pruebas" set SINPRUEBAS=1
if /i "%~1"=="/bootloader" set BOOT=1
if /i "%~1"=="/edicion" ( set "EDICION=%~2" & shift )
shift
goto :args
:args_fin
set MODO=--onedir
if defined UNICO set MODO=--onefile
set PY=
where py >nul 2>&1 && set PY=py
if "%PY%"=="" where python >nul 2>&1 && set PY=python
if "%PY%"=="" (
  echo No encuentro Python en este equipo. Este paso se hace en un equipo que si lo tenga.
  pause
  exit /b 1
)
set NOMBRE=
for /f "delims=" %%N in ('%PY% armar_edicion.py %EDICION% --nombre') do set NOMBRE=%%N
if "%NOMBRE%"=="" ( echo Edicion desconocida: %EDICION%. Usa /edicion escritorio o /edicion servidor. & pause & exit /b 1 )
if not exist version_satcom.txt ( echo Falta version_satcom.txt en esta carpeta. & pause & exit /b 1 )
%PY% armar_edicion.py %EDICION% --faltan
if errorlevel 1 ( echo Faltan los archivos de arriba para la edicion %EDICION%. & pause & exit /b 1 )
echo Edicion: %EDICION%  ^(%NOMBRE%^)

echo [1/5] Preparando un entorno aparte (no toca tu Python)...
if not exist ".venv_exe\Scripts\python.exe" %PY% -m venv .venv_exe || ( echo No se pudo crear el entorno. & pause & exit /b 1 )
set VPY=.venv_exe\Scripts\python.exe

echo [2/5] Instalando PyInstaller, PySide6 y pyodbc (solo la primera vez tarda)...
%VPY% -m pip install --disable-pip-version-check -q --upgrade pip pyinstaller PySide6-Essentials==6.6.3.1 pyodbc || ( echo Fallo la instalacion. Revisa internet. & pause & exit /b 1 )
if defined BOOT call :bootloader || ( pause & exit /b 1 )
%VPY% -m pip freeze > versiones_build.txt

set ARGS_ED=
for /f "usebackq delims=" %%L in (`%VPY% armar_edicion.py %EDICION% --linea`) do set "ARGS_ED=%%L"
if not defined ARGS_ED ( echo No se pudo leer ediciones.json. & pause & exit /b 1 )

rem v3.3: pruebas automaticas antes de armar (saltarlas: Construir exe.bat /sin-pruebas)
if not defined SINPRUEBAS if exist pruebas\correr_todas.py (
  echo      Corriendo las pruebas...
  %VPY% pruebas\correr_todas.py || ( echo Fallaron pruebas: no se arma el .exe. Corrige o usa /sin-pruebas. & pause & exit /b 1 )
)
rem v3.3: la version del .exe sale de VERSION de satcom_dashboard.py (antes quedaba fija en 1.1.0.0)
if exist version_exe.py %VPY% version_exe.py || ( echo No se pudo poner la version. & pause & exit /b 1 )
rem v3.3: el .spec lo regenera PyInstaller en cada construccion con estas opciones; no se edita a mano
echo [3/5] Armando la carpeta del programa (2 a 5 minutos)...
%VPY% -m PyInstaller --noconfirm --clean %MODO% --windowed --noupx --name %NOMBRE% ^
  --icon satcom.ico --version-file version_satcom.txt ^
  --paths . --exclude-module tkinter ^
  %ARGS_ED% ^
  satcom_app.py || ( echo No se pudo armar el programa. Mira los mensajes de arriba. & pause & exit /b 1 )
set "EXE=dist\%NOMBRE%\%NOMBRE%.exe"
if defined UNICO set "EXE=dist\%NOMBRE%.exe"
rem v3.6: la edicion queda escrita junto al .exe (ediciones.py la lee de ahi)
if not defined UNICO > "dist\%NOMBRE%\edicion.txt" echo %EDICION%

echo [4/5] Firma digital (opcional)...
set HUELLA=
if exist firma_huella.txt set /p HUELLA=<firma_huella.txt
if "%HUELLA%"=="" echo      Sin firma: no hay firma_huella.txt. Ver "Firma digital" en LEEME_exe.txt.
if not "%HUELLA%"=="" call :firmar

if defined UNICO goto :final_unico
echo [5/5] Empaquetando la carpeta y sacando la huella SHA256...
if exist %NOMBRE%.zip del /q %NOMBRE%.zip
powershell -NoProfile -Command "Compress-Archive -Path 'dist\%NOMBRE%' -DestinationPath '%NOMBRE%.zip'" || ( echo No se pudo crear el .zip. & pause & exit /b 1 )
call :huella "%EXE%" %NOMBRE%.exe > SHA256_%NOMBRE%.txt
call :huella %NOMBRE%.zip %NOMBRE%.zip >> SHA256_%NOMBRE%.txt
echo.
echo Listo (edicion %EDICION%):
echo   %CD%\%NOMBRE%.zip   ^<- esto es lo que llevas a los otros equipos
echo   %CD%\SHA256_%NOMBRE%.txt   ^<- huellas para comprobar que el archivo llego igual
pause
exit /b 0

:final_unico
echo [5/5] Copiando el .exe unico con su edicion.txt y sacando la huella SHA256...
if not exist "salida\%NOMBRE%" mkdir "salida\%NOMBRE%"
copy /y "%EXE%" "salida\%NOMBRE%\%NOMBRE%.exe" >nul || ( echo No se pudo copiar el .exe. Cierralo si esta abierto. & pause & exit /b 1 )
> "salida\%NOMBRE%\edicion.txt" echo %EDICION%
call :huella "salida\%NOMBRE%\%NOMBRE%.exe" %NOMBRE%.exe > SHA256_%NOMBRE%.txt
echo.
echo Listo (edicion %EDICION%):
echo   %CD%\salida\%NOMBRE%\   ^<- el .exe y edicion.txt: llevalos juntos a los otros equipos
echo   %CD%\SHA256_%NOMBRE%.txt   ^<- huella para comprobar que llego igual
echo En el otro equipo: ponlos en una carpeta propia (ej. C:\Herramientas) y abre el .exe. Al lado crea
echo la carpeta de trabajo con los modulos. No necesita la carpeta _internal.
pause
exit /b 0

rem ---------------------------------------------------------------- subrutinas
:bootloader
where cl >nul 2>&1 || ( echo Para /bootloader abre "x64 Native Tools Command Prompt" de Visual Studio Build Tools. & exit /b 1 )
echo      Recompilando el arranque de PyInstaller en este equipo...
set PYINSTALLER_COMPILE_BOOTLOADER=1
%VPY% -m pip install --disable-pip-version-check -q --force-reinstall --no-binary pyinstaller pyinstaller || ( echo No se pudo recompilar el arranque. & exit /b 1 )
exit /b 0

:firmar
set SIGNTOOL=
for /f "delims=" %%S in ('where signtool 2^>nul') do if not defined SIGNTOOL set "SIGNTOOL=%%S"
set "KITS=%ProgramFiles(x86)%\Windows Kits\10\bin"
if not defined SIGNTOOL for /f "delims=" %%S in ('dir /b /s "%KITS%\signtool.exe" 2^>nul ^| findstr /i "\\x64\\"') do if not defined SIGNTOOL set "SIGNTOOL=%%S"
if not defined SIGNTOOL echo      No encuentro signtool.exe (viene con el Windows SDK). Se deja sin firmar.
if not defined SIGNTOOL exit /b 0
"%SIGNTOOL%" sign /sha1 %HUELLA% /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /d "Herramientas SatcomLa" "%EXE%" || ( echo      La firma fallo: se deja sin firmar. & exit /b 0 )
"%SIGNTOOL%" verify /pa "%EXE%" >nul 2>&1 && echo      Firmado y verificado.
"%SIGNTOOL%" verify /pa "%EXE%" >nul 2>&1 || echo      Firmado, pero este equipo aun no confia en ese certificado (ver LEEME_exe.txt).
exit /b 0

:huella
for /f "delims=" %%H in ('certutil -hashfile %1 SHA256 ^| findstr /v ":"') do echo %2  %%H
exit /b 0
