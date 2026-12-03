# Lo aprendido de SARA sobre Satcom, mySatcom, FLIP, Opera, Simphony y Micros

> Corte: 03/12/2026. **SARA** es el asistente de IA de documentación de Satcom. Se consultó con la cuenta de Julian en
> https://sara.satcomla.com (27/11/2026) y en https://monitoreo.mysatcomla.com/chat (01–02/12/2026, desde el navegador de la app).
> Fuentes de este archivo: `docs_satcom\` del proyecto (sara_respuestas.md, sara_crudo\, flip_y_config.md, xml_requerimiento.md,
> referencia_satcom.md, paises\*.md), el hilo «Preguntar a Sara sobre Satcom» (completo) y la memoria del proyecto (sara-*).
>
> **Cómo leerlo:**
> - Todo lo de aquí lo dijo SARA salvo que diga **[práctica]** (confirmado por Julian, tickets o laboratorio) o **[inferido]** (conclusión nuestra).
> - SARA misma advierte que puede equivocarse. Donde la práctica la contradijo, está marcado **⚠ CORREGIDO**. **Manda producción.**
> - No hay claves ni datos de clientes en este archivo.

---

## 1. Cómo preguntarle a SARA (reglas de Julian)

- **Una pregunta corta por mensaje**, con calma. Si a la primera no responde («No pude completar la consulta en los pasos permitidos»), **saltarla**.
  El 01/12 se le hicieron varias seguidas y se cayó; Julian pidió parar y retomar más despacio.
- Preguntar siempre por las diferencias de **Ecuador, Costa Rica, Colombia y Bolivia** (los países de Julian), no solo Colombia.
- Julian dejó autorizado (01/12, 9:49 p. m. Bogotá) consultar a SARA toda la noche sin pedir permiso por pregunta; la conexión del navegador sí la tiene que aceptar él si la PC se desconecta.
- Julian pidió **omitir** la pregunta del error «SERVER50105».
- Lo que SARA no sabe, lo dice o falla; nunca dar por cierta una respuesta suya sin contrastar.

---

## 2. Número / consecutivo al reprocesar un rechazo, por país

| País | Qué dijo SARA | Estado |
|---|---|---|
| **Ecuador** | Se corrige y se reenvía con el **mismo secuencial y la misma clave de acceso** (SRI ficha 5.10). Solo hace falta uno nuevo si el emisor tiene un bloqueo no corregible (RUC inactivo, establecimiento cerrado). No hay que vaciar EstadoComprobante ni NumeroAutorizacion: mySatcom los sobrescribe. En mySatcom v6 el cambio manual de la clave está deshabilitado para Ecuador | Coincide con la práctica **[práctica]** (Giardini 03/12 autorizó con mismo secuencial). Si cambia la fecha, en la práctica se quitan los campos de estado para que mySatcom genere la clave nueva |
| **Costa Rica** | Ronda 1: «si no quedó autorizado se reenvía con el mismo número». Ronda 3: **siempre un consecutivo nuevo**, referenciando el rechazado (código 07/10) | **⚠ CORREGIDO**: la ronda 1 estaba mal. Regla de Julian y aviso oficial de Hacienda: la numeración no se reutiliza; se reemite con consecutivo nuevo (ver CLAUDE.md §6) |
| **Colombia** | Rechazo **formal de la DIAN** (Rechazado/NoAutorizado + `StatusCode 99`, `IsValid false`, ErrorMessage con «Regla: XXX») → **consecutivo nuevo** dentro del rango. **Nunca llegó a la DIAN** (Error, ErrorEstructuraXML, PendienteValidacionSATCOM, NoExisteDocumento, ErrorEnvio*, RecibidoMySatcom, timeout) → **mismo consecutivo** (la regla 90 de la DIAN solo aplica si ya lo recibió). Ya autorizado → nota crédito, nunca otro secuencial | Usado así en Pendientes |
| **Bolivia** | Número correlativo nuevo + CUF nuevo. Caso CUF de contingencia: conservar los datos originales, **no cambiar fecha, hora ni número** (CUF local) | En la práctica, cuando no llegó al SIAT (p. ej. CAJERO vacío) se reprocesó el INPUT con el mismo número **[práctica]** |

Costa Rica, dato de SARA: si en la trama va `<NumeroDocumento>0000000000</NumeroDocumento>`, mySatcom asigna el siguiente consecutivo.
Tabla auxiliar mencionada: `com_aux_resumen_CR`. Mismo comprobante de Hacienda: «No se reutiliza una clave ya recibida: nuevo consecutivo y código de seguridad».

---

## 3. Opera / FLIP

### Flujo
checkout → OFIS/FLIP envía el Folio JSON (`request_opera`) → **API.OFIS.FLIP** (IIS, Basic Auth) → `sat_logging.dbo.log_tramas_flip`
→ SP `spflip_*` del emisor (configurados en `sat_catalogo`, catálogos `EMISORES_FLIP_CONFIG` / `CONF_EMISOR_FLIP`, Edición Emisor > Configuración FLIP)
→ XML Requerimiento → **EnvioTramas.exe** lo sube → mySatcom (firma) → ente fiscal. SARA **no conoce «GENERIC2»**.

### Dónde se pierde un folio
- Servicio Flip caído (en Opera: «No response from Fiscal service»).
- IIS/API responde 400/500: **el folio nunca entra a log_tramas_flip**.
- Falla el SP, EnvioTramas detenido o rechazo fiscal.
- No sale el INVOICE: timeout del conector, perfil sin campos fiscales (UDF `UDFC24` en Opera on premise o keyword `ActividadEconomica` en Opera Cloud), City Ledger / AR.

### ¿Llegó un BillNo? Huecos de numeración
- `GET /api/flip/integracion/consultaTramasFiltro` (Basic Auth). **Obligatorios:** `identificacion_emisor`, `fecha_emision` (yyyy-MM-dd).
  **Opcionales:** `bill_no`, `numero_comprobante`, `fiscal_folio`, `codigo_hotel`. 400 si falta un obligatorio.
- Responde lista `[{identificacion_emisor, request_opera{document_info{hotel_code, bill_no}}, uuid, estatus}]` (estatus p. ej. «Vigente»). Vacío = OFIS nunca lo entregó.
- **[inferido]** Pidiendo el día completo de un emisor (sin bill_no) y comparando la secuencia de BillNo se detectan huecos: así lo hace Pendientes.
- Reenviar desde Opera: Cashiering > Folio History. Si llegó pero falló: mySatcom > Comprobantes emitidos > Reprocesa XML / Reprocesa INPUT / Re-Facturar.

### API.OFIS.FLIP
- En IIS, típicamente `http://localhost:9040` (Swagger en `/swagger/index.html`); Api.Integraciones en :8098.
- Endpoints: `POST /api/Flip/procesar`, `GET /api/flip/integracion/consultaTramasFiltro`. Controlador `IntegracionFlipController` (negocio en `LogicaFlip`).
- `procesar` reserva e incrementa el consecutivo; `reprocesar` reutiliza el número si el documento ya lo tiene o trae `<SecuenciaDocumento>` > 0. El manual **no documenta** cuerpo ni respuesta de procesar/reprocesar/actualizar (ofreció escalar a Desarrollo).
- URLs y credenciales: `C:\MySatcom\mySatcom.config` + `appsettings.json` de ApiV5/ApiClientV5 (o web.config). **Nunca guardarlas.**
- Puertos según el manual: ApiClientV5 en `C:\MySatcom\ApiClientV5`, HTTP **9040** (HTTPS 442, pool PoolApiClient), es la que recibe FLIP; ApiV5 HTTP 9010 (HTTPS 444, pool PoolAPI), backend interno.
  **⚠ Contraste [práctica]:** en un cliente real FLIP estaba en `ApiUrl` = :9010. Las herramientas toman el puerto del config y lo confirman con el Diagnóstico.

### Reproceso en lote (Tools UI)
- Tools UI (.NET 6) > **«Reproceso Masivo FLIP»**, casilla **«Solo Generar Trama DTO»**, lista de Id ApiClient, Reprocesar. Regenera el DTO desde log_tramas_flip **sin enviar al ente fiscal**.
- Antes, revisar con `sat_logging.dbo.splog_consultar_tramas_flip` (parámetros `@i_id, @i_id_apiclient, @i_id_comprobante, @i_id_externo, @i_numero_comprobante, @i_fecha_in, @i_estado, @i_id_emisor`; solo lee).
- **No deja elegir número nuevo**: usa el `numero_comprobante` guardado en log_tramas_flip. Para cambiarlo, hay que actualizarlo antes en la BD.
- **No tiene API, línea de comandos ni SP** para dispararlo: solo desde la interfaz.
- «Reprocesar Trama Externa FE» (Api.Integraciones): por tipo y fecha de negocio, solo para transacciones externas ya procesadas; las pendientes no aparecen.

### SP de FLIP
- 4 SP estándar por país, configurados por emisor: `spflip_<pais>_info_cliente` (receptor), `spflip_<pais>_info_comprobante_recalculado` (cabecera, totales, pagos),
  `spflip_<pais>_detalles_recalculados` (líneas), `spflip_<pais>_imp_globales` (impuestos). Prefijos `co`, `ec`, `pa`, `bo`, `cr`. Costa Rica 4.4 usa sufijo `_44`.
- Al correr los UpdateScripts de una versión, **desmarcar `sat_logging`** para no tocar las tramas.
- Timeout de `spflip_co_*_recalculado_wa`: SARA no tiene su código. CommandTimeout 30 s. Causas: bloqueos sobre log_tramas_flip (API, EnvioTramas, reprocesos simultáneos), volumen/índices,
  folios con cientos de cargos, estadísticas viejas.
- log_tramas_flip **no tiene purga oficial** (solo existe para `FiscalDB..TRANSACCION_FE` con `PurgarDatosBDD` / `TiempoRetencionBDD`). Sugiere índices en `fecha_in`, `id_emisor`, `id_comprobante` tras ver el plan; escalar al DBA.

### Buckets de Opera
- `FLIP_TRX_BY_GRP` (cargos → líneas), `FLIP_TAX_CODES` (impuestos, BucketValue `cod|%`), `FLIP_PAY_*` (pagos, `cod|condición`).
- TrxCode sin grupo → los `spflip_*` devuelven nulos y no se genera el Requerimiento (o rechazo). **[práctica]** Metrotel 5130/5131/5132; Giardini EC error 52.

### Errores de FLIP
- **«El número de identificación es inválido»:** tipo de ID que no cuadra con el largo, guiones/puntos/espacios, extranjero cargado con ID local, dígito verificador.
  Se corrige en el perfil de Opera; con el folio cerrado, corregir la identificación en la trama/BD y Reproceso Masivo FLIP.
- **Sin respuesta (preguntado dos veces):** «Json Validation Error» de GENERIC2 y el significado de cada valor de `log_tramas_flip.estado`.

### Usuario de servicios
- Basic con usuario `login&NEMONICO`. El ApiClient separa login y nemónico, verifica en sat_seguridad y sat_catalogo que pertenezca al emisor y **toma de ahí** IdEmisor, país, certificado y conexiones.
  **[práctica]** Confirmado en el lab: un usuario de otro emisor responde 200 con FiscalFolioNo «--».

---

## 4. mySatcom: API, web, estados

### Listar comprobantes por fechas (para detectar fallidos solos)
- `GET /api/integraciones/Comprobante/ConsultaComprobanteFechas?fechaDesde=dd/MM/yyyy&fechaHasta=dd/MM/yyyy` (Satcom.Api.Integracion), Basic Auth; el emisor es el del usuario autenticado.
- Sin filtro por estado: trae todo y se filtra del lado del cliente. Devuelve `DtoResponsePais.ComprobantesRecibidos[]` con `IdComprobante, Estado, NumeroComprobante, FechaEmision, HoraRecepcion, FechaAutorizacion`. 400 «Incorrect call» si la fecha está mal.
- Detalle por ids: `GET .../Comprobante/ConsultarComprobantesSenderPorId?comprobantes=id1,id2` (IdComprobante, Estatus, NumComprobante); el motivo del rechazo en `MensajeError`.

### Estados de error
`Rechazado` / `NoAutorizado` (ente fiscal), `Error` / `ErrorEstructuraXML`, `PendienteValidacionSATCOM` (config o licencia), `NoExisteDocumento`,
`ErrorEnvioAutorizador` / `ErrorConexionAutorizador` (se reintentan solos), `RecibidoMySatcom` (EstadoProceso 52, en cola).
Estados mySatcom de Simphony: Recibido → Firmado → Autorizado | Rechazado | Error.

### Reintento automático
Servicio **Satcom.Servicio.Pendientes** (appsettings `ProcesarPendientes`, `ProcesarAutorizador`, `ProcesarNotificaciones`, `ProcesarEmail`): reintenta **solo** ErrorEnvioAutorizador y ErrorConexionAutorizador.
Error, ErrorEstructuraXML, Rechazado/NoAutorizado **no** se reintentan: necesitan corrección y reproceso. El intervalo es configurable.

### Web (SiteV5)
- Número de comprobante con formato `establecimiento-punto-secuencial` con ceros (`002-004-010000027349`). El filtro de la grilla compara texto: buscar con el número completo.
- `ObtenerComrpobantes` limita los registros según el rango de fechas; `FiltrarComrpobantes` filtra lo ya traído; la grilla pagina (~20).
- `DescargarTramaDto` (por fila o Opciones Masivas > Descarga XML DTO). Cargar comprobantes (`CargarComprobanteFTP`). Reproceso masivo por Opciones Masivas (Bolivia: `ReprocesarBOGrid`).
- **Detalle Reporte** (clic en el estado): columnas Acción, Hora, Evento, Mensaje, AppName, HostName, Version, TiempoP. Eventos `Validacion_Error` (reglas previas), `AutTrib_Respuesta` (respuesta del ente), Recepción, Firma_Documento, Envio_Cola/EnvioTr, Envio_Email.
- Panamá: «Reprocesa XML» reintenta firma y envío con el DTO; «Reprocesa INPUT» reprocesa la trama original.

### Firma electrónica (.p12)
`sat_catalogo.sc_firma_emisor`: `fe_id_firma` (PK), `fe_id_emisor`, `fe_firma_binaria` (varbinary, .p12 cifrado), **`fe_fecha_expiracion`**, `fe_clave` (cifrada).
Para alertas basta leer `fe_id_emisor` y `fe_fecha_expiracion` (no leer la firma ni la clave). Se usó en Pendientes y Diagnóstico 1.8.3, verificando las columnas antes.

---

## 5. Base de datos (lo que dijo SARA y dónde no coincide)

- `log_tramas_flip`: id, id_apiclient, id_comprobante, id_externo, numero_comprobante, fecha_in, estado (smallint), trama, detalle_proceso, id_emisor.
- 27/11 dijo estado **-1 pendiente, 0 OK, 1 error**; el 01/12, preguntado de nuevo, **no supo responder**. **⚠ Sin confirmar** en producción.
- `sc_emision_documento`: dijo `ed_secuencial_actual` y que **no existen** `ed_num_siguiente` ni `ed_info_adicional`. **⚠ CORREGIDO [práctica]:** en el .bak 6.5.3 sí existen; las herramientas detectan la columna.
- Estados em/us/pu/ed: dijo 1 activo / 0 inactivo. **⚠ [práctica]** en el lab 0 = activo y `us_estado = 2` bloqueado. Leer los valores de cada servidor.
- Cifrado del mySatcom.config: dijo «utilidad de Satcom, algoritmo simétrico». **⚠ [práctica]** en el lab es el ofuscado `ClsString.OfuscarCadena` (carácter + 0/1 alternado → Base64). Soportar ambos.
- El documento «mySatcom BDD» es el diccionario de arquitectura v1.3 (21/08/2026), de alto nivel, no un DDL.
- Otras tablas: `sc_emisor`, `sc_establecimiento`, `sc_punto`; `sat_comprobante`: com_log_comprobante_xml, com_detalle_log, co_comprobante_rechazado, com_log_autorizacion, com_respuesta_autorizacion.
- Secuencial nube: `sc_emision_documento.ed_secuencial_actual` (por ed_id_emisor, ed_tipo_documento, punto/establecimiento). API local: tabla `Secuenciales.Secuencia` (RucEmisor, Tipo, Establecimiento, Punto, Rango*).
- **Costa Rica:** sí existe `fiscalDB.secuenciales`: Id, RucEmisor, Establecimiento (001), Punto (00001), EstacionesTrabajo, CodigoTipo (01 FE, 02 ND, 03 NC, 04 TE), Tipo,
  **Secuencia** (bigint, últimos 10 dígitos del consecutivo de 20), ValidarRangos, RangoInicio/FinSecuencia, RangoInicio/FinFecha. **[práctica]** Reemisión CR filtra siempre por RucEmisor = cédula del emisor.

---

## 6. Servicios, colas, logs y caché

- **EnvioTramas** (`SatcomEnvioTrama.V1.0.exe`): vigila carpetas donde las integraciones dejan el Requerimiento y lo envía (p. ej. `ProcesarArchivoSender`).
- **ServicioPendientes** (ListenerPendientes): consume colas RabbitMQ, despacha, reintenta, guarda estado; al iniciar crea las colas.
- **Satcom.Api.Integracion**: recibe de sistemas externos, homologa y manda al ApiClient.
- **mysatcom.sender**: transporte masivo de archivos y tramas (p. ej. `Prod_DtoFileTransfer`).
- **Satcom.FiscalService** (AutoImpresionBridge.exe, `C:\mysatcom\FiscalService`): conector del POS; consecutivo fiscal, CUF/CUFD de Bolivia.
- RabbitMQ: en modo asíncrono el ApiClient valida, encola y responde 200. `PrefijoAmbiente` (`Prod_`). Colas de trabajo en `ColasTrabajo`.
- Redis/Memurai (:6379): caché de configuración y locks.
- Logs: **Seq** (`http://localhost:5341/` o `UrlLogs`); BD `sat_logging.log_mysatcom`. **[práctica]** también `C:\MySatcom\Temp\<fecha>\ErroresTXTLogsAPP\`.
- FTP: `C:\MySatcom\FTP\` (`WebService_FTP_Path`), subcarpetas Opera, Micros, Recepcion, Entrada, Error, OK; lo vigila Satcom.ListenerFTP.
- **Tras cambios por SQL:** `redis-cli flushall` (o web con usuario satcom: Herramientas > Refrescar Caché), `iisreset`, reiniciar servicios afectados.
- mySatcom.config: Transaccional, PivotConsulta, TransaccionalMySatcom, ColasTrabajo, PrefijoAmbiente, Redis*, UrlLogs, ApiDominio/ApiClientUrl, UrlNotificaciones, AmbientePruebas, UsuarioAPI/ClaveAPI. Cada llave con `<Nombre>`, `<Valor>`, `<Encriptado>`.

---

## 7. Simphony

### Flujo
POS Simphony → extensión Harmony (`Oracle.Harmony.SimphonyInterface.dll`; desde 19.7.2 Utility Hub `Satcom.Extensibility.UtilityHub.dll`) al **cerrar el cheque**
→ EMC `PARSER_TEMPLATE` → XSLT «PayLoad To Requerimiento» → API local (Api Integraciones :8098 / sitio :8099, o Satcom.POS.API) o AutoImpresionBridge → mySatcom.
- Se instala en EMC (Extension Application > Insert Application Content / Import); reiniciar Simphony 2-3 veces para que el CAPS distribuya las DLL.
- Payload: CheckNumber, RVC, fecha, estab, punto, operador, MenuItem, TaxList, TenderMediaList, ServiceChargeList, prompts del cliente, ImprimirComprobante.
- Rutas: `C:\Micros\Harmonized\Documents\Requests` (CREATED/APPROVED/REJECTED) y `Responses\APPROVED`; `Resources\`: TaxMappingV2.xml, TenderMediaMapping.xml, ServiceChargeMapping.xml, Payload_To_Requerimiento.xslt, REQUERIMIENTO_TO_RESPONSE.xslt.
- Carpetas de error/no autorizados: `WebService_ErrorRequerimientosSAT_Path`, `WebService_ErrorPayloads_Path`, `WebService_NoProcessRequerimientosSAT_Path` (NoAuthorizedRequerimientosSAT).
  **[práctica]** en el PC de Julian están en `C:\MySatcom\Satcom.Api.Integracion\NoAuthorizedRequerimientosSAT` y `\NoAuthorizedPayloads`.
- Monitor `FiscalXMLSender` (`Satcom.MonitorArchivos.WinService.exe`) reintenta payloads no enviados.
- Offline: numera local en fiscalDB, imprime y guarda el XML; el Monitor/EnvioTramas reenvía.
- Anulación: VoidClosedCheck → trama tipo 04 NC. CHECKNUMBER se recicla; la unicidad es Nit+Estab+Punto+secuencial.

### Tablas
- Local: `sat_simphony` (sa_configuracion, sa_log_tramas, sa_log_procesos, Secuenciales).
- `fiscalDB.TRANSACCION_FE`: TF_NUM, TF_GUID, TF_CHECK_NUM, TF_TIPO_DOCUMENTO, TF_NUMERO_DOCUMENTO, TF_ESTABLECIMIENTO, TF_PUNTO, **TF_ESTADO (0 OK, 1 error, -1 pendiente)**,
  TF_PAYLOAD_REQUEST (payload de Harmony), TF_TRAMA_SAT (Requerimiento ya transformado, XML plano sin Base64), TF_PAYLOAD_RESPONSE, TF_NUMERO_REPROCESOS, TF_CLAVE_ACCESO…
- Nube: `sc_documentos_autorizados(_YYYY)` = índice anti-duplicados; `com_log_autorizacion` (trama + respuesta).
- Estados en el POS: PendienteManual → Procesado.

### Reenviar sin duplicar
- Utility Hub **FiscalProcessing** (solo los PendienteManual, botón Enviar); **Rebilling** consulta primero al API si ya hay un documento autorizado.
- `UPDATE TRANSACCION_FE SET TF_ESTADO = -1` → el servicio lo reintenta **conservando número, clave y montos**. No hay endpoint de reproceso en el Swagger de POS.API.
- Reenviar **TF_TRAMA_SAT** a ApiClientV5 `POST /api/integraciones/Comprobante/ProcesarArchivoSender` (Basic, usuario = emisor; cuerpo `{"TramaIn":"<Requerimiento>…","Parametros":[NombreArchivo, NumeroDocumento, Establecimiento, Punto, CHECKNUMBER, comprimido],"Canal":202,"ProcesaOnline":true}`) **no genera secuencial**.
- Reenviar el **payload** a POS.API con `GenerarSecuencialSimphony=true` **sí genera número nuevo**.
- Si ya está autorizado, mySatcom lo rechaza o devuelve el estado; si quedó en error, reintenta sobre el mismo.
- Satcom.POS.API: Swagger en `http://localhost:8098/index.html`; `POST /api/Harmony/col` o `/bo` con el payload crudo sin Basic; `GET /api/Harmony/probarconexion`; `GET /api/Harmony/updateTemplateXslt`.
- Api Integraciones (servicio Windows .NET Core) reemplaza a Satcom.POS.API; appsettings: CanalEnvio, PosEnviar, EnvioSincrono, EnviarPendientesCada, ConsultarEstadoComprobante*, UrlApiClient, UsuarioApiClient/ClaveApiClient (ofuscadas).
- Parámetros: `GenerarSecuencialSimphony`, `PosEnviar`, `POS_CANAL_ENVIO` (BRIDGE | FTP | ApiClientV5), separadores, `ApiClientUrl` (9011 o 9040).

### Rechazos típicos
Rango agotado, redondeo de totales/impuestos (XSLT: ±0.01–0.03 por impuesto por ítem), servicio local colgado (reiniciar), faltan datos del receptor, formato de FechaEmision,
mapeo faltante (TaxMappingV2 / TenderMediaMapping o Data Extensions `DE_SATCOM_*`), timeout de Harmony (pool de POS.API, `sendTimeout`/`receiveTimeout` ≥ 2 min), SQL caído.

### Por país (Simphony)
- **CO:** PAYLOAD_TO_REQ_Colombia.xslt, ParserCOL.xml, Data Extensions DE_SATCOM_Clave_Tecnica, _Resolucion, _Fecha_Resolucion, _Rango_Ini, _Rango_Fin. **[práctica]** la ClaveTecnica/Pin viaja en InformacionAdicional del requerimiento.
- **CR:** ParserCR.xml, Anexo 4.4, DE_SATCOM_TipoProducto, CodigoActividadReceptor (6), exoneraciones, DE_SATCOM_PlazoVenta.
- **EC:** ParserEC.xml, propina 10 %, DE_SATCOM_InfoAdicional.
- **BO:** FiscalService AutoImpresionBridge con `ONLINE` true (CUF en ApiClient) o false (CUF local), tabla PUNTO_EMISION (P_NUM_CONTROL, P_FECHA_CUFD, P_NUM). InComprobante en UTF-16, Canal=Servicios, CHECKNUMBER y RVC en InformacionAdicional.

---

## 8. Micros

- Según SARA, el reenvío lo hace **Satcom.FiscalService / AutoImpresionBridge**. **⚠ CORREGIDO [práctica]:** en el servidor de Julian es **MySatcomSender** (`mysatcom.sender.service.exe.config`).
- Pendientes de envío: `doc_proceso_fe = 0 AND doc_facturado = 1`. SARA no documenta el intervalo. **[práctica]** ~1 minuto.
- **[práctica]** Relanzar = `DOC_PROCESO_FE` de 1 a 0 en DBA.DOCUMENTO (Interactive SQL) y confirmar en mySatcom.

---

## 9. Bolivia (SIN / SIAT)

- El manual **no trae** catálogo de códigos del SIAT (1002, 1003, 1013, 1018, 904): valen las reglas de tickets.
- Bolivia usa solo métodos **sincrónicos**; el SIAT responde de inmediato.
- `fechaEmision` en `yyyy-MM-ddThh:mm:ss`. **No documenta** tolerancia en minutos ni zona horaria (los 3 minutos y UTC-4 son **[práctica]**).
- AutoImpresionBridge.exe.config: `TipoEmisionBO = 1`, `ModalidadBO = 1`, `ONLINE`, `URL_QR = https://siat.impuestos.gob.bo/consulta/QR?`.
- Reproceso por fiscalDB: `UPDATE TRANSACCION_FE SET TF_ESTADO = -1 WHERE TF_NUMERO_DOCUMENTO = '<n>'`; se conservan TF_CLAVE_ACCESO, TF_NUMERO_DOCUMENTO y TF_TIPO_DOCUMENTO.
- Contingencia (paquetes, eventos significativos): **no documentado**; caso masivo → Consultoría/Desarrollo. Contingencia CUF: no cambiar fecha, hora ni número.

---

## 10. Normas por país que explicó SARA (27/11)

### Colombia (DIAN, anexo 1.9)
- FAD06 CUFE mal calculado (clave técnica distinta; reprocesar con `<Cufe>` vacío); FAD05a–e número/rango; FAD09a/b y FAB08a fecha fuera de la vigencia de la resolución; ZD07 certificado vencido; ZC02–ZC05 CRL/cadena; ZE01–ZE03 firma/NIT; CAX07 impuesto ≠ base × tarifa; 90 ya procesado; CTG01 contingencia fuera de periodo.
- CUFE (SHA-384) = NumFac + FecFac + HorFac + ValFac + 01 + ValIVA + 04 + ValINC + 03 + ValICA + ValTot + NitOFE + NumAdq + ClTec + TipoAmbie. CUDE con Software-PIN.
- Al renovar la resolución, la DIAN da clave técnica nueva (si no se actualiza → FAD06).
- NC 20 / ND 30 con referencia; 22 / 32 sin referencia (exigen InvoicePeriod). Tipos de identificación 11–91; consumidor final 222222222222, tipo 13.

### Ecuador (SRI)
- Clave de acceso de 49 dígitos (fecha, tipo, RUC, ambiente, serie, secuencial, código, tipo de emisión, DV módulo 11).
- Rechazos: 35 XSD, 39 firma, 40 certificado, 43 clave ya registrada, 45 secuencial ya registrado, 46 RUC no existe, **52 diferencias aritméticas**, 56 establecimiento cerrado, **70 en procesamiento (no reenviar hasta 24 h)**, 80 estructura de la clave.
- IVA: código 2; porcentaje 0→0 %, 2→12 %, 3→14 %, 4→15 %, 5→5 %, 6 no objeto, 7 exento, 8 diferenciado turístico, 10→13 %. Propina máx. 10 %.
- Formas de pago: 01 SIN_UTILIZACION_DEL_SISTEMA_FINANCIERO_01, 15 COMPENSACION_DE_DEUDAS_15, 16 TARJETA_DE_DEBITO_16, 17 DINERO_ELECTRONICO_17, 18 TARJETA_PREPAGO_18, 19 TARJETA_DE_CREDITO_19, 20 OTROS_CON_UTILIZACION_DEL_SISTEMA_FINANCIERO_20, 21 ENDOSO_DE_TITULOS_21.
- NC = tipo 04 con sustento; la tarifa de IVA es la vigente en la fecha del documento de sustento.

### Costa Rica (Hacienda 4.4)
- Consecutivo de 20 y clave de 50 (506 + fecha + cédula a 12 + consecutivo + situación + código de seguridad).
- Rechazos: CABYS inválido (13 dígitos; `HOMOLOGACION_CABYS_CORRECTOS_CR_44`), firma XAdES-EPES / llave ATV / PIN, clave o consecutivo duplicado.
- CondicionVenta (01, 02, 03, 04, 08, 10, 99 con CondicionVentaOtros); PlazoCredito > 0 con 02/10; exoneraciones validadas contra EXONET.
- mySatcom quita RubrosTerceros en 0 y reemplaza el tipo 99.

### Panamá (DGI vía PAC)
- CUFE de 66 caracteres; dDV a 2 caracteres; TipoIdentificacion 01–04 (consumidor final 9999999999999); Ubicacion/DireccionSAT; etiquetas vacías o no UTF-8 las rechaza el PAC.

---

## 11. XML Requerimiento (estructura según SARA)

Nodos: InformacionAdicional (`<Campo id>` con Descripcion y Valor), cabecera (Codigo, TipoEmision, FechaEmision, RucEmisor, Establecimiento, Punto, NumeroDocumento, ClaveAcceso/Cufe),
ResumenComprobante, Impuestos, Pagos, Cliente, Detalles, DocumentosAsociados (obligatorio en NC/ND).
Campos de control: `Procesar` (true certifica y envía), `ReprocesoManual`, `IdRequerimiento`, `IdExterno`, `IdReqAsociado`, `TipoEmision` (01 normal; 02/04 contingencia).
**[práctica]** El orden real de los elementos que usa `in_a_dto.py` sale de DTO reales y manda sobre esta lista.

---

## 12. Lo que SARA no supo o no está documentado

- Significado de cada valor de `log_tramas_flip.estado` (01/12; el 27/11 había dicho -1/0/1).
- «Json Validation Error» de GENERIC2 (preguntado dos veces). SARA no conoce «GENERIC2».
- «SERVER50105» (Julian pidió omitirla).
- Cuerpo y respuesta de `procesar`, `reprocesar` y `actualizar`.
- Código fuente de `spflip_co_*_recalculado_wa`.
- Catálogo de códigos del SIAT de Bolivia y la tolerancia de minutos.
- Flujo de contingencia de Bolivia.
- API o CLI de Reproceso Masivo FLIP (no existe).
- Intervalo del servicio de Micros.

---

## 13. Qué se construyó gracias a SARA

- **Pendientes:** detección de huecos de BillNo con `consultaTramasFiltro`; regla de número nuevo / mismo por país; estados que se reintentan solos (espera 6 h); aviso de firma por vencer (`sc_firma_emisor`).
- **Reemisión CR:** filtro por RucEmisor en `fiscalDB.secuenciales` y la idea de `0000000000` para testing.
- **Reenvío Simphony / Simphony: reenviar o reprocesar:** reenviar TF_TRAMA_SAT o por TF_NUM sin gastar secuencial; nunca reenviar el payload.
- **Doctor y brújula:** textos de rechazos por país en `reglas_pais.json`.
- **Idea pendiente [inferido]:** usar `ConsultaComprobanteFechas` del API de mySatcom en vez del login web como fuente de Pendientes, y cruzarlo antes de reenviar.
