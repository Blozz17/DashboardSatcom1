# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['satcom_app.py'],
    pathex=['.'],
    binaries=[],
    datas=[('satcom_dashboard.py', 'app'), ('satcom_theme.py', 'app'), ('satcom_sesion.py', 'app'), ('satcom_core.py', 'app'), ('avisos_ui.py', 'app'), ('visor_json.py', 'app'), ('ediciones.py', 'app'), ('ediciones.json', 'app'), ('estado_documento.py', 'app'), ('informe_dia.py', 'app'), ('seguimiento.py', 'app'), ('resumen_hoy.py', 'app'), ('cierre.py', 'app'), ('desofuscar.py', 'app'), ('consulta_tramas.py', 'app'), ('reprocesar_opciones.py', 'app'), ('cr_reemision_nucleo.py', 'app'), ('reglas_pais.json', 'app'), ('catalogo_bolivia.json', 'app'), ('fuentes', 'app/fuentes'), ('satcom.ico', 'app'), ('flip_rx.py', 'app'), ('mapa_buckets.py', 'app'), ('reproceso_comprobantes.py', 'app'), ('doctor_tramas.py', 'app'), ('in_a_dto.py', 'app'), ('brujula.py', 'app'), ('desofuscador.html', 'app'), ('envio_trama.py', 'app'), ('pendientes.py', 'app'), ('reprocesador_tramas.py', 'app'), ('reemision_cr.py', 'app'), ('revisor_simphony.py', 'app'), ('reenvio_simphony.py', 'app'), ('reprocesador_simphony.py', 'app'), ('diagnostico_mysatcom.py', 'app'), ('cargar_logs_bd.py', 'app'), ('pulso_centro.py', 'app'), ('conciliador.py', 'app'), ('rescate_ftp.py', 'app'), ('diagnostico_sp.py', 'app'), ('micros_carga.py', 'app'), ('build_ediciones/servidor/edicion.txt', 'app')],
    hiddenimports=['satcom_dashboard', 'satcom_theme', 'satcom_sesion', 'satcom_core', 'avisos_ui', 'visor_json', 'ediciones', 'estado_documento', 'informe_dia', 'seguimiento', 'resumen_hoy', 'cierre', 'desofuscar', 'consulta_tramas', 'reprocesar_opciones', 'cr_reemision_nucleo', 'flip_rx', 'mapa_buckets', 'reproceso_comprobantes', 'doctor_tramas', 'in_a_dto', 'brujula', 'envio_trama', 'pendientes', 'reprocesador_tramas', 'reemision_cr', 'revisor_simphony', 'reenvio_simphony', 'reprocesador_simphony', 'diagnostico_mysatcom', 'cargar_logs_bd', 'pulso_centro', 'conciliador', 'rescate_ftp', 'diagnostico_sp', 'micros_carga', 'pyodbc', 'winreg'],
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
    name='SatcomHerramientas_Servidor',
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
