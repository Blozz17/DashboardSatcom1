# CLAUDE.md — Centro de herramientas SatcomLa (DashboardSatcom)

> Corte: **03/12/2026, 19:00 UTC** (14:00 en Bogotá). Lo armé leyendo el código de la PC de Julian
> (`C:\MySatcom\DashboardSatcom`), la memoria del proyecto, los hilos del proyecto en Claude
> y los documentos de la carpeta. Si algo de aquí choca con el código de la PC, **manda el código de la PC**.
> Lo aprendido de SARA (la IA de documentación de Satcom) está aparte, en `APRENDIDO_DE_SARA.md` (se carga solo con la línea de abajo).

@APRENDIDO_DE_SARA.md

---

## 0. Lo primero que tiene que saber una sesión nueva

1. **Responde en español**, corto y directo, como colega. Nada de relleno. Julian lee rápido y vuelve después.
2. **No compiles el .exe ni el .zip sin que Julian lo pida explícitamente.** Su límite de uso es apretado
   (ventana de 5 h; una sola compilación le gastó ~30 %). Junta los cambios y compila **una sola vez** cuando él diga.
3. **Nunca adelantes un secuencial ni envíes a producción sin la confirmación de Julian**, cada vez.
   Tampoco escribas en la BD de un cliente por tu cuenta. Las herramientas hacen ensayo primero y piden una palabra escrita (AVANZAR, RELANZAR).
4. **La fuente de verdad es la PC de Julian**. La copia en `/mnt/project-files/DashboardSatcom/` del proyecto está atrasada
   (no tiene, por ejemplo, `brujula.py`, `micros_carga.py`, `reemision_cr.py`, `reprocesador_simphony.py`, `avisos_ui.py`).
   Antes de modificar un módulo, léelo de la PC.
5. **Paquetes a la PC por anclas** (texto que se busca y se reemplaza, estilo `aplicar_n19.py`), no por número de línea ni sha,
   porque varios hilos tocan los mismos archivos. El respaldo es git (Julian, 03/12): **no crear carpetas `respaldo_*`**; antes de cada paquete, el árbol limpio y commit.
   **Desde el 03/12 hay git local** (`C:\Program Files\Git\cmd\git.exe`, rama `main`, sin remoto): un commit por paquete
   y una etiqueta por paquete/.exe (`n33` = base). El `.gitignore` deja fuera claves, perfiles, datos de clientes, respaldos y el .exe.
   Nunca hacer push ni agregar remoto sin que Julian lo pida.
9. **Núcleo común `satcom_core.py`**: ofuscación (ClsString), lectura del mySatcom.config y conexión SQL robusta
   (`conectar_sql`, con `autocommit=False` para transacciones; `conectar_dsn` para Sybase/DSN) viven ahí; no volver a copiarlas en
   un módulo. Pendiente: la detección de la columna del secuencial.
6. **No modifiques pruebas existentes**: las nuevas van en archivos nuevos (`pruebas\test_<tema>_AAAAMMDD.py`).
   Las pruebas usan un `.ini` portable temporal, nunca el registro (HKCU).
7. **Claves solo en memoria.** Nada de contraseñas, usuarios de BD ni credenciales del API en archivos, memoria o mensajes.
   Si alguna se guarda, va cifrada con DPAPI (solo sirve en ese usuario y equipo).
8. Agrupa por **sistema** (Opera, Simphony, Micros, Servidor/mySatcom). Julian no quiere funciones extra que no pidió;
   lo nuevo va dentro de lo que ya existe (sobre todo Pendientes), no en tarjetas nuevas.
   Excepción pedida por él (07/12): la tarjeta aparte **«Buscar en EnvioTrama»** (`envio_trama.py`).

---

## 1. Quién es Julian y qué hace

- Consultor técnico N1 de soporte de facturación electrónica en SatcomLa, en Colombia (zona America/Bogota, UTC-5).
- Clientes: hoteles, restaurantes y casinos. **Países que le importan: Ecuador (SRI), Costa Rica (Hacienda), Colombia (DIAN) y Bolivia (SIN/SIAT).**
  Panamá (DGI/PAC) aparece poco.
- Integraciones: **Opera PMS** (on premise V5 y Opera Cloud) vía OFIS/FLIP, **Simphony** (POS, vía Harmony + Api Integraciones o Satcom.POS.API),
  **Micros 3700** (POS con Sybase/SQL Anywhere) y el middleware **mySatcom**.
- Tareas: diagnosticar tramas IN/OUT y XML, depurar SP en SQL Server, reprocesos en lote, consultas SQL, cierres formales de ticket.

### Restricciones que deciden el diseño
| Restricción | Consecuencia |
|---|---|
| En los servidores de los clientes **no hay Python** | Las herramientas **generan** scripts PowerShell 5.1 o T-SQL/SQL Anywhere, en ASCII, para pegar allá |
| Acceso remoto (BeyondTrust, Zoho Assist, AnyDesk) sin transferencia de archivos | Se manda por portapapeles; los resultados vuelven por captura. Salidas cortas |
| Pedir acceso a la BD del cliente tarda | Se prefiere diagnosticar con tramas, logs y la web; la BD es solo lectura salvo OK |
| Los usuarios finales tampoco tienen Python | Se reparte como **.exe** (PyInstaller) armado en la PC de Julian |
| mySatcom deja subir **máximo 10 archivos a la vez** | Lotes de 10 |

---

## 2. Reglas de trabajo con Julian (acumuladas)

- **Confirmación obligatoria** antes de: adelantar secuenciales, enviar a producción, escribir en la BD de un cliente, compilar.
- Respuestas cortas. Si pide un mensaje para el cliente: **causa raíz + solución + acción preventiva**, formal, en párrafos.
- **Cierres de ticket**: solo párrafos (la herramienta de tickets no acepta tablas), formales, en español, voz pasiva.
- **SP**: entregar el SP completo, respetar estructura, comentarios y espacios, cambiar solo lo necesario y marcar cada cambio con un comentario corto.
- **Código**: marcar cambios con `# cambio:` / `# nuevo:` y subir `VERSION`. Nada quemado de un país, cliente, establecimiento ('001') ni columnas fijas: detectar.
- Interfaces en español, firma **"Powered by: Julian Arroyave"**, responsive (se apilan en pantallas angostas), abren maximizadas, piden la clave de acceso del Centro.
- **Alertas siempre deslumbrantes** (pedido 03/12): franjas de color sólido a todo lo ancho, negrita, icono y dos pulsos. Rojo ✖ bloquea, ámbar ⚠ atención, verde ✔ listo (`avisos_ui.py`).
- Todo lo que corre en el servidor del cliente: PowerShell 5.1 o SQL, **ASCII**, corto, con credenciales pedidas con `Get-Credential`, nunca en el texto.
- Nunca enviar al API sin proteger los secuenciales y sin revisar posibles duplicados.
- Con SARA: una pregunta corta por mensaje, con calma; si no responde a la primera, saltarla. Ver `APRENDIDO_DE_SARA.md`.

---

## 3. Qué es el dashboard

`satcom_dashboard.py` es el **Centro de herramientas**: una ventana PySide6 que lanza cada herramienta en un proceso aparte
(`subprocess.Popen`). Se abre con `Abrir dashboard.bat` (`/edicion escritorio|servidor`, o los atajos `Abrir dashboard Escritorio.bat` / `Abrir dashboard Servidor.bat`, para ver una sola edicion desde el codigo) o `python satcom_dashboard.py` (`--sin-animacion` para escritorio remoto),
o con el .exe `SatcomHerramientas.exe` (que pide la clave).

### Inicio actual (v3.12 en código, la cadena `VERSION` sigue en "3.10" porque una prueba la fija)
**v3.12 (03/12, bloque 1 de diseño):** franja fija bajo las pestañas con el modo (rojo «ENVÍOS REALES PERMITIDOS» / verde «Solo lectura»; clic alterna el candado),
buscador compacto (sin chips de sugerencias; recientes y pista se ocultan dentro de un sistema), en la búsqueda sale **primero el estado** del documento y luego los archivos,
Control/Hoteles/Checklist/Bitácora se reacomodan en pantallas angostas (nada cortado a ~800 px), textos más claros.
**v3.13 (03/12, bloque 2):** Recientes = 3 con número/folio y hora + «ver más» (`etiqueta_reciente`); Centro de control sin reloj gigante
ni «Módulos abiertos»: KPI **Pendientes / Rechazos de hoy / Por vencer** (firma, rangos y resoluciones), cada uno abre su lista;
un solo estilo de título (`QSS_TITULOS`, sin mayúsculas forzadas); Bitácora: una línea por búsqueda (archivos + estado, `_bit_parte`)
y sin rutas completas en pantalla (`sin_rutas`); Ctrl+K con «Últimos usados», grupos Sistemas/Herramientas/Acciones y la tecla a la derecha.
Pregunta **«¿De qué quieres trabajar hoy?»** con 4 tarjetas de sistema (teclas 1–4). Dentro de cada sistema salen primero
**Pendientes** y **«¿Qué hago con este rechazo?»** (están en todos), y luego las herramientas de ese sistema.
«Más» ya no se muestra (la clave `mas` existe solo por pruebas viejas). Las redundantes quedan **solo en Ctrl+K**.

**Centro de control que decide (04/12, auditoría de PM pedida por Julian, `pulso_centro.py` 1.0):** KPI **Índice de salud 0-100** (resta: dejó de facturar 35, vence en 7 días 15, atascados 4 c/u hasta 25, pendientes 1 c/u hasta 15, tendencia que sube 10, rechazos fuera de lo normal 8 c/u hasta 15, revisión vieja 5; tooltip con el desglose, clic copia el resumen ejecutivo); **Qué hacer hoy, en este orden** (cada paso con el botón de su herramienta); **Alerta temprana** (proyección a 30 días con el ritmo real de entrada/salida del seguimiento, hotel con rechazos > media + 2 desvíos, los que mañana pasan a atascados, resoluciones que vencen en 30 días); **¿Qué pasa si…?** (país + «resuelvo por día» → curva y días para quedar en cero); «Copiar resumen ejecutivo» (párrafos, sin tablas; también en Ctrl+K). Solo lee archivos locales (seguimiento, resumen, radar, hoteles).
Otras piezas del Centro: bandeja inteligente (arrastrar log/trama/RX/carpeta), buscador global (Ctrl+F, `--buscar`;
acepta pegar varios folios o una trama ofuscada), paleta Ctrl+K, vistas Inicio / Centro de control / Hoteles / Checklist / Bitácora,
bandeja del sistema, aviso urgente una vez al día (POR VENCER), «Seguir donde quedaste», temas (El Diablo por defecto).

### Herramientas por sistema (de `MODULOS` y `SISTEMAS_DE` en `satcom_dashboard.py`)

**Para todos los sistemas**
| Nombre en pantalla | Script | Versión | Qué hace |
|---|---|---|---|
| Pendientes | `pendientes.py` | 1.3 | Detecta solo los comprobantes con error o huecos (log_tramas_flip vía conciliador, consultaTramasFiltro para huecos de BillNo, web opcional), los agrupa por causa, aplica la regla de cada país y ejecuta con **un solo OK**. «¿Quedaron?» relee a los 1, 3 y 6 min. Informe HTML, seguimiento, correo al cliente (`cierre.py`). Acepta un folio o una lista por argumento |
| ¿Qué hago con este rechazo? | `brujula.py` | 1.1 | Pegas uno o varios mensajes de error: semáforo (reenviar ya / corregir primero / no reenviar), si gasta número, pasos, botón a la herramienta y texto para el cliente. No se conecta a nada |

**Opera (OFIS / FLIP)**
| Nombre | Script | Versión | Qué hace |
|---|---|---|---|
| Extractor RX («Buscar folio») | `flip_rx.py` | 1.24 | RX (JSON), TX (XML) y respuesta de un folio desde logs del OFIS; valida buckets y totales; busca por nombre (-n); «Buscar en la BD…» (log_tramas_flip, solo lectura) con veredicto del folio; «Cargar tramas ofuscadas…»; botón **«JSON a pantalla completa»** (`visor_json`). Limpia el prefijo del consecutivo CO |
| Tramas | `flip_rx.py --modo tramas` | 1.24 | Arma la trama Satcom `<Requerimiento>` desde el RX (generador completo solo **CO**); config por hotel desde tramas autorizadas; reproceso en lote |
| Auditoría de logs | `flip_rx.py --modo auditoria` | — | Solo Ctrl+K (va dentro de Buscar folio) |
| Doctor de tramas | `doctor_tramas.py` | 1.17 | Por qué rechazan (SRI, DIAN, Hacienda, DGI, SIN), cuadre aritmético, corrige casos conocidos (`*_corregido.xml`), informe Word/HTML. También en Simphony |
| Reenviar XML sueltos | `reproceso_comprobantes.py` | 3.3 | Tú traes los XML y salen listos para reenviar: fechas, Timestamp, campos de reproceso, aduana con el Doctor, lotes de 10 (antes «Reprocesos») |
| Reenviar desde la BD o el log | `reprocesador_tramas.py` | 2.9 | Reenvía tramas FLIP/Opera Cloud al API desde la BD, el log de Opera o JSON pegado; copia `_BK_` de secuenciales y restauración; Kit remoto PowerShell (antes «Reprocesador de tramas») |
| Mapa de buckets | `mapa_buckets.py` | 1.0.1 | TrxCode sin grupo `FLIP_TRX_BY_GRP`, códigos que cambian de grupo, buckets de impuestos mezclados; mensaje al hotel y T-SQL |
| Desofuscador | `desofuscador.html` (+ `desofuscar.py` 1.1 CLI) | — | Pegas la columna `trama` de log_tramas_flip y la ves en JSON; compara dos. Offline |
| Reemisión Costa Rica | `reemision_cr.py` | 1.5 | Rechazados de CR con **consecutivo nuevo** (ver §6). 1.5: SECUENCIALES con RucEmisor vacío en toda la tabla = un solo emisor (MARINA) |
| Reproceso web mySatcom | `reproceso_web.py` | 2.4 | Entra a la web, busca las facturas del ticket, lee el error real, baja el DTO, lo corrige con el Doctor y lo carga/reprocesa. Ensayo por defecto. También en Micros y Servidor. **2.4 (07/12, sin compilar):** «Factura no tiene Detalles» (CO 2193: algo de esa factura rompe el SP de detalles; no pasa con todas) queda manual con pasos (Diagnóstico de SP), nunca sube un DTO sin líneas; la lista (Excel, pegados, rechazados de la web) se ve en la tabla con casillas y Ejecutar toma solo las marcadas; lista nueva desmarca «Subir y reprocesar» |
| Buscar en EnvioTrama | `envio_trama.py` | 1.0 | **Nuevo 07/12 (Julian, caso HRI, sin compilar).** Hoteles con el servicio Windows **Satcom.EnvioTrama** (FLIP/Opera V5 → mySatcom en la nube). Escribes factura (`54577` o `001-011-000054577`), huésped (sin tildes ni mayúsculas) o folio; varios separados por coma o línea. Busca en `pathRecibidos` (FTP\Entrada), Procesados (al lado o el que dice el log) y `logs\logRoot*` (también rotados): dónde está, hora de envío, ESTADO, **IdComprobante** y cómo coincidió. Del `Satcom.EnvioTrama.WinService.exe.config` lee **solo** las llaves de `LLAVES_PERMITIDAS` (nunca userApi/passwordApi/proxy/ConLogs); del log no guarda líneas crudas (el bloque «PARAMETROS CONFIGURADOS» trae claves). RecibidoMySatcom = recibido, **no** autorizado; «Ver estado en mySatcom» usa estado_documento si el equipo tiene la BD. Varias en RecibidoMySatcom = avisa «sospechar la cola de Satcom». Entrada > 2 ciclos = revisar que el servicio esté Iniciado. «Elegir carpeta…» sirve para una carpeta con copias del log y los XML. CLI: `python envio_trama.py 54577 --carpeta C:\MySatcom\EnvioTrama [--todo]`. También en Servidor |

**Simphony**
| Nombre | Script | Versión | Qué hace |
|---|---|---|---|
| Simphony: reenviar o reprocesar | `reprocesador_simphony.py` | 1.15 | **1.15 (07/12, Julian):** al leer el appsettings muestra la **Configuración efectiva** del Api Integraciones (pestaña «1 · Conexion»: todas las llaves por sección, claves/usuarios/cadenas ocultas; arriba, «Lo que puede explicar un caso»: AmbientePruebas, PosEnviar, ConsultarEstadoComprobante, ReintentosConsultaComprobante × ConsultarEstadoComprobanteCada, EnviarPendientesCada, purga, CanalEnvio/UrlApiClient, SyncOptions); la franja Salud dice tras cuántas horas deja de consultar «En proceso». Funciones de solo lectura para otras herramientas: `leer_config_api`, `contexto_api`, `alertas_config`, `texto_config_efectiva` (pruebas `test_config_api_20261207.py`). Pegas cheques, TF_NUM o documentos; mira `TRANSACCION_FE`: si tiene requerimiento completo lo **reenvía con el mismo número** (`ProcesarComprobantesPendientes`); si no, reprocesa el payload por `/api/Harmony/PruebaV2` manteniendo el número o con consecutivo reservado. Busca en carpetas por cheque **o factura** (también últimos dígitos). Avisa país/emisor/tipo distinto y bloquea el envío real. Pone ClaveTecnica/Pin de CO antes de enviar. Ensayo y modo prueba por defecto. Botón «Reenvío avanzado…». **1.14 (MARINA 04/12):** «Buscar en carpetas» en hilo con «Detener» y tope de 6000 archivos (antes «No responde»), serie `001-00002-01-0000005217` y clave de 50 también en carpetas, el número suelto ya no sale dentro de un decimal (hora/monto); **«Traer problemas de fiscalDB»** (TF_ESTADO 1/-1/6, rechazados, error, en proceso > 6 h, 30 días) y franja **Salud de fiscalDB** (% autorizado 7 días, tendencia semana contra semana, proyección a 30 días, siguiente paso); «Exportar CSV»; país por TF_CLAVE_ACCESO (506) si no hay config; api/Version 404 = normal |
| Revisor de Simphony | `revisor_simphony.py` | 1.1 | Por qué un cheque no facturó: payloads de Harmony, mapeos (TaxMappingV2, TenderMediaMapping, ServiceChargeMapping) y T-SQL de fiscalDB. 1.1: el T-SQL también trae los TF_ESTADO 0 rechazados/error por TF_ESTADO_COMPROBANTE |
| Reenvío Simphony (avanzado) | `reenvio_simphony.py` | 1.2.5 | Solo Ctrl+K o desde «Reenvío avanzado…». Kit SQL + PowerShell para reenviar desde el CAPS los de `TRANSACCION_FE` en error (1) o pendientes (-1) **sin gastar secuencial** (Api Integraciones :8098 por TF_NUM o ApiClientV5 :9040 con TF_TRAMA_SAT). Nunca reenvía el payload. 1.2.5: SQL 1b lista los TF_ESTADO 0 rechazados/error (no los envía) |
| Doctor de tramas | `doctor_tramas.py` | 1.17 | (compartido con Opera) |

**Micros** (sirve en **todos los países**, no solo Bolivia — corrección de Julian 03/12)
| Nombre | Script | Versión | Qué hace |
|---|---|---|---|
| Cheques de Micros a mySatcom | `micros_carga.py` | 1.5 | Lee la hoja «CHK A CARGAR A MYSATCOM» (o cheques escritos a mano), arma la consulta a `DBA.DOCUMENTO`, elige la fila por fecha/empleado/importe, revisa si ya está en mySatcom, arma el respaldo `respaldo_micros.txt` y `relanzar_micros.sql` (DOC_PROCESO_FE 1→0). **Nunca escribe en Micros**: Julian corre el script en Interactive SQL (decisión suya 01/12) |
| Reproceso web mySatcom | `reproceso_web.py` | 2.4 | (compartido) |

**Servidor y mySatcom**
| Nombre | Script | Versión | Qué hace |
|---|---|---|---|
| Diagnóstico y chequeo («Salud del servidor») | `diagnostico_mysatcom.py` | 1.8.6 | mySatcom.config + BD: config, puertos, APIs/Swagger, colas RabbitMQ `Prod_*`, Seq, servicios/IIS/eventos/LogError_, bases, usuario del API, consecutivos, rechazos, buckets, **vencimiento de la firma** (sc_firma_emisor). Sin Python en el servidor arma PowerShell y T-SQL |
| Diagnóstico de SP | `diagnostico_sp.py` | 1.2 | Nuevo 03/12 (ver §8). 1.1: búsqueda flexible (ceros de más/menos), impuestos globales vacíos con IVA por línea = aviso, cuenta solo líneas. 1.2: busca por folio/BillNo (flip_folioheaderinfo + fecha), avisa folio en cero (grossamount 0) e id_apiclient repetido |
| Rescate FTP | `rescate_ftp.py` | 1.5 | Arma el PowerShell que ubica archivos en el FTP de mySatcom por fechas o documentos (también desde Excel/CSV) y los junta en Descargas |
| Chequeo del servidor | `diagnostico_mysatcom.py --pulso` | — | Solo Ctrl+K (va en Salud del servidor) |
| Conciliador de consecutivos | `conciliador.py` | 1.3 | Solo Ctrl+K. Cruza log_tramas_flip con sc_emision_documento: repetidos, folios dobles, huecos, números sobre el siguiente; rechazos. Solo lectura. Lo usa Pendientes. **1.3 (11/12):** agrupa los intentos por **hotel + FolioNo + tipo** (de la trama), no por id_externo; sin FolioNo usa id_externo. Cada hallazgo trae `folio` (FolioNo) e `id_externo` del último intento; el T-SQL también (SQL 2016+) |
| Reproceso web mySatcom | `reproceso_web.py` | 2.4 | (compartido) |
| Buscar en EnvioTrama | `envio_trama.py` | 1.0 | (compartido con Opera) |

### Piezas de soporte
| Archivo | Versión | Para qué |
|---|---|---|
| `satcom_app.py` | 1.6.4 | Arranque del .exe; despliega los scripts en `Herramientas SatcomLa\` junto al .exe; `--ejecutar` solo corre la lista blanca `PROPIOS`. Copia `reglas_pais.json` y `catalogo_bolivia.json` solo si traen versión mayor |
| `satcom_theme.py` | 2.4 | Tema «El Diablo» (negro carbono, azul técnico, rojo solo en el botón principal, verde volt) y la clave de acceso. 2.4: `pulir()` pasa las filas de 5+ botones a `FilaFlexible` (bajan de línea, texto completo) y ensancha las columnas al título (`cabeceras_completas`) |
| `satcom_sesion.py` | 1.1 | Modo portable, candado de solo lectura, perfil del servidor (`perfil_sesion.json`, sin claves), incidente del ticket, «Sanitizar y salir» |
| `avisos_ui.py` | 1.0 | Estilo común de alertas (rojo/ámbar/verde) |
| `kit_web\SatcomKit.html` (+ `armar_kit.py`, `plantilla_kit.html`, `LEEME_kit.txt`) | 0.5 | **Kit para el servidor del cliente** (Marriott/Hilton: no se puede instalar ni correr .ps1). Un solo HTML que se baja de **Zoho WorkDrive** y abre en Edge/Chrome sin internet: brújula, trama, mySatcom.config pegado, consultas de solo lectura para SSMS + pegar el resultado, y (0.2) **Carpetas (Simphony)**: eliges NoAuthorizedPayloads/NoAuthorizedRequerimientosSAT y la lista del cliente; lee dentro de cada XML en el navegador (mismas reglas que el «PowerShell para el CAPS»). `armar_kit.py` saca las reglas de los .py (nada se duplica a mano) y la página se autoprueba contra la brújula de Python. Tras cambiar reglas: `python kit_web\armar_kit.py` y subir el .html |
| `satcom_core.py` | 1.1 | Núcleo común: `desofuscar`/`ofuscar` (y 2), `parsear_cadena`, `leer_llaves`, `leer_mysatcom_config`, `conectar_sql` (ODBC nuevo→viejo, rutas sin SQL Browser, python-tds), `conectar_dsn`. Lo usan Reprocesador 2.9.2, Diagnóstico 1.8.5, Reprocesador Simphony 1.12.2, Reemisión CR 1.4.1, cargar_logs_bd 1.0.1 (y por ellos Pendientes, conciliador, flip_rx, Diagnóstico de SP) |
| `pulso_centro.py` | 1.0 | Nuevo 04/12: cerebro del Centro de control (índice de salud, alerta temprana, qué pasa si, qué hacer hoy, resumen ejecutivo). Sin Qt, nunca lanza |
| `estado_documento.py` | 1.2 | Nuevo 03/12 (pedido de Julian). En el buscador (número, clave, IdComprobante, folio, trama ofuscada o XML pegado) dice el **estado en la plataforma**: `sat_comprobante.dbo.com_log_comprobante_xml.co_estatus` + catálogo `sat_catalogo.dbo.sc_vista_estados_documentos` (4/7/19 autorizado, 10/15 rechazado, 2/20/52 en proceso, 50/17/16 error); si no está, si llegó a FLIP (`log_tramas_flip`, `id_apiclient` = `co_id_externo`) o está en Simphony (`TRANSACCION_FE`). Solo lectura, conexión del mySatcom.config. CLI: `python estado_documento.py FE100003`. 1.1: el cruce id_apiclient = co_id_externo solo vale cerca de la fecha del envío de FLIP (HRSJ); Simphony muestra TF_ESTADO_COMPROBANTE. 1.2 (CAPS MARINA): sin mySatcom.config toma la conexión del `appsettings.json` del Api Integraciones (solo en memoria); busca serie/clave de 50 en TRANSACCION_FE; el buscador del Centro usa las reglas del Reprocesador Simphony (`_como_simphony`) |
| `visor_json.py` | 1.0 | JSON a pantalla completa: desofusca Base64, formatea, busca sin tildes ni mayúsculas, resalta todo, «3 de 12», Enter/F3/Shift+F3, Esc |
| `informe_dia.py` | 1.2 | «Informe del día» HTML, «Para hoy, en este orden», tendencia; `Revision diaria.bat` / `Programar revision diaria.bat` (tarea programada de usuario) |
| `seguimiento.py` | 1.2 | `seguimiento_<servidor>.json`: nuevos, resueltos, días que lleva |
| `resumen_hoy.py` | 1.1 | Estado de la última revisión para la tarjeta Pendientes |
| `cierre.py` | 1.2 | Correo de cierre para el cliente + CSV de evidencia (nunca se envía solo) |
| `in_a_dto.py` | 1.1.1 | Trama In del POS (`InComprobante_*.txt`) → DTO de mySatcom |
| `cargar_logs_bd.py` | 1.0 | Carga logs del OFIS en log_tramas_flip **solo del laboratorio** |
| `reglas_pais.json` | v3 | Reglas por país y catálogo de mensajes de rechazo (`mensajes`: patrón, causa, acción, fix, `no_reenviar`). Se edita sin tocar código |
| `catalogo_bolivia.json` | — | Catálogo de Bolivia |
| `trama_config.json` | — | Config por hotel para Tramas |
| `bitacora.jsonl` | — | Historial de acciones (una línea JSON por acción) |
| `version_exe.py` | — | Versión del .exe |

---

## 4. Estructura de la carpeta (PC)

```
C:\MySatcom\DashboardSatcom\
  satcom_dashboard.py, satcom_app.py, satcom_theme.py, satcom_sesion.py, avisos_ui.py, visor_json.py
  pendientes.py, brujula.py, conciliador.py, seguimiento.py, resumen_hoy.py, informe_dia.py, cierre.py
  flip_rx.py, doctor_tramas.py, reproceso_comprobantes.py, reprocesador_tramas.py, reproceso_web.py,
  mapa_buckets.py, desofuscar.py, desofuscador.html, in_a_dto.py
  reprocesador_simphony.py, reenvio_simphony.py, revisor_simphony.py
  micros_carga.py, reemision_cr.py
  diagnostico_mysatcom.py, diagnostico_sp.py, rescate_ftp.py, cargar_logs_bd.py
  reglas_pais.json, catalogo_bolivia.json, trama_config.json, receta_web.json, servidores_web.json,
  reprocesador_settings.json, perfil_sesion.json, claves_web.json (DPAPI), bitacora.jsonl
  pruebas\            pruebas automáticas (unittest)  -> correr_todas.py
  test_flip_rx.py     pruebas de flip_rx (raíz, necesita datos\logs)
  datos\              pendientes\AAAAMMDD_HHMMSS\informe.html, capturas, tramas de prueba
  pendientes\, micros_carga\, RX_desde_BD\, reproceso_web\, sql\, fuentes\, ajustes\
  kit_web\, .venv_exe\ (para compilar)
  Construir exe.bat, Construir exe unico.bat, SatcomHerramientas.spec, version_satcom.txt, versiones_build.txt
  SatcomHerramientas.exe, SHA256.txt, SatcomHerramientas_20261203.zip (entrega)
  Documentos: CLAUDE.md, APRENDIDO_DE_SARA.md, LEEME_exe.txt (lo cita Construir exe.bat)
```
**Limpieza 03/12 (pedido de Julian):** se mandaron a la Papelera los `respaldo_*`, los portables del 01/12, build\, dist\,
los `aplicar_*`/`cambios_*`, y los documentos viejos (LEEME.txt, NOVEDADES_v3.1, REVISION_*, PROYECTO_SATCOM_estado_actual,
DOCUMENTACION_SATCOM_consolidada). Los que estaban en git se recuperan con `git show n33:<archivo>`.
En el proyecto de Claude además: `RESUMEN_DETALLADO.md` (26/11), `docs_satcom\` (conocimiento de mySatcom y SARA),
`casos\` (XML corregidos), videos de Micros (30/11 y 01/12).

Las versiones reales salen de la línea `VERSION = …` de cada script.

---

## 5. Pruebas y compilación

### Pruebas
- `Correr pruebas.bat` o `python pruebas\correr_todas.py` (unittest, solo Python). **Último resultado: 570 de 570 (04/12, paquete CAPS MARINA + Centro de control que decide, `test_pulso_centro_20261204.py`).** 05/12: + `test_pendientes_simphony_20261205.py` (21, pasan en la nube; falta correr la suite completa en la PC: deberían ser 591).
  07/12: + `test_envio_trama_20261207.py` (24, pasan en la nube con PySide6 offscreen; en la PC deberían ser ~615). Las tramas imitan las de HRI con nombres inventados; el log trae claves falsas para probar que nunca salen.
- **Escenarios en el lab (03/12, Julian autorizó gastar secuenciales solo en su lab; el portal localhost:9020 no apunta al ente, basta con que llegue):**
  Opera número nuevo (FE100004) y mismo número llegan al portal ✔; blindaje «intento más nuevo del folio» ✔.
  Simphony: el POS entra por `POST /api/Harmony/col` (multipart `payloadSatcom`); sin ClaveTecnica responde código 3, **gasta el secuencial** y deja la fila en **TF_ESTADO 6 (Ingresado)**, que el servicio no toma ni `ProcesarComprobantesPendientes` mueve.
  `PruebaV2` con `esPrueba=false` y cheque nuevo también deja la fila en 6 con `<Requerimiento/>` y sin número (no llega al portal); con un cheque ya procesado devuelve la respuesta guardada o vacía (no duplica).
  **Rescate en producción (Julian, 03/12):** hoy es **manual**. Lo atienden el servicio Pendientes y, sobre todo, el **Api Integraciones en el CAPS**.
  Casi siempre el documento queda en una carpeta de originales; en Simphony, **NoAuthorizedPayloads**. Los archivos suelen ir por fecha,
  pero el nombre muchas veces no trae el número de comprobante, sino el cheque o números raros. Por eso se activa la **vista previa**
  del Explorador y se busca a mano dentro de cada XML el número de documento o de cheque que reporta el cliente como faltante.
  **Desde 1.12.4** el Reprocesador Simphony (pestaña «2 · Buscar en carpetas», botón **«PowerShell para el CAPS»**) arma un PowerShell 5.1 ASCII de solo lectura:
  lee dentro de los XML de NoAuthorizedPayloads/NoAuthorizedRequerimientosSAT/Error* (rutas también del appsettings), cruza la lista del cliente
  (cheque, factura, últimos dígitos, nombre o texto), une payload y requerimiento por el nombre, dice cuáles faltan y con `$Copiar = $true` los lleva a Descargas con `_indice.csv`. Probado en el lab.
  **1.12.5 (Julian: «que no sea tan riguroso»):** la búsqueda acepta el número con o sin prefijo de los dos lados (FE100006 ↔ 100006 ↔ 0000100006), cheque con ceros o prefijo, partes del nombre del archivo y número suelto dentro del XML; la tabla dice «como» coincidió. Mismas reglas en Python (`como_coincide`), PowerShell y Kit.
  **Julian (03/12): prefiere seguir pasando el .exe a los servidores; el Kit web se mantiene solo como respaldo** cuando no se pueda pasar el .exe.
- `python test_flip_rx.py` en la raíz: 48 de 48.
- Smoke de interfaz en offscreen (`QT_QPA_PLATFORM=offscreen`). En la nube no hay libEGL: la GUI no se ve, por eso las pruebas reales van en la PC.
- Si falla algo: re-correr solo lo que falló. Nuevas pruebas en archivos nuevos; no tocar las existentes (dos fijan `VERSION` de dashboard "3.10" y pendientes "1.3"; al subir la versión se actualiza esa prueba).

### Compilación (solo con OK de Julian)
- `Construir exe.bat` (v3.4): crea `.venv_exe`, instala PyInstaller + PySide6-Essentials + pyodbc, **corre las pruebas y si falla no arma**
  (`/sin-pruebas` las salta), `version_exe.py` pone la versión en `version_satcom.txt`, PyInstaller `--windowed --noupx`, firma opcional
  (`firma_huella.txt`), `SHA256.txt`.
- `Construir exe unico.bat` = `/unico` (`--onefile`): un solo `SatcomHerramientas.exe`. Es el que usa Julian. `/bootloader` recompila el arranque.
- Al agregar un módulo: registrarlo en `MODULOS` + `SISTEMAS_DE` del dashboard, en `PROPIOS` de `satcom_app.py`, en el chequeo/`--hidden-import`/`--add-data` de `Construir exe.bat` y en el `.spec`.
- **Estado:** el último .exe se armó el **04/12/2026 07:59** (Centro de control que decide, `pulso_centro.py` 1.0; 570 pruebas OK, PySide6 6.6.3.1, 38,3 MB, SHA256 `dc4c1e64…`, etiqueta `exe-20261204b`; abrió en la PC de Julian). Anterior: **04/12/2026 00:24** (paquete CAPS MARINA, 550 pruebas OK, PySide6 6.6.3.1, 38,2 MB, SHA256 `843b7188…`, etiqueta `exe-20261204`; abrió en la PC de Julian). Anterior: **03/12/2026 22:48** (`Construir exe unico.bat`, 530 pruebas OK, **PySide6 6.6.3.1** (abre en Windows 10 LTSB 2016 de los CAPS), 38,2 MB, versión de archivo 3.10.0.0 porque la cadena `VERSION` del dashboard está fijada en "3.10"; SHA256 `bfb26075…`, etiqueta git `exe-20261203b`). Trae el paquete de pulido HRSJ/MARINA: Reemisión CR 1.5, Reprocesador Simphony 1.13, Revisor 1.1, Reenvío 1.2.5, Diagnóstico de SP 1.2, brújula 1.1, estado_documento 1.1, reglas_pais v3. Abrió en la PC de Julian; falta probarlo en el CAPS de MARINA. Anterior: 03/12 21:20, Qt 6.12, `exe-20261203` (no abría en LTSB).

---

## 6. Reglas por país (las que usan las herramientas)

### Costa Rica (Hacienda v4.4)
- **Regla de Julian (03/12, corregida):** Hacienda no permite reutilizar la numeración consecutiva
  (aviso oficial: hacienda.go.cr/docs/Aviso.Lanumeracionconsecutivadeloscomprobanteselectronicosnosepuedenreutilizar.pdf).
  - Rechazo «La numeración consecutiva # … **ya existe en nuestras bases de datos desde el día # en la clave #**, debe generar documentos nuevos con consecutivos nuevos»
    → **lo único es reemitir con un consecutivo diferente**: adelantar el secuencial y volver a cargar la factura (Reemisión CR). **No** es «nada que hacer». Nunca reenviar con el mismo número.
  - Ese error **más otro** → corregir primero el otro error y reemitir **siempre** con consecutivo nuevo.
  - Si Hacienda no autoriza a la primera, **nunca** reintentar con el mismo número.
  - Implementado en `doctor_tramas.cr_consecutivo_usado(msg)`, Pendientes (causas `cr_consec_usado`/`cr_consec_otro` → A_CR), brújula, `reglas_pais.json` y Reemisión CR.
- Consecutivo de 20 dígitos = sucursal (3) + terminal (5) + tipo (2: 01 FE, 02 ND, 03 NC, 04 TE…) + número (10). Clave numérica de 50 dígitos.
- En el DTO: `<Codigo>` tipo, `<NumeroDocumento>` 10 dígitos, `<Establecimiento>` 3, `<Punto>` 5, clave en `<NumeroAutorizacion>`.
  `NumeroDocumento 0000000000` = mySatcom asigna el siguiente (sirve para la copia de testing, no gasta números).
- Reemitir: fecha de hoy (CR UTC-6), quitar EstadoComprobante, ClaveAcceso, NumeroAutorizacion, FechaIN, FechaAutorizacion. Probar en **testing** primero, luego producción.
- Secuencial: en el Api Integraciones/SQL Server `fiscalDB.dbo.SECUENCIALES` (Secuencia = últimos 10 dígitos; filtrar por RucEmisor, Establecimiento, Punto, CodigoTipo).
  En el cliente MARINA (Ecodesarrollo Papagayo, CR) el sender usa el DSN `FiscalDB` con `generar_secuencial=1` y `schema_secuencial=FiscalDB.`: la tabla real **sigue sin confirmar** (se pidió `SELECT * FROM FiscalDB.SECUENCIALES;`).
  **Julian (03/12): Sybase es solo de Micros.** Simphony (y su fiscalDB) va en SQL Server → consultas de SSMS.
  **MARINA en producción (03/12, CAPS `POS-MARCAPS01WS\SQLEXPRESS`, solo lectura):** `SECUENCIALES` tiene **RucEmisor NULL en todas las filas**
  (**hecho en Reemisión CR 1.5**: si ninguna fila trae RucEmisor, toma la de la serie); `Secuencia` = **último usado** (confirmado contra TRANSACCION_FE);
  tipos 98 «Nota de Consumo» y 97 «Anulación Nota Consumo» además de 01/03/04; `TF_NUMERO_DOCUMENTO` = `001-00002-0000005217` (sin el tipo: buscar también por tipo).
  **Hecho en Reprocesador Simphony 1.13**: el número se busca flexible (5217, 0000005217, 001-00002-01-0000005217, consecutivo de 20, clave de 50 por TF_CLAVE_ACCESO; otro tipo = otro documento). Purga a 90 días (`PurgarDatosBDD`): lo viejo solo está en carpetas. En 90 días todo estaba en estado 0.
  **Pero TF_ESTADO 0 no es «autorizado»:** `TF_ESTADO_COMPROBANTE` traía Autorizado 4859, **En proceso del Autorizador 233, Rechazado 20**, Error al procesar 5, Error Envio Autorizador 1, Error de conexion 1.
  **Hecho (03/12)**: Reprocesador 1.13 (TF_ESTADO 0 + Rechazado en CR → consecutivo nuevo; Error/En proceso → nada, ver el portal), Revisor 1.1, Reenvío 1.2.5 y el buscador (estado_documento 1.1) miran TF_ESTADO_COMPROBANTE. Falta `diagnostico_mysatcom.py`. Todas las filas guardan TF_TRAMA_SAT y payload; cheques se repiten (máx. 2).
  `TF_CLAVE_ACCESO` (50) trae el consecutivo completo y la cédula → sirve para buscar el número.
  Los 20 rechazados y 7 errores (sep–dic) tienen `TF_MENSAJE` NULL y `TF_PAYLOAD_RESPONSE` es la respuesta al POS (código 1, sin motivo):
  **el motivo del rechazo de Hacienda no está en fiscalDB**, solo en mySatcom (portal). PartnerId de la respuesta = `001-00003-04-0000031064` (con tipo).
  **El .exe (PySide6 6.12 / Qt 6.12, Python 3.12) NO abre en el CAPS de MARINA**: Windows 10 Enterprise 2016 LTSB, build 14393 (1607)
  → «DLL load failed while importing QtCore». Qt 6.12 pide Windows 10 1809+. Los CAPS de Simphony suelen ser LTSB 2016. **Probado allá: Qt 6.6.3 y Qt 5.15 abren** → `Construir exe.bat` 3.5 fija PySide6 6.6.3.1
  (498 pruebas OK con 6.6.3; `pruebas\test_qt_compatible_20261203.py`). Recompilado el 03/12 22:48 con 6.6.3.1 (`exe-20261203b`).
  `TF_FECHA_RECEPCION` existe. «En proceso del Autorizador» 233 y creciendo (138 en nov): probablemente se quedó sin actualizar tras 12 consultas.
- **Pendiente de confirmar:** código de referencia **16** «sustituye comprobante rechazado» (vigente desde 01/11/2026); Reemisión CR no agrega `InformacionReferencia`.
  También cédula jurídica alfanumérica en sociedades nuevas (Reemisión CR la marcaría como clave inválida, sin tocarla).

### Bolivia (SIN / SIAT)
- **Fechas (desde 30/11):** al reprocesar se sellan **FechaEmision, FechaEmisionPais y FechaEmisionFormatoPais** con la hora de Bolivia (UTC-4).
  Antes solo FechaEmision y la autorización salía con la fecha vieja (el SIN toma FechaEmisionPais). No volver a «solo FechaEmision» sin que Julian lo confirme.
  Las Pais vacías o 0001-01-01 no se tocan. Código: `doctor_tramas.sellar_texto` y `PERFILES["BO"]["fechas_si_hay"]`.
- Enviar en menos de 3 minutos tras sellar (`bo_sello_3min`, es práctica de tickets; no está en fuentes oficiales).
- Vaciar Cuf, Cufd y ClaveAcceso; 1013 por descuento → DescuentoAdicional; cliente S/N → 77777; «Comprobante duplicado» → descartar.
- **CAJERO vacío (03/12, Los Tajibos, facturas 34250 y 34251):** error SIAT «The element 'cabecera' has invalid child element 'codigoDocumentoSector'. … expected: 'usuario'».
  Causa: el Campo CAJERO de InformacionAdicional llegó sin `<Valor>`, el XSLT no arma `<usuario>`. Solución: poner el cajero (usuario de Opera que cerró el folio; si no se sabe, «RECEPCION») y **reprocesar el INPUT con el mismo número** (no llegó al SIAT).
  El Doctor avisa antes de enviar y «Corregir» lo llena con el cajero de otro documento del mismo folio o lo pide (nunca inventa). Cualquier «expected: '…'» se reconoce. Revisar en Opera/FLIP por qué no viaja el cajero.
- El Doctor usa la hora del país (`UTC_PAIS`), no la del PC, para «fecha futura»; el chequeo «pagos suman» se salta si ningún `<Pago>` trae monto (en Bolivia no lo trae).

### Ecuador (SRI)
- Tras corregir se reenvía con el **mismo secuencial** (y misma clave si no cambia la fecha). Con fecha nueva se quitan EstadoComprobante, ClaveAcceso, FechaIN y FechaAutorizacion para que mySatcom genere la clave nueva.
- `Impuestos` en cada Detalle (incluso 0 %), tasa turística en un solo lugar, `Procesar=true`, propina en el cuadre. Los avisos «Identidad/Impuesto» y «MontoTotalSujetoIva» son normales en tramas de Opera.
- **Error 52 «ERROR EN DIFERENCIAS» (03/12, Giardini, facturas 000035763 y 000035742):** el pago y el TotalImpuesto incluían un cargo que **no entró al Detalle**
  (45.60 + IVA 6.84 = 52.44 y 48.00 + IVA 7.20 = 55.20; tolerancia SRI US$ 5). Causa raíz probable: **TrxCode de Opera sin grupo** (grupo EVENTOS).
  Corrección correcta: **sumar el cargo faltante al detalle** sin bajar el total ni tocar el pago, mismo secuencial. La corrección vieja del Doctor
  (`ec_total`, bajar TotalComprobante) era **incorrecta** y se quitó; ahora es `ec_falta_detalle` (tolera redondeo del IVA). Preventivo: Mapa de buckets.
  Ambas quedaron autorizadas el 03/12. XML en `casos\corregidos_ecuador_20261203\`.

### Colombia (DIAN)
- Rechazo formal de la DIAN (Rechazado/NoAutorizado, StatusCode 99, «Regla: XXX») → **consecutivo nuevo**.
  Nunca llegó a la DIAN (Error, ErrorEstructuraXML, PendienteValidacionSATCOM, NoExisteDocumento, ErrorEnvio*, RecibidoMySatcom, timeout) → **mismo consecutivo**.
  Ya autorizado → nota crédito, nunca otro secuencial.
- Reprocesar con `<Cufe>` vacío; FechaEmisionPais fija en 01/01/0001; prefijo y resolución vigentes; el portal muestra `FE6592` (prefijo+número sin guiones).
- ClaveTecnica/Pin va en InformacionAdicional del requerimiento (lo pone el Reprocesador Simphony 1.12).
- FAJ26/FAB02: el texto del catálogo es dudoso (anexo: FAB02 = extensiones/firma, FAJ26 = responsabilidad tributaria). Julian no los reconoce; los errores de firma se reprocesan a mano desde el portal. **Dejar el catálogo como está.**

### Panamá
- dDV a 2 caracteres, catálogo de TipoIdentificacion, Ubicacion/DireccionSAT. Poco uso.

### Reintento automático
`Satcom.Servicio.Pendientes` solo reintenta ErrorEnvioAutorizador / ErrorConexionAutorizador. Error, ErrorEstructuraXML y Rechazado necesitan corrección y reproceso. Pendientes espera 6 h en estados que se reintentan solos.

---

## 7. Pendientes: cómo decide (resumen)

- **Portal (03/12):** también lee `sat_comprobante.dbo.com_log_comprobante_xml`: por número el último intento; salen errores/rechazos
  y los recibidos sin respuesta del ente hace más de 6 h; se quitan los que tienen un intento autorizado, los que ya salieron de log_tramas_flip
  y los de folios que Opera volvió a mandar (`co_id_externo` = `id_apiclient`). **Nunca se envían solos** (revisar o Reemisión CR).
- Fuentes: `log_tramas_flip` (vía conciliador: POR REPROCESAR, SIN NUMERO, HUECO…), huecos de BillNo confirmados con `consultaTramasFiltro`
  (credenciales del API desde mySatcom.config, solo en memoria), web de mySatcom opcional; también `NoAuthorizedRequerimientosSAT` / `NoAuthorizedPayloads` de Simphony (en el buscador).
- **Simphony en el CAPS (1.3, 05/12):** si existe el `appsettings.json` del Api Integraciones, Pendientes lee fiscalDB.TRANSACCION_FE
  (`problemas_fiscaldb` + `decidir` del Reprocesador Simphony) y las carpetas NoAuthorized*/Error* (solo esas, no el FTP), cruzadas con fiscalDB
  (autorizado o ya listado = no sale). **Julian (05/12): «reenviar los seguros, resto a revisar»:** solo TF_ESTADO 1/-1 con requerimiento completo
  y sin bucle va en el OK (`A_SIMPHONY`, ProcesarComprobantesPendientes por TF_NUM, uno por uno, relee la fila antes, se detiene ante HTTP raro;
  «¿Quedaron?» relee TF_ESTADO/TF_ESTADO_COMPROBANTE). CR rechazado → lista de Reemisión CR. Estado 6, sin trama, En proceso, carpetas → revisar. Nunca PruebaV2.
- Agrupa por causa, aplica la regla del país, muestra vista previa y pide **un solo OK**.
- Acciones automáticas: reenviar con el mismo número (Reprocesador + verificación + restaurar filas bajadas desde la copia), número nuevo solo si nunca tuvo número
  y solo para timeout/conexión/sin mensaje, reproceso web. CR → lista para Reemisión CR. Rechazos de contenido EC/CO/BO, configuración, identificación inválida → «revisar».
- Blindaje (1.1): revisa justo antes de cada envío (ya emitido, intento más nuevo, número usado por otro folio → no envía); **nunca sube un secuencial** (el número debe ser < siguiente);
  números duplicados → revisar; restaura enseguida por ítem; se detiene ante el primer resultado raro; factura + NC del mismo folio → revisar; ≥3 fallas → revisar; facturas y más viejos primero.
- Avisos: firma .p12 por vencer (`sc_firma_emisor.fe_fecha_expiracion`), rangos/resoluciones por vencer (ignora SecuenciaFin ≤ 0 y FechaFin < 1900).

---

## 8. Diagnóstico de SP y visor JSON (03/12, paquete n33)

**Caso de origen (HRSJ, Costa Rica, tiquete):** una factura con datos completos en Opera salió como **«Consumidor Final»** porque
`spflip_cr_info_cliente_44` no devolvía el cliente para ese id_apiclient (exigía `[primary]='true'` en la dirección/datos del pagador).
Después del arreglo del SP devolvió el cliente completo. Julian también revisó el peso de las BD (SQL Express, tope 10 GB por base).

**`diagnostico_sp.py` 1.0** (tarjeta Servidor y mySatcom, o Ctrl+K «Diagnóstico de SP»):
1. Escribes comprobante, folio o id_apiclient → lo busca en `log_tramas_flip` (id_apiclient y emisor).
2. Muestra el peso de cada base y alerta si alguna se acerca a 10 GB.
3. Lee en `sat_catalogo.dbo.sc_flip_emisor` qué SP arma cada parte (cliente, comprobante, impuestos, detalles); si está vacío, usa el del país.
4. Ejecuta cada SP con ese id_apiclient **dentro de una transacción que siempre hace ROLLBACK**; no ejecuta los que tocan secuenciales o hacen COMMIT. Marca el que viene vacío o falla y la causa probable («cliente vacío → Consumidor Final»).
5. «Arreglo guiado»: no cambia ningún SP; arma 5 scripts para SSMS (respaldo, versión `_test`, prueba con el caso, `ALTER`, revertir). Botón «JSON del caso».
- Probado solo con pruebas y humo offscreen; **Julian lo prueba él contra la BD** (prueba sugerida: comprobante 0010000104000084652).

**`visor_json.py` 1.0:** botón «JSON a pantalla completa» en el Extractor RX (y en Diagnóstico de SP). Inspirado en la «Pantalla completa» del Reprocesador FLIP/OPERA, que a Julian le pareció la más útil.

---

## 9. Conocimiento técnico clave (confirmado en práctica)

- **Flujo Opera:** checkout → OFIS/FLIP (Folio JSON) → API.OFIS.FLIP (IIS, Basic) → `sat_logging.dbo.log_tramas_flip` → SP `spflip_<pais>_*` del emisor → XML Requerimiento → EnvioTramas.exe → mySatcom → ente fiscal.
- **Trama en log_tramas_flip:** Base64 de (4 bytes con el largo + GZip). En T-SQL: `DECOMPRESS(SUBSTRING(CAST('' AS XML).value('xs:base64Binary(sql:column("trama"))','varbinary(max)'),5,2147483647))`.
- **Secuenciales FLIP:** `sat_catalogo.dbo.sc_emision_documento` (en producción/lab se vio `ed_num_siguiente` + `ed_info_adicional`; la documentación dice `ed_secuencial_actual`): **detectar, no fijar**.
  Cada POST a `procesar` sube el número; `reprocesar` con el IdRequerimiento existente lo conserva.
- **API de FLIP:** el manual dice ApiClientV5 :9040; en clientes reales se vio `ApiUrl` = :9010. Tomarlo del config. Basic con UsuarioAPI/ClaveAPI **ofuscados tal cual** (en claro da 401). El usuario es `login&NEMONICO` y el API usa el emisor del usuario.
- **Api Integraciones, configuración (07/12):** la pantalla `localhost:8099/configuraciones` lee y escribe el `appsettings.json` (MySatcomConfig) y reinicia el servicio (`restart-service.bat`); **no está en fiscalDB**. En BD solo hay `fiscalDB.dbo.PARAMETROS_INTEGRACION` (por tienda/RVC/estación). Esquema oficial de fiscalDB y SP en `C:\MySatcom\Satcom.Api.Integracion\Api\Templates\SQL\Scripts` (v2.5.1.1); el servicio reintenta TF_ESTADO -1, 1 y **5**. Guía: `/mnt/project-files/guias/api_integraciones_simphony_inventario.md`.
- **Simphony:** fiscalDB.TRANSACCION_FE (TF_ESTADO 0 OK, 1 error, -1 pendiente; TF_PAYLOAD_REQUEST, TF_TRAMA_SAT…). Reenviar TF_TRAMA_SAT no gasta secuencial; reenviar el payload con GenerarSecuencialSimphony=true numera de nuevo.
  Carpetas reales del Api Integraciones: `C:\MySatcom\Satcom.Api.Integracion\NoAuthorizedRequerimientosSAT` (archivos `RequerimientoSATSec_FE-<num>-dd-mm-aaaa-hh_mm_ss.xml`) y `\NoAuthorizedPayloads` (sin `\Api\`).
- **Micros:** en el servidor Micros, SQL Central / Interactive SQL (SQL Anywhere 17), DSN ODBC `Micros`, tabla `DBA.DOCUMENTO`. Relanzar = `DOC_PROCESO_FE` de 1 a 0 en la fila correcta (por DOC_ID), COMMIT; el servicio MySatcomSender lo toma en ~1 min y el flag vuelve a 1 (eso solo no prueba éxito: confirmar en mySatcom).
  Pendientes de envío: `doc_proceso_fe = 0 AND doc_facturado = 1`. DOC_NUM = número de factura. La config del sender (`mysatcom.sender.service.exe.config`, appSettings DB_SERVIDOR/DB_USER/DB_PWD) se lee en tiempo de ejecución; **nunca guardar esas credenciales**.
- **Dónde vive cada cosa (Julian, 03/12):** **Simphony**: el servicio de Satcom (Api Integraciones :8098, Swagger) corre en el **CAPS** de la propiedad,
  que es la unidad más importante; ahí se procesa todo lo de Satcom y ahí suele estar la base (fiscalDB). **Opera**: en el servidor que designa el hotel
  está el servicio de Satcom: **EnvioTramas** en las versiones nuevas y **Bridge** en las viejas (misma función); también los puertos del Swagger.
  **Producción usa Redis, nunca Memurai** (Memurai solo en el lab). RabbitMQ: consola en el **15672**.
- **Después de cambios por SQL en mySatcom:** limpiar Redis (Memurai solo en el lab) (`FLUSHALL`) o «Refrescar Caché» en la web, e `iisreset`.
- Laboratorio de Julian: SQL `JAM\MSSQLSATCOM`, IIS SiteV5 9020, ApiV5 9011, ApiClientV5 9040, Api Integraciones 8098. Solo para pruebas sencillas: **manda producción**.

---

## 10. Casos resueltos y causas raíz

| Fecha | Caso | Causa raíz | Solución |
|---|---|---|---|
| 25/11 | Metrotel CB008 (CO, Opera Cloud) | TrxCode 5130/5131/5132 sin bucket | GROUP_20 Misceláneos; consecutivo id 1045; FE116984 autorizado con `reprocesar` + IdReq. Quedaban 12 folios y 2 en $0 (sin confirmar si siguen) |
| 30/11 | Bolivia, web reprocess | Solo se sellaba FechaEmision; SIN toma FechaEmisionPais | Sellar las 3 fechas (§6) |
| 30/11 | Costa Rica, Excel «Reproceso facturas noviembre» | Hacienda no deja reprocesar | Reemisión CR con consecutivo nuevo |
| 01/12 | Micros Bolivia (Los Tajibos), cheque 3028 | Cheque no llegó a mySatcom | Relanzado con DOC_PROCESO_FE 1→0; flag volvió a 1 en ~1 min |
| 01/12 | Simphony lab SCOL 99004/99005 | Requerimiento sin ClaveTecnica | Reprocesador Simphony 1.12 la busca y la pone antes de enviar |
| 03/12 | Bolivia Los Tajibos 34250/34251 | CAJERO vacío → falta `<usuario>` | Poner cajero, reprocesar INPUT mismo número |
| 03/12 | Ecuador Giardini 000035763/000035742 (SRI 52) | Cargo de Opera sin grupo, no entró al detalle | Sumar el cargo al detalle, mismo secuencial; autorizadas |
| 03/12 | Costa Rica HRSJ «Consumidor Final» | SP `spflip_cr_info_cliente_44` no devolvía el cliente | Arreglo del SP (hecho por Julian); nace Diagnóstico de SP |
| antes | Grand Hyatt Bogotá, GM Hotel/TRYP (EC), Plaza Danta/Santarena (CR), LIRRZ (CR), BK Brisas/BK Sucre (BO) | Ver `RESUMEN_DETALLADO.md` §17 | — |

---

## 11. Historial de versiones del Centro (resumen)

- 26/11: dashboard 3.0, flip_rx 1.15, reprocesador 2.4, Doctor 1.9, Diagnóstico 1.0.
- 27/11: revisión completa; dashboard 3.4 → 3.6.1 (inicio rediseñado, Reenvío Simphony), 90 pruebas, .exe único 3.6.1.0.
- 30/11: 3.7 Reemisión Costa Rica; arreglo de fechas de Bolivia (reproceso 3.3, Doctor 1.15).
- 01/12: 3.8 Cheques de Micros; flip_rx 1.19–1.21 (nombre, BD, tramas ofuscadas); Reprocesador Simphony 1.12; .exe 3.8.0.0 (último compilado).
- 02/12: 3.9 rediseño (Pendientes 1.0 → 1.2, Buscar folio, Salud del servidor, «Más»); 3.10 estado en la tarjeta, trama pegada, «¿Quedaron?», brújula, informe del día, seguimiento, cierre, desofuscador, firma, por vencer; 3.11 inicio por sistema. Paquetes n13–n22.
- 03/12: n23/n24 Simphony una entrada y nombres nuevos; n25 Micros para todos los países; n26/n27 regla de consecutivo CR; n28/n29 Reprocesador Simphony (cheque o factura, carpetas reales, paso siguiente automático, secuenciales visibles, avisos de país/tipo);
  n30 alertas deslumbrantes; n31 Bolivia CAJERO vacío; n32 Ecuador error 52; n33 Diagnóstico de SP + visor JSON. **391 pruebas, nada compilado.**
- 07/12: tarjeta **Buscar en EnvioTrama** (`envio_trama.py` 1.0, Opera y Servidor; satcom_app 1.6.4; .spec y Construir exe.bat). Sin commit ni compilar.

---

### 11b. Cambios del 09/12/2026 (análisis de ~50 tickets de Zoho cerrados, sep-dic)
- `reglas_pais.json` v4 (27 mensajes): campo opcional `prevencion` (el Doctor y Brújula lo muestran); códigos CR -17/-38, -411, -51, monto negativo, NC con clave del documento referenciado, -37, -466; BO 913/CUIS; EC SRI 58 (guías de remisión; el patrón de «clave 80» ya no lo captura); timeout «Execution Timeout Expired». Los textos de los códigos de Hacienda están inferidos de los tickets: confirmarlos con el catálogo oficial.
- `doctor_tramas.py` 1.18: `revisar_datos_pais` (CR: cédula jurídica de 9 dígitos, ActividadEconomica corta, totales que no suman, montos negativos; CO: nombre/razón social terminado en puntuación; BO: líneas en cero) y tres arreglos nuevos (`cr_cedula_juridica` solo si el nombre trae la cédula completa, `cr_actividad_receptor`, `cr_totales`).
- `pendientes.py` (VERSION sigue en 1.3 por test_noche): causas `cuis_bo` (no se reenvía antes de arreglar el CUIS) y `sin_detalles` (a Mapa de buckets); «Sin datos de resumen» con palabras de timeout se clasifica como timeout. `cierre.py` 1.3 con sus textos. `brujula.py` 1.2 añade «Prevención:». `diagnostico_sp.py` 1.3 mide los segundos de cada SP (≥5 s = aviso, posible timeout). `conciliador.py` 1.2: FOLIO DOBLE menciona Resend Fiscal Folio. `revisor_simphony.py` 1.2: SQL de cheques con dos documentos.
- No hecho aún: guías de remisión EC en el Doctor (falta un XML de ejemplo), Reemisión CR (pre-chequeo y NC con la clave autorizada), Pendientes Bolivia por lista del cliente.
- Pruebas nuevas: `test_zoho_doctor_20261209.py` (16) y `test_zoho_modulos_20261209.py` (10). Sin copiar a la PC con commit ni compilar.

## 11c. Ediciones y cambios del 15/12/2026 (rama `ediciones-20261215`, sin compilar, sin push)

**Resultado de `python pruebas\correr_todas.py` (15/12, en la PC):** 906 pruebas, 1 falla, la conocida `test_noche3_20261202 test_no_mezcla_servidores_ni_guarda_clave` (fechas viejas). Nada compilado.

- **Ediciones Escritorio / Servidor** (`ediciones.py` 1.0 + `ediciones.json`). El manifiesto manda: `comunes`, `herramientas` (clave → edición `ambas|escritorio|servidor` + archivos) y `apoyo` (librerías que otras herramientas importan: brujula→pendientes, flip_rx→reprocesador_tramas…). `edicion_actual()` por `SATCOM_EDICION` o `edicion.txt` junto al .exe; **sin edición fijada (carpeta de desarrollo) no se filtra nada**. Una prueba revisa que ninguna edición importe en duro un archivo que no lleva (`pendientes.py` y `micros_carga.py` usan `_reproceso_web()` con aviso claro).
  `satcom_dashboard.cargar_modulos(carpeta, edicion)`, `satcom_app.propios(edicion)` y `brujula.abrir` rechazan lo de la otra edición aunque se pida con la clave.
- **Compilar por edición** (solo con OK de Julian): `Construir exe.bat /edicion escritorio|servidor` (v3.6; combina con `/unico`, `/sin-pruebas`, `/bootloader`) usa `armar_edicion.py` (CLI `--linea/--faltan/--nombre`), nombre de .exe y zip por edición, `edicion.txt` y `SHA256_<nombre>.txt` por edición; el `.spec` lee `SATCOM_EDICION`. **Al agregar un archivo: manifiesto + las líneas `rem`/comentario de referencia del .bat y el .spec** (una prueba lo exige).
- **Consulta SQL de tramas** (`consulta_tramas.py` 1.0, botón «Consulta SQL de tramas…» en Buscar folio): lista pegada (espacios, comas, comillas, duplicados, minúsculas) → T-SQL que desofusca `log_tramas_flip` con búsqueda **flexible** (con o sin prefijo; modo exacto y «último intento»). Números de 4 dígitos o menos traen AVISO. Solo arma texto; nada se ejecuta. flip_rx sigue en VERSION "1.27" (una prueba la fija).
- **Tipo de cliente** (`satcom_sesion.tipo_cliente / fijar_tipo_cliente`, chip «Cliente: …» del dashboard): hosting / inhouse. Se guarda en el perfil, sin claves.
- **Un solo «Reprocesar»** (`reprocesar_opciones.py` 1.0): una tarjeta por sistema que pregunta de dónde vienen los comprobantes y abre la herramienta. Es vista: `MODULOS` y Ctrl+K no cambian.
- **Modo Costa Rica en el Reprocesador de tramas** (`cr_reemision_nucleo.py` 1.0 sacado de `reemision_cr.py`; `ModoCR` y `DialogoCostaRica` en `reprocesador_tramas.py`, menú Herramientas): Excel → plan → ensayo (ROLLBACK); **avanzar el secuencial exige escribir AVANZAR** (sin la palabra lanza PermissionError antes de abrir un cursor). **`reemision_cr.py` y su tarjeta siguen intactos** (decisión de Julian).
- **Recomendador** (`recomendador.py` 1.0 + `recomendador_reglas.json`, solo Escritorio): pegar texto de un ticket en el buscador → hasta 4 herramientas con el motivo; no ejecuta nada. `ocultar_secretos` pone `[oculto]` en contraseñas, claves, usuarios de acceso remoto y tokens **antes** de leer; ni `datos` ni la bitácora llevan texto del ticket (solo «sugerencia X, abrió Y»). Si la mejor herramienta es de Servidor, lo dice. Reglas editables sin tocar código; `pruebas\datos\titulos_tickets.csv` (50 asuntos genéricos) exige ≥ 80 % de acierto.
- **Zoho Desk, solo lectura** (`zoho_desk.py` 1.0): escribir `#12345` en el buscador trae asunto y primer mensaje (solo GET, limpios) y los pasa al Recomendador. El token (Self Client con Desk.tickets.READ, Desk.basic.READ, Desk.search.READ) lo escribe Julian en un cuadro la primera vez y se guarda **cifrado con DPAPI** (`satcom_core.guardar_secreto / leer_secreto`; fuera de Windows lanzan NotImplementedError). **Probado solo con respuestas simuladas; nunca se usó un token real.** **16/12 (zoho_desk 1.1):** ya no se pega un access_token (vence a la hora): un solo cuadro pide Client ID + Client Secret + código del Self Client + orgId, canjea el código por un refresh_token y guarda todo cifrado; el access_token se renueva solo (y una vez ante 401). El error muestra el código HTTP y una pista. `#zoho` en el buscador borra lo guardado y vuelve a pedirlo. Prueba: `test_zoho_refresh_20261216.py`. Falta probar con la cuenta real de Julian; sin commit ni exe. Falta: probarlo con el token de Julian (orgId y dominio `desk.zoho.com`; otro dominio se guarda en `zoho_desk_dominio`).
- **Versiones por módulo** (las cadenas pinadas por pruebas no se tocaron): consulta_tramas 1.0, ediciones 1.0, armar_edicion 1.0, reprocesar_opciones 1.0, cr_reemision_nucleo 1.0, recomendador 1.0, zoho_desk 1.0; dashboard "3.10", flip_rx "1.27", reprocesador_tramas "2.9.4" y satcom_core "1.1" sin cambio de cadena aunque tengan código nuevo.
- Pruebas nuevas (`*_20261215.py`): consulta_tramas, ediciones, dashboard_edicion, armar_edicion, tipo_cliente, reprocesar_opciones, cr_nucleo, cr_modo, recomendador, zoho_desk.
- **Edicion dentro del .exe (15/12, corregido tras probar los .exe):** en el .exe `ediciones.json` y `edicion.txt` viven en `<_MEIPASS>\\app`, no junto al modulo; antes no se leian y no se filtraba nada. Orden: `SATCOM_EDICION`, `edicion.txt` empaquetado (`armar_edicion.escribir_edicion_empaquetada` lo mete en `app\\` al compilar), `edicion.txt` junto al .exe. El manifiesto trae `sistemas` por edicion (Escritorio solo Opera; Servidor los 4) y el titulo dice «· Escritorio» o «· Servidor». Pruebas: `test_edicion_empaquetada_20261215.py`.
- **Pendiente con Julian:** OK para compilar los dos .exe (`/edicion escritorio` y `/edicion servidor`) y para cualquier push; probar a mano la ventana de «Consulta SQL de tramas» (solo se probó con pruebas) y el modo CR contra su lab.

## 12. Abierto / por confirmar

1. **Probado en el CAPS de MARINA (04/12):** el .exe Qt 6.6.3.1 abre; secuencial en ensayo OK (63980–63982, ROLLBACK); diagnóstico 5217 → cheque 28539 OK. Arreglado en el paquete del 04/12: buscador sin config, serie en carpetas, «5217» en una hora, carpetas «No responde», botones cortados, Swagger 404. Falta probar ese paquete allá (Traer problemas, Salud, Detener). Conciliador por FolioNo: hecho en 1.3 (11/12, sin compilar). TF_ESTADO_COMPROBANTE en `diagnostico_mysatcom.py`: hecho en 1.8.6 (T-SQL de reproceso).
2. CR: tabla real del secuencial de MARINA (fiscalDB en SQL Server); código de referencia 16 en la reemisión; paso 3 opcional (subir lotes a testing/producción desde la herramienta).
3. Bolivia: revisar en Opera/FLIP por qué no viaja el CAJERO en Los Tajibos (y el aviso «spflip_bo_detalles_rbi no retorna información»).
4. Ecuador: encontrar el TrxCode sin grupo de Giardini (folios 3854891 y 3852886) en Mapa de buckets.
5. Diagnóstico de SP: **probado en producción HRSJ (03/12)** con 00100001040000084652: cliente OK tras el arreglo; `spflip_cr_imp_globales_recalculado_wa` vacío porque el IVA va por línea en `spflip_cr_detalles_recalculado_wa` (normal). Ojo: IVA por línea 19973.18 vs TotalImpuesto 19973.17. Falta confirmar en el portal que quedó autorizado. 1.1 sin compilar.
6. (Hecho 05/12 en código, Pendientes 1.3: fiscalDB + NoAuthorized* de Simphony; ver §7.) Falta probarlo en un CAPS real (MARINA) y compilar cuando Julian diga.
7. Origen de las reglas `bo_sello_3min` y `ec_ruc_pruebas` (no están en fuentes oficiales).
8. `log_tramas_flip.estado`: en producción HRSJ (03/12) solo hay **NULL** (38.073, hasta hoy) y **3** (777, último 27/11); nada de -1/0/1. **3 = error al armar el comprobante: confirmado** con `detalle_proceso` (VAL_ERROR de identificación «00»/«000», «Sin datos de resumen… no retorna información», «La subconsulta ha devuelto más de un valor»); el conciliador ya lo trata así (`ESTADOS_NUM`). NULL = sin error (inferido: es la gran mayoría y sigue hasta hoy).
   **HRSJ, estado 3 «La subconsulta ha devuelto más de un valor» (225 casos desde 2025):** el `id_apiclient` (= `id_sat` en las tablas `sat_logging.dbo.flip_*`)
   **se repite entre envíos de fechas distintas** (81742497: 2025-04-11 11:48:17 y 2026-11-21 11:48:17, ¡misma hora!) y los SP leen `flip_totalinfo`/`flip_folioheaderinfo` solo por id_sat → 2 filas.
   30 id repetidos: en los 30 el 1.er envío salió bien y el 2.º falló (no hubo comprobantes mezclados); **28 folios nunca se facturaron** (may/2025–nov/2026; solo 40637078 y 31959605 salieron en un reintento). Cruce por FolioNo con `flip_folioheaderinfo` (id_sat + fecha_sat ±5 s).
   Hipótesis: el id se genera a partir de la hora del día. Es del producto (API.OFIS.FLIP) → escalar a Satcom. Nunca cruzar por id_apiclient sin la fecha.
   En HRSJ `log_tramas_flip` no tiene `request_opera` (el JSON va en `trama`); `id_externo` = FiscalFolioId, cambia en cada envío (desde el conciliador 1.3 se agrupa por FolioNo).
   Mismo día: `sc_emision_documento` en HRSJ tiene `ed_num_siguiente` (decimal) e `ed_info_adicional` (xml), no `ed_secuencial_actual` (SARA se equivocó).
9. Generador de trama de CR y EC en flip_rx (esperaba logs del OFIS); fiscalDB en MySQL necesitaría otro conector.
10. (Resuelto 03/12: el `LEEME.txt` viejo se quitó.)
11. Buscar en EnvioTrama (07/12): probar en un servidor real con el servicio (HRI, `HRISRVOFIS01`): ruta real del config y de `logs\`, nombre de los logs rotados y si el servicio escribe más estados en el log después del RX (con `downloadRIDE`/`downloadXMLAutorizado` en false la consulta está deshabilitada y el log solo trae la recepción). Falta compilar.

---

## 13. Fuentes que se leyeron para este archivo

- Memoria del proyecto (bolivia-reproceso-fechas, cr-consecutivo-no-reutilizable, micros-carga-documentos, rediseno-pendientes, reemision-costa-rica, dashboard-310-reenvios, sara-*).
- Hilos: «Probar y corregir todo el dashboard» (los ~90 mensajes más recientes, 03/12; lo anterior viene de la memoria), «Preguntar a Sara sobre Satcom» (completo),
  «Reprocesar documentos de Simphony», «Automate Costa Rica re-emission», «Subir y relanzar documentos desde Micros» (los mensajes finales de cada uno).
  «Fix Bolivia date in web reprocess» y «Resumir el proyecto y la documentación» no se releyeron mensaje a mensaje: su resultado está en la memoria y en `PROYECTO_SATCOM_estado_actual.md`.
- Código de la PC (líneas `VERSION`, `MODULOS`, `SISTEMAS_DE`), lista de `pruebas\`, `reglas_pais.json`, `LEEME*.txt`, `PROYECTO_SATCOM_estado_actual.md`, `REVISION_NORMATIVA_20261202.md`, `RESUMEN_DETALLADO.md`, `docs_satcom\`.
- No se incluyeron claves, contraseñas ni datos personales de clientes.
