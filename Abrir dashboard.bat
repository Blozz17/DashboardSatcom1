@echo off
rem Abre el Centro de herramientas de SatcomLa sin dejar una consola abierta.
rem Si falta la libreria de la interfaz (PySide6), la instala una sola vez.
rem 15/12/2026: Abrir dashboard.bat /edicion escritorio|servidor  abre solo las herramientas de esa edicion
rem   (pone SATCOM_EDICION solo para ese proceso). Sin opcion abre como siempre, con todas las herramientas.
rem   Atajos: "Abrir dashboard Escritorio.bat" y "Abrir dashboard Servidor.bat".
setlocal
if /i "%~1"=="/edicion" (
  if /i "%~2"=="escritorio" (set "SATCOM_EDICION=escritorio") else if /i "%~2"=="servidor" (set "SATCOM_EDICION=servidor") else (
    echo Edicion no valida: "%~2". Usa /edicion escritorio o /edicion servidor.
    pause
    exit /b 1
  )
)
cd /d "%~dp0"
set PY=
where py >nul 2>&1 && set PY=py
if "%PY%"=="" where python >nul 2>&1 && set PY=python
if "%PY%"=="" (
  echo No encuentro Python. Instalalo desde python.org marcando "Add python.exe to PATH".
  pause
  exit /b 1
)
%PY% -c "import PySide6" >nul 2>&1 || (
  echo Instalando la libreria de la interfaz ^(solo la primera vez^)...
  %PY% -m pip install --user PySide6-Essentials
)
if "%PY%"=="py" (start "" /belownormal pyw "%~dp0satcom_dashboard.py") else (start "" /belownormal pythonw "%~dp0satcom_dashboard.py")
