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
rem  Opcional:  Construir exe.bat /bootloader
rem    Recompila el arranque de PyInstaller en tu equipo (lo recomienda PyInstaller cuando un
rem    antivirus marca el .exe). Necesita "Visual Studio Build Tools" (C++) y correr este .bat
rem    desde "x64 Native Tools Command Prompt".
rem ==========================================================================
setlocal EnableExtensions
cd /d "%~dp0"
rem v3.4: opciones en cualquier orden
set UNICO=
set SINPRUEBAS=
set BOOT=
for %%A in (%*) do (
  if /i "%%~A"=="/unico" set UNICO=1
  if /i "%%~A"=="/sin-pruebas" set SINPRUEBAS=1
  if /i "%%~A"=="/bootloader" set BOOT=1
)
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
for %%F in (satcom_app.py satcom_dashboard.py satcom_theme.py reproceso_comprobantes.py flip_rx.py doctor_tramas.py in_a_dto.py reprocesador_tramas.py rescate_ftp.py diagnostico_mysatcom.py satcom_sesion.py mapa_buckets.py diagnostico_sp.py visor_json.py estado_documento.py pulso_centro.py envio_trama.py satcom_core.py conciliador.py cargar_logs_bd.py reproceso_web.py revisor_simphony.py reenvio_simphony.py reprocesador_simphony.py reemision_cr.py micros_carga.py pendientes.py cierre.py informe_dia.py seguimiento.py brujula.py avisos_ui.py desofuscar.py desofuscador.html resumen_hoy.py satcom.ico version_satcom.txt) do (
  if not exist "%%F" ( echo Falta %%F en esta carpeta. & pause & exit /b 1 )
)

echo [1/5] Preparando un entorno aparte (no toca tu Python)...
if not exist ".venv_exe\Scripts\python.exe" %PY% -m venv .venv_exe || ( echo No se pudo crear el entorno. & pause & exit /b 1 )
set VPY=.venv_exe\Scripts\python.exe

echo [2/5] Instalando PyInstaller, PySide6 y pyodbc (solo la primera vez tarda)...
%VPY% -m pip install --disable-pip-version-check -q --upgrade pip pyinstaller PySide6-Essentials==6.6.3.1 pyodbc || ( echo Fallo la instalacion. Revisa internet. & pause & exit /b 1 )
if defined BOOT call :bootloader || ( pause & exit /b 1 )
%VPY% -m pip freeze > versiones_build.txt

set EXTRA=
if exist fuentes set EXTRA=%EXTRA% --add-data "fuentes;app\fuentes"
if exist catalogo_bolivia.json set EXTRA=%EXTRA% --add-data "catalogo_bolivia.json;app"
rem v3.1: reglas por pais del Doctor (editables, se copian solo si no existen)
if exist reglas_pais.json set EXTRA=%EXTRA% --add-data "reglas_pais.json;app"

rem v3.3: pruebas automaticas antes de armar (saltarlas: Construir exe.bat /sin-pruebas)
if not defined SINPRUEBAS if exist pruebas\correr_todas.py (
  echo      Corriendo las pruebas...
  %VPY% pruebas\correr_todas.py || ( echo Fallaron pruebas: no se arma el .exe. Corrige o usa /sin-pruebas. & pause & exit /b 1 )
)
rem v3.3: la version del .exe sale de VERSION de satcom_dashboard.py (antes quedaba fija en 1.1.0.0)
if exist version_exe.py %VPY% version_exe.py || ( echo No se pudo poner la version. & pause & exit /b 1 )
rem v3.3: el .spec lo regenera PyInstaller en cada construccion con estas opciones; no se edita a mano
echo [3/5] Armando la carpeta del programa (2 a 5 minutos)...
%VPY% -m PyInstaller --noconfirm --clean %MODO% --windowed --noupx --name SatcomHerramientas ^
  --icon satcom.ico --version-file version_satcom.txt ^
  --paths . --exclude-module tkinter ^
  --hidden-import satcom_dashboard --hidden-import satcom_theme --hidden-import reproceso_comprobantes ^
  --hidden-import flip_rx --hidden-import doctor_tramas --hidden-import in_a_dto ^
  --hidden-import reprocesador_tramas --hidden-import rescate_ftp --hidden-import diagnostico_mysatcom --hidden-import pyodbc ^
  --hidden-import satcom_sesion --hidden-import mapa_buckets --hidden-import diagnostico_sp --hidden-import visor_json --hidden-import estado_documento --hidden-import pulso_centro --hidden-import envio_trama --hidden-import satcom_core --hidden-import conciliador --hidden-import cargar_logs_bd --hidden-import reproceso_web --hidden-import revisor_simphony --hidden-import reenvio_simphony --hidden-import reprocesador_simphony --hidden-import reemision_cr --hidden-import micros_carga --hidden-import pendientes --hidden-import cierre --hidden-import informe_dia --hidden-import seguimiento --hidden-import brujula --hidden-import avisos_ui --hidden-import desofuscar --hidden-import resumen_hoy --hidden-import winreg ^
  --add-data "satcom_dashboard.py;app" --add-data "satcom_theme.py;app" --add-data "reproceso_comprobantes.py;app" ^
  --add-data "flip_rx.py;app" --add-data "doctor_tramas.py;app" --add-data "in_a_dto.py;app" ^
  --add-data "reprocesador_tramas.py;app" --add-data "rescate_ftp.py;app" --add-data "diagnostico_mysatcom.py;app" ^
  --add-data "satcom_sesion.py;app" --add-data "mapa_buckets.py;app" --add-data "diagnostico_sp.py;app" --add-data "visor_json.py;app" --add-data "estado_documento.py;app" --add-data "pulso_centro.py;app" --add-data "envio_trama.py;app" --add-data "satcom_core.py;app" --add-data "conciliador.py;app" --add-data "cargar_logs_bd.py;app" --add-data "reproceso_web.py;app" --add-data "revisor_simphony.py;app" --add-data "reenvio_simphony.py;app" --add-data "reprocesador_simphony.py;app" --add-data "reemision_cr.py;app" --add-data "micros_carga.py;app" --add-data "pendientes.py;app" --add-data "cierre.py;app" --add-data "informe_dia.py;app" --add-data "seguimiento.py;app" --add-data "brujula.py;app" --add-data "avisos_ui.py;app" --add-data "desofuscar.py;app" --add-data "desofuscador.html;app" --add-data "resumen_hoy.py;app" ^
  --add-data "satcom.ico;app" %EXTRA% ^
  satcom_app.py || ( echo No se pudo armar el programa. Mira los mensajes de arriba. & pause & exit /b 1 )
set "EXE=dist\SatcomHerramientas\SatcomHerramientas.exe"
if defined UNICO set "EXE=dist\SatcomHerramientas.exe"

echo [4/5] Firma digital (opcional)...
set HUELLA=
if exist firma_huella.txt set /p HUELLA=<firma_huella.txt
if "%HUELLA%"=="" echo      Sin firma: no hay firma_huella.txt. Ver "Firma digital" en LEEME_exe.txt.
if not "%HUELLA%"=="" call :firmar

if defined UNICO goto :final_unico
echo [5/5] Empaquetando y sacando la huella SHA256...
if exist SatcomHerramientas.zip del /q SatcomHerramientas.zip
powershell -NoProfile -Command "Compress-Archive -Path 'dist\SatcomHerramientas' -DestinationPath 'SatcomHerramientas.zip'" || ( echo No se pudo crear el .zip. & pause & exit /b 1 )
call :huella "%EXE%" SatcomHerramientas.exe > SHA256.txt
call :huella SatcomHerramientas.zip SatcomHerramientas.zip >> SHA256.txt
echo.
echo Listo:
echo   %CD%\SatcomHerramientas.zip   ^<- esto es lo que llevas a los otros equipos
echo   %CD%\SHA256.txt               ^<- huellas para comprobar que el archivo llego igual
echo En el otro equipo: descomprime el .zip en una carpeta propia (ej. C:\Herramientas) y abre
echo SatcomHerramientas.exe. No trabajes dentro de "dist": se borra en cada construccion.
if exist SatcomHerramientas.exe echo Nota: el SatcomHerramientas.exe suelto en esta carpeta es la version anterior; ya no se usa.
pause
exit /b 0

:final_unico
echo [5/5] Copiando el .exe unico y sacando la huella SHA256...
copy /y "%EXE%" SatcomHerramientas.exe >nul || ( echo No se pudo copiar el .exe. Cierralo si esta abierto. & pause & exit /b 1 )
if exist SatcomHerramientas.zip del /q SatcomHerramientas.zip
call :huella SatcomHerramientas.exe SatcomHerramientas.exe > SHA256.txt
echo.
echo Listo:
echo   %CD%\SatcomHerramientas.exe   ^<- este solo archivo es lo que llevas a los otros equipos
echo   %CD%\SHA256.txt               ^<- huella para comprobar que llego igual
echo En el otro equipo: ponlo en una carpeta propia (ej. C:\Herramientas) y abrelo. Al lado crea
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
