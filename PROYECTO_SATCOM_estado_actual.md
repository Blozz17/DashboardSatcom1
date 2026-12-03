# Centro de herramientas SatcomLa: estado actual del proyecto

Corte: 27/11/2026, noche (hora de Bogotá). Armado leyendo el código y los archivos de tu PC (`C:\Users\jaao-\Music\DashboardSatcom`), que es la fuente de verdad, y cruzado con la copia del proyecto (`DashboardSatcom\`), `REVISION_20261127.md`, `NOVEDADES_v3.1.md`, `LEEME.txt`, `LEEME_exe.txt` y `RESUMEN_DETALLADO.md`. Las versiones salen de la línea `VERSION = ...` de cada script, no de los LEEME.

## 1. En una línea

**Centro 3.6.1**: inicio rediseñado y tarjeta nueva **Reenvío Simphony**. Hay **90 pruebas automáticas** en `pruebas\` y un **.exe único `SatcomHerramientas.exe` 3.6.1.0** (41,3 MB) armado el 27/11, con SHA256 `83c70f3590f9024e379ed2fe3531ecbbf7f6231010f26ef2a9f6b62ad632f75b`.

## 2. Para qué existe

- **Quién lo usa:** soporte N1 de facturación electrónica para hoteles, restaurantes y casinos en Colombia (DIAN), Ecuador (SRI), Costa Rica (Hacienda), Panamá (DGI) y Bolivia (SIN).
- **Qué integra:** Opera (OFIS/FLIP), Simphony/Micros (Harmony, Satcom.POS.API o Api Integraciones) y el middleware mySatcom.
- **Restricciones que deciden el diseño:**
  - En los servidores de los clientes no hay Python. Por eso varias herramientas **generan scripts** de PowerShell 5.1 o T-SQL, en ASCII, para pegarlos por la herramienta remota.
  - No hay transferencia de archivos y lo que vuelve llega por captura de pantalla. Por eso las salidas son cortas y caben en una captura.
  - Los usuarios finales tampoco tienen Python. Por eso todo se reparte como .exe.
  - Satcom deja subir como máximo 10 archivos a la vez. Por eso Reprocesos arma lotes de 10.
- **Principios del código:**
  - La lógica está separada de la interfaz: hay funciones puras que se pueden probar, una ventana PySide6 encima y casi siempre un modo consola.
  - Cada módulo corre en un proceso aparte lanzado por el Centro.
  - Las claves solo viven en memoria. Si alguna se guarda, va cifrada con DPAPI.
  - Los cambios se marcan con `# cambio:` / `# nuevo:` y se sube `VERSION`.
  - Nada va quemado: ni país, ni cliente, ni establecimiento, ni nombres de columnas.
  - Interfaz en español con la firma "Powered by: Julian Arroyave".

## 3. Módulos y versiones actuales

### 3.1 Tarjetas del Centro (inicio 3.6, agrupadas)

El inicio agrupa las tarjetas en cuatro grupos (`GRUPOS` en `satcom_dashboard.py`): **Diagnosticar** («¿Por qué falló?»), **Reprocesar** («Dejarlo autorizado»), **Servidor** («En casa del cliente») y **Otros** (lo que se agrega con `modulos.json`).

| Tarjeta | Tecla | Script | Versión | Grupo | Qué hace |
|---|---|---|---|---|---|
| Reprocesos | 1 | `reproceso_comprobantes.py` | 3.2 | Reprocesar | Prepara lotes de XML para reenviar: cambia la fecha de emisión y el Timestamp, borra los campos de reproceso, respalda, verifica y arma lotes de 10. Usa el Doctor como "aduana" antes de reenviar |
| Extractor RX | 2 | `flip_rx.py` | 1.18 | Diagnosticar | Saca el RX (JSON) y el TX (XML) de los logs del OFIS Adapter por BillNo, FolioNo o FiscalFolioId. Valida buckets y totales y audita el log entero al abrirlo (pestaña Auditoría). Desde la 1.18, un RX raro queda como "RX inválido" y no tumba la lectura |
| Tramas | 3 | `flip_rx.py --modo tramas` | 1.18 | Reprocesar | Arma la trama Satcom (Requerimiento) desde el RX. Crea la config del hotel desde tramas autorizadas y valida en lote. Tiene "Reproceso en lote" con bill, número e IdRequerimiento. El generador completo es el de Colombia |
| Doctor de tramas | 5 | `doctor_tramas.py` | 1.14 | Diagnosticar | Dice por qué rechazan una trama (SRI, DIAN, Hacienda, DGI, SIN) y revisa la aritmética de líneas, impuestos, total y pagos. Corrige los casos conocidos (`*_corregido.xml`) y arma el informe del ticket en Word y HTML. Desde la 1.14 tiene causas de configuración (secuencial, SP faltante, firma .p12, licencia, XSLT, Cliente), lee DetallesProceso y tiene `--in-a-dto` en lote |
| Reprocesador de tramas | 6 | `reprocesador_tramas.py` | 2.9 | Reprocesar | Reenvía tramas FLIP / Opera Cloud al API de mySatcom desde la BD, el log de Opera o JSON pegado, y protege los secuenciales (copia `_BK_` y restauración). Desde la 2.9 usa Basic con credenciales ofuscadas (en claro da 401) y cuenta como error un HTTP 200 sin número fiscal |
| Rescate FTP | 7 | `rescate_ftp.py` | 1.5 | Servidor | Arma el PowerShell que ubica archivos en el FTP de mySatcom por fechas o documentos (también desde un Excel o CSV) y los junta en Descargas |
| Diagnóstico y chequeo | 8 | `diagnostico_mysatcom.py` | 1.8.2 | Servidor | Con una conexión (mySatcom.config + BD) revisa config, puertos, APIs/Swagger (dónde responde FLIP y si acepta el login), colas `Prod_*` de RabbitMQ, Seq, servicios / IIS / eventos / LogError_, bases, usuario del API, consecutivos, rechazos y buckets. Consulta el API Satcom.Client, baja XML/PDF y arma el T-SQL de reproceso en fiscalDB. Sin Python en el servidor, arma el PowerShell y el T-SQL equivalentes |
| Mapa de buckets | 9 | `mapa_buckets.py` | 1.0.1 | Diagnosticar | Por hotel: TrxCode sin grupo `FLIP_TRX_BY_GRP`, códigos que cambian de grupo y buckets de impuestos mezclados. Entrega GruposExtra, el mensaje al hotel, el T-SQL y un CSV |
| Reproceso web mySatcom | 0 | `reproceso_web.py` | 2.3 | Reprocesar | Entra a la web de mySatcom, busca las facturas del ticket (Excel con NUMERO_FACTURA y el número completo, paginando), lee el error real del Detalle Reporte, baja el DTO, lo corrige con el Doctor y lo carga y reprocesa. Por defecto es ensayo. Las direcciones salen de una "receta" aprendida de un HAR. Desde la 2.3 deja en manual las fallas de configuración (firma, licencia, XSLT, secuencial) |
| Revisor de Simphony | — | `revisor_simphony.py` | 1.0.1 | Diagnosticar | Por qué un cheque de Simphony no facturó: payloads de Harmony (Requests/Responses), mapeos de formas de pago, impuestos y cargos y el T-SQL de fiscalDB |
| **Reenvío Simphony** (nuevo) | — | `reenvio_simphony.py` | 1.1 | Reprocesar | Arma el T-SQL (antes y después) y el PowerShell 5.1 para reenviar desde el CAPS los comprobantes de `fiscalDB.dbo.TRANSACCION_FE` en error (1) o pendientes (-1), **sin gastar secuencial**. Tiene dos destinos: **Api Integraciones :8098** `POST /api/Harmony/ProcesarComprobantesPendientes {"ids":[TF_NUM]}` o **ApiClientV5 :9040** `POST /api/integraciones/Comprobante/ProcesarArchivoSender` con `TF_TRAMA_SAT`. Las credenciales se piden con `Get-Credential`. Nunca reenvía el payload, porque eso numera de nuevo |

**Ocultas** (`oculto=True`, porque ya viven dentro de otra tarjeta): Auditoría de logs (dentro del Extractor RX), Chequeo del servidor (`--pulso`, dentro de Diagnóstico) y Conciliador de consecutivos (`conciliador.py` 1.1.1, dentro de Diagnóstico > Consecutivos y rechazos).

### 3.2 Piezas de soporte

| Archivo | Versión | Qué hace |
|---|---|---|
| `satcom_dashboard.py` | **3.6.1** | El Centro: tarjetas, bandeja inteligente, buscador global, paleta Ctrl+K, vistas (Inicio, Centro de control, Hoteles, Checklist, Bitácora) y bandeja del sistema |
| `satcom_app.py` | 1.4 | Arranque del .exe. Deja los scripts en `Herramientas SatcomLa\` junto al .exe y abre el Centro. `--ejecutar` solo corre la lista blanca de módulos propios (ahora incluye `reenvio_simphony.py`), o los extras si el Centro ya se abrió con la clave. Copia `reglas_pais.json` y `catalogo_bolivia.json` solo si no existen o si traen una versión mayor (guarda `.anterior`) |
| `in_a_dto.py` | 1.1.1 | Convierte la trama In del POS (`InComprobante_*.txt`, Simphony) en el DTO de mySatcom (`Comprobante_<Id>_desdeIn.xml`). Nació del caso BK Sucre (combo en InformacionAdicional, DTO "Sin detalles"). Se usa desde el Doctor |
| `conciliador.py` | 1.1.1 | Consecutivos (log_tramas_flip contra sc_emision_documento) y rechazos (co_comprobante_rechazado). Solo lectura |
| `cargar_logs_bd.py` | 1.0 | Carga folios de logs del OFIS en `sat_logging.dbo.log_tramas_flip` **solo del laboratorio**. Respeta el candado, no repite y marca la carga para poder borrarla |
| `satcom_sesion.py` | 1.1 | Modo portable (todo en una carpeta de sesión), candado de solo lectura (`SOLO_LECTURA`), perfil del servidor (`perfil_sesion.json`), incidente del ticket, texto para captura y "Sanitizar y salir". Desde la 1.1, `claves_web.json` no viaja y se borra |
| `satcom_theme.py` | 2.3.1 | Tema compartido "El Diablo": negro carbono, azul para lo técnico, rojo solo en el botón principal y verde volt para lo listo. Fuentes Inter, Space Grotesk y JetBrains Mono (`fuentes\`, licencia OFL) y animaciones. El Centro además ofrece Negro y dorado, Negro y plata y Crema y dorado |
| `reglas_pais.json` | v2 | Reglas por país del Doctor (y de la aduana de Reprocesos) y catálogo de mensajes de rechazo (`mensajes`: patrón, causa, acción, fix, `no_reenviar`). Se edita sin tocar código |
| `catalogo_bolivia.json` | — | Catálogo de Bolivia (2,8 KB en el PC) |
| `trama_config.json` | — | Config por hotel para Tramas: emisor, resoluciones, FormasPago, GruposExtra |
| `aplicar_tema.py`, `agregar_rescate.py` | — | Utilidades viejas: conectan un script al tema y agregan Rescate como módulo de fábrica |
| `version_exe.py` | — | Copia la VERSION del dashboard a `version_satcom.txt`, que es lo que muestra Propiedades > Detalles del .exe (hoy 3.6.1.0) |

## 4. Qué trae el Centro 3.6 / 3.6.1

**3.6, inicio nuevo** (era `propuesta_3.6\parche36.py`; ya está aplicado):
- La bandeja va arriba («¿Qué te llegó?»), junto al buscador.
- Las tarjetas van por grupo, en 1, 2 o 3 columnas según el ancho. Son compactas y la descripción larga queda en el tooltip.
- Chips del caso abierto (incidente, con acciones) y del candado.
- Menú **Ajustes**: ruta, tema, perfil y lo que antes estaba en el pie.
- «Seguir donde quedaste» y las últimas acciones de la bitácora.
- En pantallas angostas se esconde el reloj.
- La primera vista se llama **Inicio**.
- El buscador ya no devuelve cientos de coincidencias con «0».
- Las capturas de la propuesta están en `propuesta_3.6\` del proyecto: 1600 px, 820 px, con caso, con reenvío, estados, tema claro y la pantalla de Reenvío Simphony.

**3.6.1:** tarjeta Reenvío Simphony, `satcom_app` 1.4 y `Construir exe.bat` con el módulo nuevo.

**Lo que sigue igual desde 3.4 y 3.5:**
- La bandeja reconoce log, trama, RX, DTO o carpeta y abre el archivo en el módulo que corresponde.
- Lote con "Copiar tabla" y CSV.
- Buscador global (`--buscar` por consola).
- Lee tramas en cp1252 y UTF-16.
- Un RX inválido sale en rojo.
- Cerrar con la X termina el programa.
- Los JSON dañados no tumban las vistas.

## 5. Cómo se arma y se reparte el .exe

**Requisito para correr los .py:** `py -m pip install PySide6-Essentials` (más `pyodbc` para lo que va a la BD). Se abre con `Abrir dashboard.bat` o `python satcom_dashboard.py` (`--sin-animacion` para escritorio remoto).

**`Construir exe.bat` v3.4** (en el PC con Python, dentro de la carpeta):
1. Crea `.venv_exe` aparte e instala PyInstaller, PySide6-Essentials y pyodbc. Deja `versiones_build.txt`; hoy dice pyinstaller 6.22.3, PySide6_Essentials 6.12.0 y pyodbc 5.5.0.
2. Corre `pruebas\correr_todas.py`. **Si alguna falla, no arma.** Se puede saltar con `/sin-pruebas`.
3. `version_exe.py` pone la versión del dashboard en `version_satcom.txt`.
4. PyInstaller arma la salida: `--windowed --noupx`, ícono, datos de versión, sin pedir administrador y todos los módulos como `--add-data ...;app`. El `.spec` se regenera en cada construcción y no se edita a mano.
5. Firma opcional con signtool si existe `firma_huella.txt` (thumbprint; ninguna clave en archivos).
6. Huella SHA256 en `SHA256.txt`.

**Dos salidas:**

| Modo | Cómo | Qué sale | Nota |
|---|---|---|---|
| Carpeta (`--onedir`) | `Construir exe.bat` | `SatcomHerramientas.zip` + `SHA256.txt` | Da menos falsos positivos en antivirus |
| **Único (`--onefile`)** | `Construir exe unico.bat` (= `/unico`) | `SatcomHerramientas.exe` suelto + `SHA256.txt` | Es el que se usa hoy. Tarda unos segundos más en abrir, porque se descomprime en TEMP, y algunos antivirus lo marcan más |

- **En el otro equipo:** se pone el .exe en una carpeta propia (p. ej. `C:\Herramientas`). Al abrirlo crea `Herramientas SatcomLa\` con los módulos, ajustes y logs, y pide la clave.
- **Otras opciones:** `/bootloader` recompila el arranque de PyInstaller (necesita VS Build Tools).
- **SmartScreen:** solo se quita firmando con un certificado reconocido y ganando reputación, o repartiendo por canales internos (`LEEME_exe.txt`).

**Estado del PC al 27/11:**
- `SatcomHerramientas.exe` (raíz): **3.6.1.0**, único, 41.283.723 bytes. Su SHA256 está en `SHA256.txt` y arriba.
- `dist\SatcomHerramientas.exe`: el mismo .exe único.
- `dist\SatcomHerramientas\` (carpeta onedir): **es de una construcción anterior (3.6)**. Su `satcom_dashboard.py` es la versión de antes del Reenvío Simphony y no trae `reenvio_simphony.py`. No repartirla.
- `respaldo_rediseno_20261127\`: guarda `SatcomHerramientas_3.5.1.exe` y `SatcomHerramientas_3.6.exe` con sus SHA256.

## 6. Pruebas automáticas

`Correr pruebas.bat` o `python pruebas\correr_todas.py`. Usan unittest y solo Python, y `Construir exe.bat` las corre antes de armar.

| Archivo | Pruebas | Qué cubre |
|---|---|---|
| `test_bugfix_20261127.py` | 21 | Arreglos de la revisión del 27/11: Reproceso web, In a DTO, dashboard, Diagnóstico, Doctor |
| `test_reproceso_web.py` | 21 | Receta HAR, búsqueda, decisión de reproceso, fallas de configuración en manual |
| `test_reprocesador_bloqueo.py` | 11 | Candado y protección de secuenciales del Reprocesador |
| `test_diagnostico_api.py` | 10 | Paso APIs/Swagger y usuario del API |
| `test_doctor_catalogo.py` | 8 | Catálogo de mensajes de `reglas_pais.json` |
| `test_diagnostico.py` | 6 | Chequeo del config |
| `test_reenvio_simphony.py` | 6 | Los dos destinos (por TF_NUM solo 1 y -1; ApiClient con TF_TRAMA_SAT que salta los 0), todo ASCII y sin inyección, aviso de URL cruzada, errores, y que el módulo esté en el Centro y en el .exe |
| `test_revisor_simphony.py` | 5 | Revisor de Simphony |
| `test_reprocesador_puerto.py` | 2 | Puerto del API del Reprocesador |
| **Total** | **90** | |

- **Resultado:** pasan las 90. El .exe 3.6.1.0 se armó con la puerta de pruebas, así que pasaron en esa construcción. No las volví a correr para este resumen.
- **Aparte:** `test_flip_rx.py` (raíz) necesita `datos\logs` con logs de prueba y `satcom_theme.py` al lado. Con un log armado a mano, el RX pasa 46 de 46.
- **Sobra:** en `pruebas\` quedó `test_reproceso_web_v21.py.bak`, que no corre.

## 7. Archivos de datos (no se reparten)

| Archivo | Quién | Para qué |
|---|---|---|
| `bitacora.jsonl` | todos | Historial de acciones y notas de cierre |
| `claves_web.json` | Reproceso web | Accesos cifrados con DPAPI (solo sirven en ese usuario y equipo) |
| `servidores_web.json` | Reproceso web | Webs de mySatcom conocidas |
| `reprocesador_settings.json`, `reprocesador_errores.log`, `logs_envio\` | Reprocesador | Conexión, API (clave DPAPI), copia pendiente, request/response |
| `perfil_sesion.json` | sesión | Auto-descubrimiento del servidor (sin claves) |
| `modulos.json`, `checklists.json` | Centro | Módulos y checklists extra (hoy no hay `modulos.json` en el PC) |
| `datos\in`, `datos\logs`, `datos\tramas` | pruebas manuales | Tramas In/DTO de Bolivia, logs del OFIS y tramas FLIP de ejemplo |
| `sql\1_carga_logs.sql` … `4_estado_real.sql` | lab | Carga, verificación, borrado y confirmación del `estado` real de log_tramas_flip |

## 8. Dónde están los respaldos

**En el PC (`C:\Users\jaao-\Music\DashboardSatcom\`):**

| Carpeta | Qué guarda |
|---|---|
| `respaldo_bugfix_20261127\` | Todo antes de la revisión completa del 27/11 (dashboard 3.3 y Doctor 1.13) |
| `respaldo_merge_20261127\` | Estado intermedio de la revisión (dashboard todavía 3.3, con parte de los arreglos) |
| `respaldo_pruebas_20261127\` | Paquete con dashboard 3.4 y sus pruebas |
| `respaldo_final_20261127\` | Cierre de la revisión: `satcom_dashboard.py` (3.4), `satcom_dashboard_3.5.py`, In a DTO, tema y `test_flip_rx` |
| `respaldo_rediseno_20261127\` | Dashboard 3.5.1, .exe 3.5.1 y 3.6 con SHA256, `antes_reenvio_simphony\` (dashboard 3.6, satcom_app y Construir exe antes de la 3.6.1) y los scripts del lab de Api Integraciones (`lab_secuencial_y_pruebas.sql`, `lab_limpiar_pruebas.sql`, `lab_prueba_reenvio.ps1`) |
| `respaldo_exe\` | Reprocesador 2.5 a 2.8, dashboard 3.3 previo a Simphony, satcom_app 1.2, Construir exe v3.3 y LEEME viejos |
| `respaldo_diagnostico\` | Diagnóstico 1.5 a 1.8 |
| `respaldo_doctor\` | Doctor 1.12 y `reglas_pais` v1 |
| `respaldo_reproceso_web\` | Reproceso web 1.8 a 2.2 y su prueba 2.2 |

**En el proyecto (`DashboardSatcom\`):** `respaldo_revision_20261127\` (copia completa antes de la revisión), `respaldo_revision2_20261127\` (dashboard 3.5, tema, In a DTO y test_flip_rx) y `respaldo_rediseno_20261127\` (dashboard 3.5.1 y `antes_reenvio_simphony\`). También están `respaldo_diagnostico\`, `respaldo_doctor\`, `respaldo_exe\` y `respaldo_reproceso_web\`, iguales a los del PC.

## 9. Pendiente u opcional

**Por confirmar en producción (no se puede en el lab):**
1. El puerto real del API de FLIP. El manual dice ApiClientV5 :9040, pero en clientes se vio `ApiUrl` = :9010. El Reprocesador lo toma del config y el Diagnóstico lo confirma con el paso APIs/Swagger.
2. Las columnas y valores que SARA y el lab no comparten: `ed_num_siguiente` contra `ed_secuencial_actual`, 0 o 1 como "activo", `log_tramas_flip.estado` y el ofuscado contra el cifrado del config. Las herramientas los detectan en vez de fijarlos.
3. **Simphony:**
   - Qué esquema tiene cada cliente (Harmony + POS.API, Api Integraciones o FiscalService), empezando por BK Sucre.
   - En qué carpeta real quedan los `InComprobante_*.txt`.
   - Los valores reales de `POS_CANAL_ENVIO` y `ApiClientUrl`.
   - Si el puerto es 8098 u 8099.
4. **Reenvío Simphony en un CAPS real:**
   - Que `ProcesarComprobantesPendientes` funcione con credenciales y un emisor válido. En el lab respondió 202, conservó el número y no gastó secuencial.
   - Que el Canal 202 sea el correcto para el destino ApiClientV5.

**Funcionalidad que falta:**
- Si fiscalDB está en **MySQL**, hace falta otro conector: hoy todo es pyodbc / SQL Server.
- La base que crea el instalador de Api Integraciones 2.5.1.1 **no trae `spfdb_obtener_transacciones_rango_fecha`**, y por eso `ObtenerTransacciones` da 500. Hay que pedirle el script a Desarrollo o usar el SELECT directo, como hace Reenvío Simphony.
- Probar el Extractor RX e In a DTO con datos reales: tus logs del OFIS y tus `InComprobante_*.txt`.
- Detalles menores: `reprocesador_tramas.py --help` y `reproceso_comprobantes.py --help` abren la ventana en vez de mostrar la ayuda, y el docstring del Reprocesador todavía dice "v2.2".
- Del resumen del 26/11, sin confirmar si siguen abiertos:
  - Generador de trama de CR y EC en `flip_rx` (esperaba logs del OFIS de esos países).
  - Reprocesador multipaís.
  - En el mock del lab, `_activo` siembra 1 y debería ser 0.
  - Correr `scriptSyncExterna.sql` en el lab.
  - DDL real y SP de EC/PA/BO/CR de parte del DBA.
  - Metrotel: 12 folios y 2 en $0.

**Orden y documentación:**
- `LEEME.txt` del PC sigue en el "paquete 3.5". Le falta Reenvío Simphony, `satcom_app` 1.4, el inicio 3.6 y el `.exe` único. Además dice "Midnight Gold", y el tema actual es El Diablo.
- `dist\SatcomHerramientas\` (onedir) quedó en 3.6. Si se va a repartir el .zip, hay que volver a correr `Construir exe.bat`.
- Sobra `pruebas\test_reproceso_web_v21.py.bak`.

**Opcional:**
- Firma digital del .exe (certificado de firma de código + `firma_huella.txt`).
- Volver a la carpeta onedir si algún antivirus marca el .exe único.
- Si Defender lo marca por error, enviarlo como falso positivo.
