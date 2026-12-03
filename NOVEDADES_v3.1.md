# Centro de herramientas v3.1: qué cambia frente a `try`

Esta carpeta es una copia completa de `C:\Users\jaao-\Music\try` (sin `bitacora.jsonl`, sin `reprocesador_settings.json`, sin `.exe` ni `build`/`dist`), con los cambios de abajo. Se puede abrir en paralelo: `python satcom_dashboard.py`.

Cada cambio en el código va marcado con `# nuevo:` o `# cambio:`. Ninguna clave quedó en archivos.

## Archivos nuevos

| Archivo | Qué es |
|---|---|
| `satcom_sesion.py` | Sesión compartida: modo portable, Sanitizar y salir, candado de solo lectura, perfil del servidor, incidente y texto para captura. Sin PySide al cargarse |
| `mapa_buckets.py` | Módulo nuevo: TrxCode sin grupo FLIP_TRX_BY_GRP, códigos en varios grupos y buckets de impuestos mezclados, por hotel. Entrega GruposExtra, el mensaje al hotel, el T-SQL y un CSV |
| `cargar_logs_bd.py` | Carga los folios de logs reales del OFIS en `sat_logging.dbo.log_tramas_flip` del lab (solo instancia local, respeta el candado, no repite, marca `[carga_log <archivo>]` para borrar). También desde Diagnóstico > Consecutivos y rechazos: «Cargar logs del OFIS (lab)…» / «Quitar la carga» |
| `conciliador.py` | Módulo nuevo: consecutivos (log_tramas_flip contra sc_emision_documento) y rechazos desde la BD (co_comprobante_rechazado). Solo lectura |
| `reglas_pais.json` | Reglas por país del Doctor, editables sin tocar código |

## Módulos que cambiaron

| Archivo | Versión | Cambio |
|---|---|---|
| `satcom_dashboard.py` | 3.0 → 3.1 | Una sola tarjeta **Diagnóstico y chequeo** (tecla 8) con el chequeo integral y el Conciliador adentro, y **Mapa de buckets** (tecla 9). Auditoría de logs (ahora dentro del Extractor RX), Chequeo y Conciliador (dentro de Diagnóstico) quedan ocultas (en la bandeja, «Auditar» pasa a «Mapa de buckets»). Bandeja: los botones, los recientes y los datos bajan de línea, y el detalle tiene su propio scroll con alto máximo (ya no corta las tarjetas). La rejilla reserva la barra de scroll (la última columna ya no sale cortada). En el pie: Incidente, Candado, Perfil y, en portable, Sanitizar y salir (también en Ctrl+K). `--portable`. El radar suma los rechazos de la BD (`radar_bd.json`, de menos de 24 h) |
| `diagnostico_mysatcom.py` | 1.0 → 1.4 | Paso **APIs (Swagger)**: prueba los puertos del config, los bindings de IIS y 9010/9011/9020/9040/9041; dice en cuál está cada Swagger (título y versión) y cuál es el de FLIP (procesar / reprocesar / actualizar, o 405 en la ruta si el Swagger está apagado), y avisa si ApiClientUrl apunta a otro puerto. El PowerShell del pulso también lista los Swagger.  Pestaña **Consecutivos y rechazos** (el Conciliador, con la misma conexión).  Pestaña **0 · Servidor (todo)**: elige el mySatcom.config, «Conectar y revisar todo» toma de ahí la cadena de la BD y corre config, puertos, servicios / IIS / eventos / LogError_ / disco, bases y compatibilidad, consecutivos, rechazos y buckets desde log_tramas_flip. Cada paso se puede apagar y si uno falla los demás siguen. «Scripts para el servidor» junta el PowerShell y el T-SQL. `--pulso` abre esa pestaña |
| `doctor_tramas.py` | 1.9 → 1.10 | En Colombia, un total descuadrado por menos de 1 peso es AVISO (redondeo), no ERROR. Aplica `reglas_pais.json` (la aduana de Reprocesos las hereda). Prellena cliente y ticket con el incidente. El informe Word queda como evidencia |
| `reprocesador_tramas.py` | 2.4 → 2.5 | Estado FAILURE del OFIS se clasifica como error (antes «ok»). Candado: bloquea el envío, la copia y la asignación de secuenciales (restaurar sí se permite). Settings, errores y `logs_envio` van a la sesión si es portable. Toma el config del perfil si no hay uno guardado |
| `satcom_theme.py` | 2.2 → 2.3 | `ajustes()`: QSettings en un .ini de la sesión cuando es portable |
| `flip_rx.py` | 1.15 → 1.16 | Con dos partners (GENERIC1 Satcom + GENERIC2 otro proveedor) se quedaba con la respuesta del segundo y perdía el IdExterno: ahora guarda la del primero y aparte las otras. Los pagos negativos (ajustes de -11) ya no se suman como positivos en la trama CO. Z_REPORT / CHECKOUT ya no avisan «sin buckets de impuestos». La Auditoría de logs vive dentro del Extractor RX: al abrir un log (hasta 400 folios) se audita sola, el resumen sale abajo y el detalle queda en la pestaña Auditoría; logs más grandes, con el botón «Auditar todo el log». QSettings por la sesión |
| `rescate_ftp.py` | 1.4 → 1.5 | «Desde Excel…»: toma la columna de números / IdRequerimiento / IdExterno de un .xlsx, .csv o .txt (sin librerías extra), elige sola el campo de búsqueda y avisa si Excel ya cortó IdRequerimiento largos. QSettings y bitácora por la sesión |
| `reproceso_comprobantes.py` | igual | Una línea: QSettings y bitácora pasan por la sesión |
| `satcom_app.py` | 1.1 → 1.2 | Lista blanca con los módulos nuevos; `reglas_pais.json` se copia solo si no existe |
| `Construir exe.bat`, `.spec` | — | Incluyen los archivos nuevos |

## Modo portable (para el servidor del cliente)

- Se activa con `--portable` o con un `PORTABLE.txt` junto al .exe o al dashboard.
- Todo lo que escriben las herramientas va a `_sesion_<fecha>\` junto al programa: ajustes .ini, bitácora, settings del reprocesador con la clave DPAPI, `logs_envio`, salida de los módulos, perfil e incidentes. Nada va al registro ni a `%TEMP%`.
- **Sanitizar y salir** lista los rastros con casillas, permite guardar las evidencias en un ZIP (sin `.config` ni settings con claves) y borra todo. Cierra antes los módulos abiertos.
- Las tablas `*_BK_*` de secuenciales en la BD del cliente **no se tocan**.
- Las llaves `HKCU\Software\SatcomLa` que ya existían antes de la sesión (tus preferencias de siempre) salen **desmarcadas**: en tu PC no se borran salvo que las marques.

## Probar primero en tu PC

1. `python satcom_dashboard.py --portable` y abre cada tarjeta nueva.
2. Diagnóstico y chequeo (tecla 8) → «Conectar y revisar todo» con `C:\MySatcom\mySatcom.config` (en tu PC ve IIS, el 9010 de G HUB, LogError_, la BD del lab, etc.).
3. Diagnóstico > Consecutivos y rechazos → «Conciliar» contra `JAM\MSSQLSATCOM` (SCOL 8585).
4. Misma pestaña → «Leer columnas» y confirma qué columna es cuál (no tengo el DDL real).
5. Candado puesto → el Reprocesador no debe dejar enviar.
6. Incidente → nuevo, abrir el Doctor (cliente y ticket prellenados), generar el informe, copiar la nota de cierre.
7. Sanitizar y salir → revisa que no quede `_sesion_*` ni `HKCU\Software\SatcomLa`.
