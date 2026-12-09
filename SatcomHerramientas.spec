# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['satcom_app.py'],
    pathex=['.'],
    binaries=[],
    datas=[('satcom_dashboard.py', 'app'), ('satcom_theme.py', 'app'), ('reproceso_comprobantes.py', 'app'), ('flip_rx.py', 'app'), ('doctor_tramas.py', 'app'), ('in_a_dto.py', 'app'), ('reprocesador_tramas.py', 'app'), ('rescate_ftp.py', 'app'), ('diagnostico_mysatcom.py', 'app'), ('satcom_sesion.py', 'app'), ('mapa_buckets.py', 'app'), ('diagnostico_sp.py', 'app'), ('visor_json.py', 'app'), ('estado_documento.py', 'app'), ('pulso_centro.py', 'app'), ('envio_trama.py', 'app'), ('satcom_core.py', 'app'), ('conciliador.py', 'app'), ('cargar_logs_bd.py', 'app'), ('reproceso_web.py', 'app'), ('revisor_simphony.py', 'app'), ('reenvio_simphony.py', 'app'), ('reprocesador_simphony.py', 'app'), ('reemision_cr.py', 'app'), ('micros_carga.py', 'app'), ('pendientes.py', 'app'), ('cierre.py', 'app'), ('informe_dia.py', 'app'), ('seguimiento.py', 'app'), ('brujula.py', 'app'), ('avisos_ui.py', 'app'), ('desofuscar.py', 'app'), ('desofuscador.html', 'app'), ('resumen_hoy.py', 'app'), ('satcom.ico', 'app'), ('fuentes', 'app/fuentes'), ('catalogo_bolivia.json', 'app'), ('reglas_pais.json', 'app')],
    hiddenimports=['satcom_dashboard', 'satcom_theme', 'reproceso_comprobantes', 'flip_rx', 'doctor_tramas', 'in_a_dto', 'reprocesador_tramas', 'rescate_ftp', 'diagnostico_mysatcom', 'pyodbc', 'satcom_sesion', 'mapa_buckets', 'diagnostico_sp', 'visor_json', 'estado_documento', 'pulso_centro', 'envio_trama', 'satcom_core', 'conciliador', 'cargar_logs_bd', 'reproceso_web', 'revisor_simphony', 'reenvio_simphony', 'reprocesador_simphony', 'reemision_cr', 'micros_carga', 'pendientes', 'cierre', 'informe_dia', 'seguimiento', 'brujula', 'avisos_ui', 'desofuscar', 'resumen_hoy', 'winreg'],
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
    name='SatcomHerramientas',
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
