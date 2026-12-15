# -*- mode: python ; coding: utf-8 -*-


# 15/12/2026: lo que lleva el programa sale de ediciones.json segun la edicion (SATCOM_EDICION; por defecto escritorio).
# Archivos de todas las ediciones (referencia; lo que lleva cada una sale de ediciones.json): satcom_app.py satcom_dashboard.py satcom_theme.py satcom_sesion.py satcom_core.py avisos_ui.py visor_json.py ediciones.py ediciones.json estado_documento.py informe_dia.py seguimiento.py resumen_hoy.py cierre.py desofuscar.py consulta_tramas.py reprocesar_opciones.py recomendador.py recomendador_reglas.json zoho_desk.py cr_reemision_nucleo.py reglas_pais.json catalogo_bolivia.json fuentes satcom.ico flip_rx.py mapa_buckets.py reproceso_comprobantes.py doctor_tramas.py in_a_dto.py brujula.py desofuscador.html envio_trama.py reproceso_web.py conciliador.py pendientes.py reprocesador_simphony.py reprocesador_tramas.py rescate_ftp.py reemision_cr.py revisor_simphony.py reenvio_simphony.py diagnostico_mysatcom.py cargar_logs_bd.py pulso_centro.py diagnostico_sp.py micros_carga.py
import os
import sys
sys.path.insert(0, os.path.abspath('.'))
import armar_edicion
_EDICION = os.environ.get('SATCOM_EDICION', 'escritorio')
_datas, _ocultos = armar_edicion.para_spec(_EDICION)

a = Analysis(
    ['satcom_app.py'],
    pathex=['.'],
    binaries=[],
    datas=_datas,
    hiddenimports=_ocultos,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=armar_edicion.nombre_exe(_EDICION),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='version_satcom.txt',
    icon=['satcom.ico'],
)
