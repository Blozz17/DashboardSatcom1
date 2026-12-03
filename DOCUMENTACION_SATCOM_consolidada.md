# Documentación de mySatcom consolidada

Corte: 27/11/2026, noche (hora de Bogotá). Junta en un solo documento todo lo que hay en `docs_satcom\`:
- `referencia_satcom.md`, `sara_respuestas.md`, `flip_y_config.md`, `xml_requerimiento.md`, `simphony.md`, `paises\*.md` y `sara_crudo\`;
- lo del laboratorio y los tickets del ZIP de traspaso del 26/11 (`docs\referencia_mysatcom.md`, `laboratorio_local.md`, `historial_casos.md`);
- las reglas que ya usan las herramientas (`reglas_pais.json`).

No se copiaron claves ni contraseñas.

## 0. Cómo leer este documento

**Regla principal: manda producción.** El laboratorio de Julian es solo para pruebas sencillas.
- Si SARA y el lab no coinciden, ninguno de los dos se da por cierto hasta verlo en un servidor de producción.
- Mientras tanto, las herramientas **detectan** columnas, valores y puertos en vez de fijarlos.
- SARA misma advierte que puede equivocarse: lo crítico se valida en el manual oficial.

**Marcas de fuente** (se conservan las de los documentos originales):

| Marca | Significa |
|---|---|
| **(manual)** | SARA lo cita textual de un manual de Satcom |
| **(SARA)** | Lo dice SARA, sin cita literal |
| **(inferido)** | SARA lo deduce |
| **(lab)** | Probado en el laboratorio del PC de Julian (6.5.3 o Api Integraciones 2.5.1.1) |
| **(tickets)** | Visto en casos reales |
| **(producción)** | Visto en un servidor o config de un cliente real |
| **(Julian)** | Lo confirmó Julian por experiencia |

SARA se consultó el 27/11/2026 en https://sara.satcomla.com. Las fuentes que cita están al final (sección 15).

---

## 1. Arquitectura y flujo Opera → mySatcom (FLIP)

1. Opera (Cloud u on premise V5) liquida el folio y lo manda a **OFIS/FLIP**, que lo convierte en Folio JSON y lo envía por HTTP a `API.OFIS.FLIP`. (manual)
2. La trama queda en **`sat_logging.dbo.log_tramas_flip`**: el JSON `request_opera` con document_info (hotel_code, bill_no), huésped, reserva y transacciones, en Base64 + GZip. (manual + lab)
3. Los SP del emisor (`spflip_<pais>_*`) leen el JSON y arman el **XML Requerimiento**. (manual)
4. **EnvioTramas** (`SatcomEnvioTrama.V1.0.exe`) lo manda a mySatcom, que arma el XML del ente, firma, envía y notifica. (SARA)
5. **ToolsUI** también reprocesa: "Reproceso Masivo FLIP" o "Reprocesar Trama Externa FE". (SARA)

Dónde mirar si un folio no cuadra: el RX (JSON) con el Extractor RX y el comparador de buckets, después el SP del emisor y por último el Requerimiento con el Doctor de tramas. (tickets)

### 1.1 Stored procedures de FLIP (SARA)

- **`splog_consultar_tramas_flip`** (sat_logging): consulta `log_tramas_flip` y la usa `consultaTramasFiltro`. Parámetros: `@i_id, @i_id_apiclient, @i_id_comprobante, @i_id_externo, @i_numero_comprobante, @i_fecha_in, @i_estado, @i_id_emisor`.
- **Cuatro SP por país** configurados por emisor (Edición Emisor > Configuración FLIP; catálogos `CONF_EMISOR_FLIP` y `EMISORES_FLIP_CONFIG`):

| SP | Qué arma |
|---|---|
| `spflip_<pais>_info_cliente` | Receptor: razón social, identificación y tipo, dirección, teléfono, actividad |
| `spflip_<pais>_info_comprobante_recalculado` | Cabecera, cuenta o habitación, condición de venta, totales, formas de pago |
| `spflip_<pais>_detalles_recalculados` | Líneas de cargos, cantidades, precios, descuentos e impuesto por línea |
| `spflip_<pais>_imp_globales` | Liquidación y redondeo de impuestos (IVA, consumo, servicio, tasa turística) |

- **Prefijos:** `spflip_co_*`, `spflip_ec_*`, `spflip_pa_*`, `spflip_bo_*`. Costa Rica 4.4 usa el sufijo `_44` (`spflip_cr_info_cliente_44`...).
- **Scripts de actualización:** vienen en el paquete de la versión (`Scripts_V6.5.0`, `UpdateScripts\Scripts\Instalacion`). **Al correr UpdateScripts hay que desmarcar `sat_logging`** para no tocar las tramas. (SARA + manual)
- **`spct_crear_punto`:** en el portal 6.5.3, crear un punto falla («Failed to convert parameter value from a Byte[] to a String», por `@i_pu_logo1/2/3` duplicados). Se crea con `EXEC spct_crear_punto` pasando los logos en NULL. (lab)
- **Arreglos de SP en el lab:**
  - `spflip_co_info_cliente`: `tax1no` revienta con un pasaporte alfanumérico. Se cambió a `nameid`.
  - `spflip_valida_info_comprobante`: `isnull(tax2no, tax1no)` toma el `""` de Opera. Se cambió a `isnull(nullif(ltrim(rtrim(tax2no)),''), tax1no)`.
  - Llevarlos a producción si aplica. (lab)

### 1.2 Buckets de Opera

| Bucket | Qué agrupa | BucketValue |
|---|---|---|
| `FLIP_TRX_BY_GRP` | Cargos e ingresos: cómo se agrupan en líneas de detalle | grupo (`GROUP_nn`) |
| `FLIP_TAX_CODES` | Impuestos y cargos por servicio: separa base e impuesto | `cod|%` |
| `FLIP_PAY_*` | Medios de pago → código fiscal del país | `cod|condición` |

- **TrxCode sin grupo:** el folio descuadra, los `spflip_*` devuelven nulos y no se genera el Requerimiento; si llegara a enviarse, lo rechazan. (SARA + tickets: Metrotel, 5130/5131/5132 → GROUP_20)
- **Forma de pago 99 "Otros":** `Pago/Descripcion` toma la descripción del bucket de pago. (SARA)
- **Actividad económica del receptor en Costa Rica:** UDF `UDFC24` en Opera on premise o keyword `ActividadEconomica` en Opera Cloud. (SARA)
- **Opera Cloud:** cuando FolioType viene "1", el tipo de documento sale de QueueName. (tickets, Extractor RX)

---

## 2. Sitios, APIs y puertos

| Pieza | Puerto | Qué es | Fuente |
|---|---|---|---|
| **ApiClientV5** (`C:\MySatcom\ApiClientV5`, pool PoolApiClient) | HTTP **9040** / HTTPS 442 | API expuesta a clientes e integraciones. Aquí vive **FLIP** según el manual. Swagger en `/swagger/index.html` (V6.5.3) | (manual) + (lab) |
| **ApiV5** (`C:\MySatcom\ApiV5`, pool PoolAPI) | HTTP 9010 / HTTPS 444 | Backend transaccional general. Según el manual **no** recibe FLIP | (manual) |
| SiteV5 (portal web) | 9020 en el lab | Web de mySatcom (`/Ingreso/<EMISOR>`) | (lab) |
| BridgeV5 | — | Bridge WCF (`servicios.mysatcomla.com/produccion/WcfBridge.svc`; sandbox en 9012) | (SARA) |
| Seq | **5341** (a veces 5821) | Logs estructurados (`UrlLogs`) | (SARA) |
| Redis / Memurai | 6379 | Caché de emisores, catálogos y parámetros, y locks | (SARA) + (lab) |
| RabbitMQ | 5672 | Colas en modo asíncrono | (lab) |
| Satcom.POS.API (Simphony) | 8099 (manual); 8098 API y 8099 sitio (SARA) | Recibe payloads de Harmony | (manual)/(SARA) |
| **Api Integraciones** (Satcom.Api.Integracion) | **8098 API / 8099 sitio**, cambiables en el instalador | Reemplazo de POS.API, servicio .NET Core | (Julian) + (lab) |
| Testing de Satcom | https://testing.mysatcomla.com/ y https://webapi-testing.mysatcomla.com/ | Portal y API de pruebas | (lab) |

**Contraste del puerto de FLIP:**
- **Manual:** 9040 (ApiClientV5).
- **Producción:** un cliente "clásico" (Version 5, sin Rabbit, Redis, Seq ni ApiClientUrl) tenía **FLIP en `ApiUrl` = http://localhost:9010/**. Julian ve 9010 en clientes.
- **Lab:** 9040. El ApiV5 se movió a 9011 porque Logitech G HUB ocupa el 9010.
- **Qué hacer:** no fijar el puerto. Leerlo del config del servidor y confirmarlo con el paso "APIs (Swagger)" del Diagnóstico: `Get-WebBinding` + probar la ruta; 405 = existe y acepta POST, 404 = no está ahí. (producción + lab)

### 2.1 Rutas de FLIP (ApiClientV5)

- `POST /api/flip/integracion/procesar`: recibe el JSON del folio. **Consume secuencial.** (SARA + tickets)
- `POST /api/flip/integracion/reprocesar`: **con el IdRequerimiento existente conserva el número.** Así se autorizó FE116984 en Metrotel. (tickets)
- `POST /api/flip/integracion/actualizar`. (manual: existe)
- El manual **no** documenta cuerpo ni respuesta de las tres. SARA ofrece escalar a Desarrollo. (SARA)
- `GET /api/flip/integracion/consultaTramasFiltro?identificacion_emisor=&fecha_emision=yyyy-MM-dd[&bill_no&numero_comprobante&fiscal_folio&codigo_hotel]` → `DtoTramaFlipResponse[]` (identificacion_emisor, `request_opera.document_info.{hotel_code,bill_no}`, uuid, estatus). Es la única ruta de FLIP con especificación formal. (manual)
  - En Metrotel (9040) el Swagger solo traía procesar, reprocesar y actualizar. (producción)
- Controlador: `IntegracionFlipController`, con la lógica en `LogicaFlip`. (SARA)
- **Un HTTP 200 sin número fiscal** (FiscalFolioNo "--") es un error: pasa cuando el usuario es de otro emisor. (lab)

### 2.2 API Satcom.Client (consultas)

Basic `base64(usuario:clave)`. (manual)
- `ConsultarComprobantesSenderPorId?comprobantes=ID1,ID2` → arreglo de DtoComprobante.
- `ConsultaComprobanteFechas?fechaDesde=dd/MM/yyyy&fechaHasta=dd/MM/yyyy`.
- `ConsultarArchivoAutorizado` / `ConsultarPDFAutorizado ?IdComprobante=` → Base64 + NombreArchivo (puede ser ZIP). **Un 200 OK no garantiza que venga el archivo.** Los errores vienen como 400 "Incorrect call".

### 2.3 Rutas de Simphony en ApiClientV5 (lab, Swagger 27/11)

`POST /api/integraciones/Comprobante/ProcesarArchivoSender` (Basic). El cuerpo es `DtoComprobanteSender` { `tramaIn`, `parametros` [ {`key`,`value`} ], `idEmisor`, `canal` (EnumCanal; 202 es válido), `idComprobante`, `procesaOnline` }. En el mismo Swagger están también `ProcesarArchivo` (multipart), `ProcesarSinComprimir` y `ProcesarComprobanteTramaBody`.

---

## 3. Usuarios del API y ofuscación

- **Autenticación de FLIP:** Basic con `UsuarioAPI` / `ClaveAPI` **ofuscados, tal cual vienen del config**.
  - En claro da 401, porque el API los desofusca antes de validar (`LogicaUsuarios.ValidarCredencialesBasicAuth`). (lab, código del API + envío real)
  - El Reprocesador 2.9 ya manda las credenciales ofuscadas.
- **Usuario de servicios:**
  - Formato `login&NEMONICO` del emisor que factura, por ejemplo `usr_servicio&HOTELCR`.
  - En `sat_seguridad.se_usuario` tiene `us_tipo_usuario = 5` (Servicios) y `us_estado = 0`.
  - Su clave guardada es la misma cadena ofuscada. La que genera el portal es la identificación del usuario, ofuscada. (lab)
- **El emisor sale del usuario, no del JSON:**
  - El ApiClient separa login y nemónico, verifica en sat_seguridad y sat_catalogo que el usuario pertenezca a ese emisor y toma de ahí IdEmisor, país, catálogos, certificado y conexiones. (SARA + lab)
  - Por eso ningún sistema externo puede facturar a nombre de otro emisor cambiando el id del JSON. (SARA)
  - Un usuario de otro emisor responde 200 con FiscalFolioNo "--". Un usuario del emisor ADMIN da NullReference en `ObtenerRequerimiento`. (lab)
- **Ojo en el portal:** el formulario de usuarios trae el campo Emisor en ADMIN por defecto, aunque arriba esté seleccionado otro. (lab)
- **Ofuscado `ClsString.OfuscarCadena`** (se usa en contraseñas de `se_usuario.us_password` y en credenciales del config):
  - A cada carácter le sigue un 0 o un 1 alternado, y el resultado va en Base64.
  - No es un hash: el API desofusca el valor guardado y lo compara con lo que se escribe. (lab)
  - **Contraste:** SARA dice que el config se cifra con "la utilidad de Satcom (algoritmo simétrico)" y `<Encriptado>true</Encriptado>`. Falta confirmarlo con un config de producción; las herramientas soportan los dos. (SARA contra lab)
- **Otros:** `satcom&ADMIN` es la credencial interna de los conectores. En Metrotel, las credenciales del config (ni tal cual ni desofuscadas) **no** pasaron el Basic de FLIP en 9040, y el appsettings del ApiClientV5 no trae usuarios (Cod_Aplicacion 3). (producción, 25/11)
- **Usuarios bloqueados:** los usuarios del .bak vienen bloqueados por inactividad (más de 90 días; `us_estado = 2`). Para habilitarlos: `us_estado = 0`, `us_fecha_ultimo_login = GETDATE()` y contraseña nueva ofuscada. (lab)
- **Mensaje engañoso:** el portal siempre dice "usuario o contraseña incorrectos". La causa real está en `LogError_*` (sección 5.4). (lab)

---

## 4. mySatcom.config

Desde la v5 todo está centralizado aquí. Cada llave es `<myKey>` con `<Nombre>`, `<Valor>` y `<Encriptado>`. (SARA + manual)

| Llave | Qué es |
|---|---|
| Transaccional, PivotConsulta, TransaccionalMySatcom | Conexiones: BD principal (sat_catalogo), lectura / réplica y transaccional central (FLIP). Mismo servidor y usuario en las tres |
| MqService, RabbitServer, RabbitPort (5672), RabbitUser, RabbitPassword | Rabbit. El usuario guest solo sirve con Rabbit local |
| ColasTrabajo | Hilos por cola, p. ej. `DtoDetalleLog:10,sat_mail_comprobantes:5,DtoComprobante:2,DtoComprobanteSender:1,DtoComprobanteApiLocal:1,sat_proceso_cliente_local:1` (separador `,` o `|`) |
| PrefijoAmbiente | Prefijo de las colas (`Prod_`) |
| RedisServer, RedisPort (6379), RedisPassword, RedisSSL, TimeOutSQL | Caché |
| UrlLogs | Seq (`http://localhost:5341/`) |
| ApiDominio, ApiUrl, ApiNominaUrl, ApiClientUrl, UrlNotificaciones | URLs de los servicios, del ApiClient y del webhook de autorización o rechazo |
| AmbientePruebas | true = sandbox, false = producción |
| UsuarioAPI / ClaveAPI | Credenciales del ApiClient o Bridge del emisor (ofuscadas, ver sección 3) |
| PosEnviar, POS_CANAL_ENVIO, GenerarSecuencialSimphony, UsuarioAutoFacturador, PaisAutoFacturador, ReintentosNC | Parámetros del POS |

**Actualización:** se reemplazan ApiClientV5, ApiV5, BridgeV5, ServicioPendientes y SiteV5, y se revisan en cada appsettings.json `UrlLogs` y Redis contra el respaldo. (manual)

---

## 5. Servicios, colas, caché, logs, FTP y herramientas de Satcom

### 5.1 Servicios (SARA)

| Servicio | Qué hace |
|---|---|
| **EnvioTramas** (`SatcomEnvioTrama.V1.0.exe`) | Vigila las carpetas donde las integraciones dejan el Requerimiento y lo envía (p. ej. `ProcesarArchivoSender`) |
| **ServicioPendientes** (ListenerPendientes) | Consume las colas de Rabbit, despacha al ente, reintenta y guarda estado y XML. **Crea las colas al iniciar** |
| **Satcom.Api.Integracion** (ApiIntegracionService) | Recibe de sistemas externos (POS Restaunsa, OFIS/FLIP, PMS, Simphony), homologa y envía al ApiClient |
| **mysatcom.sender** | Transporte masivo de archivos y tramas (p. ej. `Prod_DtoFileTransfer`) |
| **Satcom.FiscalService** (AutoImpresionBridge.exe, `C:\mysatcom\FiscalService` o D:) | Conector del punto de venta. Controla el consecutivo fiscal y los parámetros (CUF/CUFD en Bolivia) |
| **Satcom.ListenerFTP** | Vigila el FTP y mueve los archivos a OK o Error |

- Los nombres de los servicios cambian por cliente (mysatcom.sender, mySatcom.Envio.Tramas, Satcom.Api.Integracion...). (tickets)
- En el lab, el Servicio Pendientes necesita `spco_consulta_comprobantes_sinc_externa_reproceso`, que crea `Scripts_V6.5.0\scriptSyncExterna.sql`. (lab)

### 5.2 Colas y caché

- **Modo asíncrono:** el ApiClient valida, encola y responde 200 con el id. Después ServicioPendientes consume.
- **Nombres de colas:** `PrefijoAmbiente` + nombre, p. ej. `Prod_DtoFileTransfer` y `Prod_DtoDetalleLog`. (SARA)
- **Duplicados:** en el lab se quitó una cola duplicada, `Prod_DtoLicencia`. (lab)
- **Sin Redis el portal no funciona:** no encuentra los emisores y el login sale en blanco, sin errores. (lab)
- **Después de cambios por SQL** (emisores, puntos, secuenciales, usuarios):
  - `redis-cli flushall` (o `memurai-cli FLUSHALL`), o en la web con el usuario satcom: Herramientas > Refrescar Caché.
  - Luego `iisreset` (ApiClientV5, ApiV5, SiteV5, BridgeV5) y reiniciar los servicios afectados. (SARA)
  - **Hacen falta los dos pasos,** porque los API tienen además una caché en memoria que FLUSHALL no limpia. (lab)

### 5.3 FTP

- **Ruta:** `C:\MySatcom\FTP\` (`WebService_FTP_Path`), con subcarpetas Opera, Micros, Recepcion, Entrada, Error y OK. Lo vigila Satcom.ListenerFTP. (SARA)
- **SFTP** (SIAT, conciliación): /Entradas, /Salidas, /Respaldo. (SARA)
- **En la práctica:** el FTP puede estar en C: o D:, con archivos sueltos o por día. Los de Opera se nombran por IdRequerimiento. (tickets)

### 5.4 Logs

- **Seq:** `UrlLogs`, `:5341`.
- **BD:** `sat_logging.log_mysatcom` y `log_tramas_flip`, y en `sat_comprobante` las tablas `com_detalle_log` y `com_log_comprobante_xml`. (SARA)
- **Archivo:** `C:\MySatcom\Temp\<aaaammdd>\ErroresTXTLogsAPP\LogError_<App>V6.5.3.txt` (Api, Client, SITE, Servicio.Pendientes). **Ahí sale la causa verdadera.** (lab)

### 5.5 ToolsUI y reprocesos de Satcom (SARA)

- **ToolsUI (.NET 6), Reproceso Masivo FLIP + "Solo Generar Trama DTO" + Id ApiClient:** regenera el DTO desde `log_tramas_flip` (vía `splog_consultar_tramas_flip`) después de corregir mapeos o maestros. **No envía al ente.**
- **Reprocesar Trama Externa FE** (herramientas de Api.Integraciones): por tipo y fecha de negocio, solo para transacciones externas ya procesadas en FE. Las pendientes no aparecen.
- **Reprocesos Masivos en la web:** Herramientas > Reprocesos Masivos o Comprobantes Emitidos ("Reprocesa XML" / "Reprocesa INPUT").

### 5.6 Web de mySatcom: Comprobantes emitidos (SARA)

- **Número del comprobante:** formato `establecimiento-punto-secuencial` con ceros (`002-004-010000027349`).
  - El filtro de la grilla compara texto, así que con el número corto (27349) puede no encontrarlo. Hay que usar el número completo. (SARA + Julian)
- **Consulta y filtros:**
  - `ObtenerComrpobantes` **limita los registros por rango de fechas**. `FiltrarComrpobantes` filtra lo ya traído.
  - La grilla pagina, normalmente de a 20.
- **Descarga y carga:**
  - `DescargarTramaDto` baja el `<Requerimiento>` canónico.
  - `CargarComprobanteFTP` (Cargar comprobantes) deja los XML en el repositorio del emisor para que se vuelvan a validar y timbrar.
- **Reproceso masivo:** marcar filas > Opciones Masivas. En Bolivia (ReprocesarBOGrid), "enviar información adicional" refresca metadatos y leyendas.
- **Detalle Reporte** (clic en el ícono de estado):
  - Columnas: Acción, Hora, Evento, Mensaje, AppName, HostName, Version, TiempoP.
  - Eventos:
    - `Validacion_Error`: reglas previas (XSD, tipos, montos).
    - `AutTrib_Respuesta`: respuesta del ente, con el código y el texto del rechazo.
    - Los demás: Recepción, Firma_Documento, Envio_Cola/EnvioTr y Envio_Email.
  - El texto real del error está en DetalleEventoTexto, no en «Consulte el detalle->». (tickets, Reproceso web 2.3)
- Todas las webs (testing, www5, colombia, Bolivia) son la misma aplicación. (tickets)

---

## 6. Bases de datos

### 6.1 Qué hay en cada base

| Base | Contenido |
|---|---|
| **sat_catalogo** | Emisores (`sc_emisor`), establecimientos (`sc_establecimiento`), puntos (`sc_punto`), secuenciales (`sc_emision_documento`), firmas (.p12 cifrado en `sc_firma_emisor`) |
| **sat_comprobante** (+ `_his*`) | `com_log_comprobante_xml` (payload, DTO y XML final), `com_detalle_log` (eventos), `co_comprobante_rechazado` (rechazos), `com_log_autorizacion` / `com_respuesta_autorizacion` (autorización y sello), auxiliares por país |
| **sat_logging** | `log_tramas_flip` (id, id_apiclient, id_comprobante, id_externo, numero_comprobante, fecha_in, estado, trama, detalle_proceso, id_emisor), `log_mysatcom`. **No se toca en las actualizaciones** |
| **sat_seguridad** | Usuarios (`se_usuario`) |
| **fiscalDB** (local, en el CAPS o la propiedad) | POS / Simphony: `TRANSACCION_FE`, `CHECK_FE`, `PARAMETROS_ESTABLECIMIENTO_PUNTO`, `PUNTO_EMISION`, `SECUENCIALES` (Api Integraciones). Ver sección 9.6 |

- `id_apiclient` de log_tramas_flip es distinto en cada fila: no identifica al cliente. (tickets)
- El documento de BD de Satcom es el **diccionario de arquitectura v1.3 (21/08/2026)**. Es de alto nivel y no es un DDL. (SARA)

### 6.2 Leer la trama de log_tramas_flip en T-SQL (lab + tickets)

```sql
-- SQL 2016+, compatibilidad 130
CAST('' AS XML).value('xs:base64Binary(sql:column("l.trama"))','varbinary(max)')   -- Base64 -> binario
DECOMPRESS(SUBSTRING(b, 5, 2147483647))                                            -- GZip (salta 4 bytes)
CAST(... AS varchar(max))  ->  OPENJSON(j, '$.FolioInfo.RevenueBucketInfo')
```

Sirve para buscar folios por hotel, TrxCode o bucket sin herramientas.

### 6.3 Donde SARA no coincide con el lab (por confirmar en producción)

| Tema | SARA / manual | Lab 6.5.3 y otras instalaciones | Qué hacer |
|---|---|---|---|
| Secuencial | `ed_secuencial_actual` (último usado); dice que `ed_num_siguiente` y `ed_info_adicional` no existen | `ed_num_siguiente` (el próximo) + `ed_id_establecimiento`, `ed_id_punto`, `ed_info_adicional` (DtoInfoAdicionalSecuenciales: Prefijo, Resolucion, SecuenciaInicio/Fin, FechaFin) | Detectar la columna (`*num_siguiente*` o `*secuencial*`; si es "actual", siguiente = actual + 1) |
| Llave del secuencial | emisor + tipo | emisor + establecimiento + punto + tipo (`AsignarSecuencia`) | Detectar |
| Estados em/us/pu/ed | 1 activo, 0 inactivo | **0 activo**, `us_estado = 2` bloqueado | Leer los valores de cada servidor |
| `log_tramas_flip.estado` | -1 pendiente, 0 OK, 1 error | Sin confirmar (la carga del lab quedó en NULL) | Paso A de `sql\4_estado_real.sql` antes del B |
| sc_emisor | em_ruc, em_nombre_comercial | em_identificacion_principal, em_nemonico, em_nombre | No fijar nombres |
| Cifrado del config | Utilidad de Satcom, algoritmo simétrico | Ofuscado `OfuscarCadena` | Soportar ambos |

### 6.4 Datos útiles del lab

- **Punto:** su código tiene que ser el `TerminalID` de la trama (p. ej. `FE`), no uno numérico. (lab)
- **Leer el código de un SP desde PowerShell:**
  ```
  sqlcmd -S <instancia> -E -C -d <bd> -y 0 -Q "SET NOCOUNT ON; SELECT OBJECT_DEFINITION(OBJECT_ID('dbo.<sp>'))" -o <archivo>.sql
  ```
  El `-C` va porque el driver ODBC 18 no confía en el certificado local. (lab)

---

## 7. XML Requerimiento

Fuente: SARA, con la Definición del Formato XML. **El orden real de los elementos lo dan los DTO reales** (`ORDEN_DTO` de `in_a_dto.py`) y manda sobre esta lista.

**Nodos dentro de `<Requerimiento>`:**
1. `<InformacionAdicional>`: `<Campo id>` con `<Descripcion>` y `<Valor>`.
2. Cabecera: `<Codigo>` (tipo), `<TipoEmision>`, `<FechaEmision>` (yyyy-MM-ddThh:mm:ss), `<RucEmisor>`, `<Establecimiento>`, `<Punto>`, `<NumeroDocumento>`, `<ClaveAcceso>` / `<Cufe>`.
3. `<ResumenComprobante>`: moneda ISO 4217, tipo de cambio, totales y `<TotalComprobante>`.
4. `<Impuestos>`: `<Impuesto>` con `<CodigoImpuesto>`, `<CodigoPorcentaje>`, `<Porcentaje>`, `<BaseImponible>`, `<Valor>`.
5. `<Pagos>`: `<Pago>` con `<CodigoFormaPago>`, `<Total>`, `<Plazo>`, `<UnidadTiempo>` (`<PlazosPago>` si es crédito).
6. `<Cliente>`: RazonSocial, TipoIdentificacion, NumeroIdentificacion, Direccion, email, Telefono, DigitoVerificador, Ubicacion.
7. `<Detalles>`: `<Detalle id>` con Cantidad, Descuento, SubTotal, Producto, `<Impuestos>` e `<InformacionAdicional>` por línea.
8. `<DocumentosAsociados>`: obligatorio en NC y ND (`<Documento>` con Codigo, NumeroDocumento, Cufe, FechaEmision, Motivos).
9. Según el caso: Retenciones, Descuentos globales, DetalleExportacion, Transporte.

**Nodos por país:**
- **Panamá:** NaturalezaOperacion, TipoOperacion, DestinoOperacion, TipoEnvio, DigitoVerificador, Ubicacion/DireccionSAT, TotalITBMS, TotalISC.
- **Colombia:** MedioPagos, TotalDetraccion, TasaCambioPrincipal/Alternativa, prefijos de la resolución.
- **Costa Rica:** CodigoAuxiliar (CABYS), RubrosTerceros, OtrosCargos, TotalIVADevuelto, TotalServGravados / TotalMercanciasGravadas, Exoneracion.
- **Ecuador:** Propina, TotalRubrosTerceros, DetallesReembolso, Transporte.

**Campos de control:**

| Campo | Significado |
|---|---|
| `Procesar` | true = certifica y transmite de inmediato; false = queda registrado sin envío |
| `ReprocesoManual` | Marca un reintento manual |
| `IdRequerimiento` | Id de mySatcom para seguir el documento |
| `IdExterno` | Id del sistema de origen (folio, transacción) |
| `IdReqAsociado` | IdRequerimiento de la factura que referencia una NC o ND |
| `TipoEmision` | 01 normal; 02/04 contingencia (con justificación en TipoEnvio) |

**Reconocer una trama de Simphony:** trae Canal = Servicios y CHECKNUMBER / RVC en InformacionAdicional. (tickets)

### 7.1 Reglas aritméticas (Doctor de tramas, todos los países; tickets + manual)

- **Línea:** SubTotal = Cantidad × ValorUnitario − Descuento. Impuesto = BaseImponible × Porcentaje / 100.
- **Cabecera:** cada tributo y tarifa (CodigoImpuesto + Porcentaje) = suma de las líneas con ese código.
- **TotalDescuentos** = descuentos de línea + DescuentoAdicional.
- **Total** = venta neta + impuestos + otros cargos (propina, rubros terceros, TotalOtrosCargos) − descuento adicional. En **Bolivia el IVA va incluido** en el precio.
- **Pagos:** la suma de `Pago/Total` = TotalComprobante. Con **más de $5 de diferencia**, mySatcom rechaza; con menos, avisa.
- **Tolerancia:** 0.01 por valor y 0.005 por línea. En Colombia, un descuadre menor a 1 peso es AVISO (redondeo).

---

## 8. Países: reglas y códigos de rechazo

Las reglas editables de las herramientas están en `reglas_pais.json` (sección `reglas` y catálogo `mensajes` con patrón, causa, acción, corrección y `no_reenviar`).

### 8.1 Colombia (DIAN, Anexo Técnico 1.9)

**Rechazos** (SARA, con el Anexo 1.9):

| Código | Significado | Corrección |
|---|---|---|
| FAD06 | CUFE mal calculado (SHA-384 no coincide) | Clave técnica del emisor = la de la DIAN para ese prefijo; al reprocesar, **`<Cufe>` vacío** |
| FAD05a | Número con caracteres no permitidos | Revisar el consecutivo del POS |
| FAD05b/c/d/e | Número menor que el inicio, mayor que el fin (agotado = c), fuera del rango o inexistente | Revisar el consecutivo o actualizar la resolución |
| FAD09a/b, FAB08a | Fecha fuera de la vigencia de la resolución | Actualizar la vigencia en mySatcom después de renovar |
| ZD07 | Certificado de firma vencido | Renovar .pfx/.p12 (GSE, Certicámara) y cargarlo en el emisor |
| ZC02–ZC05 | CRL inaccesible, certificado revocado, cadena inválida | Verificar con la certificadora; importar con la cadena intermedia |
| ZE01 / ZE02 | Firma no XAdES-EPES / valor de firma inválido | Revisar el archivo y la clave privada |
| ZE03 | NIT del emisor ≠ titular del certificado | Igualar el NIT del emisor |
| CAX07 | Impuesto ≠ base × tarifa / 100 (también en nominales: bolsas, IBUA, ICUI) | Corregir cálculo y redondeo por línea en el origen. Frecuente en NC |
| 90 | Documento ya procesado | Si está autorizado, sincronizar el estado; si fue duplicado, nuevo consecutivo |
| CTG01 | Contingencia fuera de un periodo decretado | Enviar como factura estándar (operación 10 / tipo 01) |
| FAJ26 / FAB02 | Forma de pago no válida o información tributaria del detalle incompleta | En Simphony suele ser un mapeo faltante (sección 9.5) (`reglas_pais.json`) |
| CAS01b, CBF04 | Vistos en NC (tickets) | — |

- **CUFE** = SHA-384 de NumFac + FecFac + HorFac + ValFac + 01 + ValIVA + 04 + ValINC + 03 + ValICA + ValTot + NitOFE + NumAdq + **ClTec** + TipoAmbie, concatenados sin separador. (SARA)
  - NumFac = prefijo + número.
  - HorFac `HH:mm:ss-05:00`.
  - Valores con 2 decimales y sin miles.
  - NIT sin DV.
  - TipoAmbie: 1 producción, 2 pruebas.
- **CUDE** (NC, ND, contingencia): lo mismo, con **Software-PIN** en vez de ClTec. (SARA)
- **Resoluciones:** número, prefijo (1 a 4 alfanuméricos), rango, vigencia y **clave técnica**. Al renovar, la DIAN da una clave técnica nueva; si no se actualiza, sale FAD06. (SARA)
- **NC y ND** (SARA):
  - Tipos: 20 NC y 30 ND referencian factura; 22 y 32 van sin referencia y exigen `InvoicePeriod`.
  - Referencia en `<DocumentosAsociados>`: `<Codigo>01</Codigo>`, número, Cufe y fecha original.
  - Concepto de NC: 1 devolución parcial, 2 anulación (no con tipo 22), 3 rebaja, 4 ajuste de precio, 5 pronto pago, 6 volumen.
  - Concepto de ND: 1 intereses, 2 gastos, 3 cambio de valor, 4 otros.
- **TipoIdentificacion:** 11 RC · 12 TI · 13 cédula · 21 TE · 22 CE · 31 NIT (DV en schemeID) · 41 pasaporte · 42 doc. extranjero · 47 PEP · 48 PPT · 50 NIT de otro país · 91 NUIP. **Consumidor final:** 222222222222, tipo 13, sin DV, "Consumidor Final". (SARA)
- **Práctica** (tickets, reglas `co_prefijo` y `co_rango`):
  - Cufe vacío y FechaEmisionPais fija.
  - Prefijo y resolución vigentes; en Opera el prefijo viaja en el punto (TerminalID).
  - TipoIdentificacion 13/22/31/41.
  - Revisar redondeos de las NC.

### 8.2 Ecuador (SRI)

- **Clave de acceso (49 dígitos):** fecha ddmmaaaa (8) + tipo (2: 01 factura, 04 NC, 05 ND, 06 guía, 07 retención) + RUC (13) + ambiente (1: 1 pruebas, 2 producción) + serie (6) + secuencial (9) + código numérico (8) + tipo de emisión (1) + DV módulo 11 (1). (SARA)
  - Un rechazado o devuelto se reenvía **con la misma clave y el mismo secuencial**, salvo impedimento tributario.
  - En mySatcom v6 el cambio manual de la clave está deshabilitado para Ecuador. (SARA)

**Rechazos** (SARA):

| Código | Significado | Corrección |
|---|---|---|
| 35 | No pasa el XSD | Validar la estructura |
| 39 | Firma inválida | Revisar .p12, contraseña y vigencia |
| 40 | Certificado no X.509 | Volver a cargar el .p12 |
| 43 | Clave de acceso ya registrada | Consultar en el SRI; si está autorizado, sincronizar |
| 45 | Secuencial ya registrado para ese establecimiento y punto | Usar el siguiente no usado |
| 46 | RUC no existe | Validar en el catastro |
| 52 | Diferencias aritméticas | Recalcular para que cuadren totalSinImpuestos e importeTotal |
| 56 | Establecimiento cerrado en el RUC | Actualizar el RUC o emitir desde uno activo |
| 70 | Clave en procesamiento | **No reenviar** hasta la respuesta definitiva (hasta 24 h) |
| 80 | Estructura de clave inválida | Reprocesar sin ClaveAcceso para que mySatcom la regenere |

- **Impuestos** (SARA):
  - Código: 2 IVA, 3 ICE, 5 IRBPNR.
  - % de IVA: 0 → 0 %, 2 → 12 %, 3 → 14 %, **4 → 15 %**, **5 → 5 %**, 6 no objeto, 7 exento, 8 diferenciado turístico, 10 → 13 %.
  - `MontoTotalSujetoIva` = base gravada; sin desglose va `xsi:nil="true"`.
  - Propina: máximo 10 %.
  - Importe total = Subtotal + ICE + IRBPNR + IVA + Propina − Descuento.
- **Formas de pago** (`FormaPagoEcuador`): 01 SIN_UTILIZACION_DEL_SISTEMA_FINANCIERO_01 · 15 COMPENSACION_DE_DEUDAS_15 · 16 TARJETA_DE_DEBITO_16 · 17 DINERO_ELECTRONICO_17 · 18 TARJETA_PREPAGO_18 · 19 TARJETA_DE_CREDITO_19 · 20 OTROS_CON_UTILIZACION_DEL_SISTEMA_FINANCIERO_20 · 21 ENDOSO_DE_TITULOS_21. (SARA, Formas de Pago)
  - Las de otros países son opcionales. Si la plantilla las exige para contado: CR Efectivo, PE Efectivo, CO Contado, AR Contado.
- **NC** (SARA + tickets):
  - Tipo 04, con sustento (codDocModificado, numDocModificado, fechaEmisionDocSustento) y motivo.
  - En la trama va `DocumentosAsociados/Documento` con `<Codigo>01</Codigo>` antes del número original.
  - La tarifa de IVA es la vigente en la fecha del sustento.
- **TipoIdentificacion:** 04 RUC, 05 Cédula, 06 Pasaporte, 07 Consumidor final, 08 Exterior, 09 Placa. (tickets)
- **Práctica** (tickets):
  - `Procesar=true`; con false sale "ErrorConsultaAutorizador".
  - `<Impuestos>` en cada Detalle, aunque sea 0 %.
  - Tasa turística en Detalles o en RubrosTerceros, **nunca en los dos** (si no, rechazo 52).
  - MontoTotalSujetoIva con la base real y propina en el cuadre.
  - Sin `<Identidad>` suelto ni `<Impuesto>` vacío.
  - Punto de emisión registrado en el SRI.
- **Identidad de pruebas compartida del SRI:** RUC 1790824845001, "Sushicorp SAS", CodigoEmisor 1, Punto 003, Ambiente 1. Sirve para validar la estructura antes de volver a los datos reales. (tickets)

### 8.3 Costa Rica (Hacienda, Anexo 4.4)

- **Consecutivo (20):** sucursal (3) + terminal (5) + tipo (2) + consecutivo (10). (SARA)
  - Tipos: 01 factura · 02 ND · 03 NC · 04 tiquete · 05/06/07 aceptación, aceptación parcial y rechazo · 08 compras · 09 exportación · 10 recibo de pago.
  - `<NumeroDocumento>0000000000</NumeroDocumento>` hace que mySatcom asigne el consecutivo.
- **Clave (50):** 506 + día + mes + año aa + identificación a 12 + consecutivo (20) + situación (1 normal, 2 contingencia, 3 sin internet) + código de seguridad (8). (SARA)

**Rechazos** (SARA + `reglas_pais.json`):

| Caso | Corrección |
|---|---|
| CABYS inválido o inactivo (13 dígitos, catálogo BCCR; obligatorio en NC/ND si la original lo trae) | Homologar. mySatcom tiene `HOMOLOGACION_CABYS_CORRECTOS_CR_44` para reasignar en reprocesos |
| Firma XAdES-EPES inválida, llave .p12 vencida o usuario ATV incorrecto | Renovar la llave en ATV y actualizar el PIN en el emisor |
| Clave o consecutivo ya recibido | **No se reutiliza:** siguiente consecutivo y código de seguridad nuevo (`no_reenviar`) |

- **Condición de venta:** 01 contado · 02 crédito · 03 consignación · 04 apartado · 08 servicios al Estado · 10 crédito IVA hasta 90 días · 99 otros (exige CondicionVentaOtros). `<PlazoCredito>` > 0 es obligatorio con 02 o 10. (SARA)
- **Exoneraciones:** tipo de documento (04 DGT, 11 Ley 9635...), número, institución y porcentaje. Se validan en línea contra EXONET. (SARA)
- **mySatcom** quita los RubrosTerceros con total 0 y reemplaza el tipo 99 por el concepto que corresponde. (SARA)
- **Práctica** (tickets, regla `cr_num_autorizacion`):
  - Probar primero en testing (emisor HORA, Est 006 / Punto 88888) con el siguiente consecutivo.
  - **Quitar los 5 campos de autorización:** ClaveAcceso, NumeroAutorizacion, FechaIN, FechaAutorizacion y EstadoComprobante.
  - CABYS por línea, ceros en exoneraciones (TipoDocumento/Articulo) y reconstruir Pagos y Detalles si vienen vacíos.
- **FLIP de Micros en CR** (Sybase/SQL Anywhere): tabla DOCUMENTO (DOC_CHECK_NUM, DOC_NUM, DOC_FECHA, DOC_PROCESO_FE, DOC_ERROR_PROCESO, doc_facturado, DOC_RVC). (tickets)

### 8.4 Panamá (DGI vía PAC)

- **CUFE (66):** `FE` + tipo (2) + emisión/ambiente (1) + RUC con DV + sucursal (4) + punto (3) + fecha yyyyMMdd + secuencial (10) + código de seguridad. Es opcional en la trama. (SARA)
- **Reproceso:** Comprobantes Emitidos tiene **Reprocesa XML** (reintenta firma y PAC con el DTO) y **Reprocesa INPUT** (la trama original). Si ya está autorizado o tiene un error fiscal que no se corrige, va **nota de crédito**. (SARA)
- **dDV** en `<Cliente><DigitoVerificador>`: **dos caracteres, con cero a la izquierda** (05). Consumidor final o extranjero: vacío. mySatcom lo consulta en cascada: Redis → BD local de RUC → `feConsRucDV.svc` de la DGI. (SARA + tickets)
- **TipoIdentificacion:** 01 contribuyente (RUC, TipoCliente, DV, DireccionSAT) · 02 consumidor final (**9999999999999**, DV vacío) · 03 gobierno · 04 extranjero (CodigoPais ≠ PA). (SARA)
- **Rechazos DGI/PAC** (SARA):
  - RUC inactivo o DV que no coincide con e-Tax 2.0.
  - Falta `<Ubicacion><DireccionSAT>` en los tipos 01/03.
  - Descuadre de SubTotal, TotalITBMS, TotalISC o Total. Por redondeo de hasta 0.50 se puede usar `<TotalVenta>` opcional.
  - Etiquetas vacías o caracteres que no son UTF-8 (el PAC, p. ej. Gurusoft, las rechaza).
  - Token del PAC, ambiente o certificado.
- **ITBMS:** 7 %, 10 % y exento. (SARA)

### 8.5 Bolivia (SIN / SIAT)

SARA tiene poco de Bolivia: **manda la práctica de los tickets.**
- **El manual no trae** el catálogo del SIAT (1002, 1003, 1013, 1018, 904), ni la tolerancia de FechaEmision, ni el flujo de contingencia. Un caso masivo se escala a Consultoría o Desarrollo. (SARA)
- **Integración:** solo métodos **sincrónicos**. `fechaEmision` va en `yyyy-MM-ddThh:mm:ss`. (SARA)
- **FiscalService** (`AutoImpresionBridge.exe.config`): `TipoEmisionBO=1`, `ModalidadBO=1`, `ONLINE` true (CUF en el ApiClient) o false (CUF local) y `URL_QR`. En offline, `PUNTO_EMISION` necesita `P_NUM_CONTROL`, `P_FECHA_CUFD` y `P_NUM`. (SARA)
- **Reproceso por fiscalDB:** `TF_ESTADO = -1`. Se conservan TF_CLAVE_ACCESO, TF_NUMERO_DOCUMENTO y TF_TIPO_DOCUMENTO. (SARA)

**Reglas confirmadas en tickets** (y en `reglas_pais.json` / Doctor):

| Caso | Qué hacer |
|---|---|
| FechaEmision | Hora actual de Bolivia (**UTC-4**) y **enviar en menos de 3 minutos** (regla `bo_sello_3min`). Sellar justo antes de subir |
| 1002 / 1003 / 1009 (CUF, CUFD, fecha) | Vaciar Cuf, Cufd y ClaveAcceso y sellar FechaEmision / FechaEmisionPais / FechaEmisionFormatoPais. Si es solo CUF/CUFD o un timeout del SIN, el reproceso de la web los regenera |
| 1013 «monto total erróneo» | Un descuento del POS no viajó: va como **DescuentoAdicional** (fix `bo_descuento`) |
| 1018 / DTO "Sin detalles" | Combo de Simphony en InformacionAdicional (`"CM Whopper Jr MD" = "1 | 46.00"`): reconstruir el Detalle (fix `bo_combo`, `in_a_dto.py`) |
| `EstadoComprobante=ConexionOffline` | No es error: es contingencia con CUF/CUFD válidos |
| "Comprobante duplicado" (mismo CHECKNUMBER/Timestamp con otro IdRequerimiento) | Descartar: la venta ya está facturada |
| Cliente anónimo "S/N" | NumeroIdentificacion **77777** (no "0") |
| CUIS inválido o vencido | Lo gestiona el cliente: se diagnostica y se escala |

### 8.6 República Dominicana (tickets)

Apareció una vez. El log de NCF es la tabla NCFLog (NCFNumber, RNCNumber, DocNumber, IsFail), que se vio en PatioPMS. En el Sybase del cliente, DOCUMENTO_FISCAL era de catálogo, no transaccional.

---

## 9. Simphony / Micros: esquemas y flujo

### 9.1 Esquemas que conviven

| Esquema | Cuándo | Piezas |
|---|---|---|
| **Harmony + Satcom.POS.API** | Simphony 18.2+ | Extensión Oracle Harmony → POST a Satcom.POS.API (IIS) → fiscalDB local → EnvioTramas / Monitor → mySatcom |
| **Harmony + Api Integraciones** | El servicio nuevo que reemplaza a POS.API | Igual, pero con `Satcom.Api.Integracion` (.NET Core, 8098/8099) (sección 11) |
| **Conector Micros "FiscalService"** | Legacy, sobre todo Bolivia | `C:\mySatcom\FiscalService\AutoImpresionBridge.exe` (manual Actualización Bolivia) |

En Bolivia, el changelog V2.5.2 Piloto muestra además Harmony con `Oracle.Fiscal.Bolivia.Connector` y MySQL. **Hay que mirar cuál tiene cada cliente** (BK Sucre: por confirmar).

### 9.2 Flujo de Harmony

1. El cajero cierra el cheque (pago completo) y eso dispara la facturación. (SARA)
2. Harmony (`Oracle.Harmony.SimphonyInterface.dll`) arma el **payload XML**. (manual)
3. Harmony hace POST a Satcom.POS.API (`C:\mySatcom\Satcom.POS.API`, con `web.config` y `mysatcom.config`), puerto 8099 según el manual. (manual)
4. POS.API transforma con `PAYLOAD_TO_REQ_<Pais>.xslt` y los mapeos de `Resources\`. Si `GenerarSecuencialSimphony = true`, numera en fiscalDB (o en `Counters.xml`) y calcula la clave o el CUFE. (manual + SARA)
5. Responde en el mismo llamado con `REQUERIMIENTO_TO_RESPONSE.xslt`: un bloque `<Printing>` con número, clave, QR y mensaje, que se imprime en la tirilla. Con `ImprimirComprobante = false` no imprime, pero factura. (manual)
6. El Requerimiento sale según `POS_CANAL_ENVIO`. Sin conexión queda en disco y en fiscalDB con `TF_ESTADO = -1`, y **FiscalXMLSender** o **EnvioTramas** lo reintentan. (SARA)
7. mySatcom lo manda al ente.

**Cómo se enlaza con mySatcom:** fiscalDB se cruza con `sat_comprobante` por emisor + tipo + número o por clave de acceso. Los campos de InformacionAdicional se ven en la vista `vwfdb_requerimiento_info_adicional`. (SARA)

### 9.3 Dónde quedan los documentos

| Qué | Ruta | Fuente |
|---|---|---|
| Payloads creados / emitidos / rechazados | `C:\Micros\Harmonized\Documents\Requests\CREATED`, `\APPROVED`, `\REJECTED` | (manual) |
| Respuestas | `C:\Micros\Harmonized\Documents\Responses\APPROVED`, `\REJECTED` | (manual) |
| Mapeos y XSLT | `...\Satcom.POS.API\Resources\` (`TaxMappingV2.xml`, `TenderMediaMapping.xml`, `ServiceChargeMapping.xml`, `PAYLOAD_TO_REQ_<Pais>.xslt`, `REQUERIMIENTO_TO_RESPONSE.xslt`, `Parser<EC/COL/CR>.xml`) | (SARA); ParserEC (manual) |
| Logs en archivo | `...\Satcom.POS.API\Logs\` | (SARA) |
| Requerimientos del canal FTP | `WebService_FTP_Path` (en general `C:\MySatcom\FTP`) | (manual) |
| Contingencia externa | `WebService_RequerimientoExterno_Path` = `C:\RequerimientoExterno` | (manual) |
| Errores técnicos | `WebService_ErrorRequerimientosSAT_Path`, `WebService_ErrorPayloads_Path` | (manual) |
| No autorizados | `WebService_NoProcessRequerimientosSAT_Path` = `NoAuthorizedRequerimientosSAT` | (manual) |
| Monitor (reintentos) | `FiscalXMLSender` = `C:\mySatcom\Monitor\Satcom.MonitorArchivos.WinService.exe` | (manual) |
| Tramas en el manual de Micros | `D:\FE\Tramas` | (manual) |
| Trama In del POS | `InComprobante_*.txt` en **UTF-16**. La carpeta exacta no está en ningún manual: `C:\mySatcom\Monitor\InComprobante` y `\Tramas` las nombra SARA sin cita | (tickets) / (inferido) |

### 9.4 Parámetros de Satcom.POS.API (SARA)

- `GenerarSecuencialSimphony`: true = POS.API numera; false = toma el número de Simphony.
- `PosEnviar` (true por defecto): transmite en línea.
- `POS_CANAL_ENVIO`: `BRIDGE` (WCF), `ApiClientV5` (REST a `ApiClientUrl`) o **`FTP` (el valor por defecto)**.
- Formato de importes: `SeparadorMilesPosApi` y `SeparadorDecimalPosApi`.
- Conexiones: `fiscalDBEntities` y `BDDSimphony`.
- Servicios: `UrlLogs` y `ApiClientUrl` (SARA nombra 9011 o 9040; se lee del config). `UsuarioAPI` / `ClaveAPI` van en Base64.
- Cabecera de respaldo: `Emisor_RazonSocial`, `_RUC`, `_Telefono`, `_Direccion`, `_Web`.
- Timeouts WCF `sendTimeout` / `receiveTimeout` de al menos `00:02:00`.

### 9.5 EMC y mapeos de la venta

- **Extension Application:**
  - Se carga en Enterprise (o con override en Property/RVC) > Custom Content > Extension Application > Insert Application Content / Import.
  - Después de cargar DLLs, **reiniciar Simphony en las estaciones 2 o 3 veces** para que el CAPS las distribuya. (manual)
- **Data Extensions `DE_SATCOM_*`** (manual):
  - Property: `Pais`, `RazonSocial`, `Identificacion`, `Establecimiento`, `Direccion`, `Telefono`, `UtilityHub_Config`, `AppClientes_Config`.
  - Workstation/RVC: `PuntoEmision`, `Clave_Tecnica`, `Resolucion`, `Fecha_Resolucion`, `Resolucion_Ini/Fin`, `Rango_Ini/Fin`, `Discounts_Config`.
  - Tender: `CodigoFiscal`, `CondicionVenta`, `Genera_Documento`, `TipoFP`, `PorcentajeRetencion`.
  - Service Charge: `InfoAdicional`.
  - Menu Item: `Mandato`, `TipoProducto` (CABYS), `Refill`, `PROD_BIVI`, `DOLARES_BIVIS`.
  - Discount: `Discounts_Printing_Lines`.
  - Global (CO): `consultar_cliente_dian`.
- **Mapeos:**
  - Impuestos: `TaxMappingV2.xml` o `DE_SATCOM_CodigoImpuesto`.
  - Formas de pago: `TenderMediaMapping.xml` (ObjectNumber → código fiscal) o `DE_SATCOM_CodigoFiscal`.
  - Propinas y cargos: `ServiceChargeMapping.xml`. Con `detalle="true"` van como línea; con `infoAdicional="true"` van en InformacionAdicional y suman al total.
  - Con Data Extensions los mapeos pueden no usarse. (manual)
- **Mapeo faltante:**
  - `GetCodigoFormaPago(ObjectNumber)` o `GetCampoImpuesto(Index)` devuelven vacío y el ente rechaza (SRI forma de pago / código de impuesto; DIAN FAJ26, FAB02). (manual)
  - Arreglo: agregarlo en `Resources\` o en la Data Extension.
- **XSLT** (SARA):
  - Condimentos: con precio 0 se descartan o pasan a la descripción; con recargo van como ítem hijo o se suman al padre (`ParentItemRef`).
  - Descuentos: `<DiscountList>` pasa a `<Descuento>` por línea o a TotalDescuento.
  - Descuadres de 0.01 a 0.03 por calcular el impuesto por ítem.
- **Formatos** (manual en la estructura; inferido en los valores):
  - **Payload:** `OraPayloadEntity` > `Check` > `Header` (`OraPayloadField name="CheckNumber|RVC|WorkstationID|Subtotal|TaxTotal|Total|BusinessDate|DocumentType|CustomerDocNumber..."`), `DataExtensionList`, `MenuItemList/MenuItem` (+ `TaxList/Tax Index TaxId Rate Amount`), `DiscountList`, `ServiceChargeList`, `TenderMediaList/TenderMedia` (ObjectNumber, Name, Total).
  - **Respuesta:** `OraPayloadResponseCode` (1 aprobado, 0 rechazo), `OraPayloadResponseRejectReason`, `OraPayloadResponseDescription` (o `ERROR_NO_PROCESAR_SAT`).
  - **TaxMappingV2:** `<OraConfigTax field Index (Simphony ≥ 21.1.5.1 / POS.API ≥ 7.4.0) TaxId (anteriores) FiscalCode FiscalCodePorcentaje/>`.
  - **TenderMediaMapping:** `<OraConfigTenderMedia field objectNumber value/>`.
  - **ServiceChargeMapping:** `<OraConfigServiceCharge field CodigoPropina detalle infoAdicional/>`.
  - **Nombres de archivo:** no documentados.

### 9.6 fiscalDB

Según el manual vive **en la propiedad** (`Server=localhost;Database=fiscalDB`), no en los servidores centrales. Puede estar en SQL Server o en **MySQL** según el despliegue. (manual + SARA)

- **`TRANSACCION_FE`** (SARA + manual):
  - Identificación: `TF_NUM` (PK), `TF_GUID`, `TF_CHECK_NUM` (el cheque).
  - Documento: `TF_TIPO_DOCUMENTO`, `TF_NUMERO_DOCUMENTO`, `TF_ESTABLECIMIENTO`, `TF_PUNTO`, `TF_RUC_EMISOR`, `TF_CLAVE_ACCESO`.
  - Estado: **`TF_ESTADO` 0 OK, 1 error, -1 pendiente** (el barrido de Api Integraciones toma además el 5), `TF_AUTORIZADO`, `TF_ESTADO_COMPROBANTE`.
  - Contenido: `TF_PAYLOAD_REQUEST` / `_RESPONSE` y `TF_TRAMA_SAT` / `_RESPONSE`, en **XML plano, sin Base64 ni GZip**.
  - Seguimiento: `TF_NUMERO_REPROCESOS`, `TF_FECHA_ENVIO`, `TF_FECHA_RECEPCION`, `TF_FECHA_NEGOCIO`, `TF_FECHA_RESPUESTA`, `TF_FECHA_REPROCESO`.
- **`CHECK_FE`:** CH_GUID, CH_NUMERO, CH_RVC, CH_TOTAL, CH_CL_RUC_CI. (manual)
- **`PARAMETROS_ESTABLECIMIENTO_PUNTO`:** Nit, CodEstablecimiento, CodPunto, CodControl, vigencia, estado, MID, TID. (SARA)
- **`PUNTO_EMISION`:** Bolivia offline. (SARA)
- **`SECUENCIALES`:** Api Integraciones; ver la sección 11.3. (lab)

### 9.7 Soporte de Simphony

**Cheque que no factura** (SARA):
1. Buscar en Seq por tienda o número de cheque.
2. Mirar `Requests`. Si **no** hay payload, el problema es de Simphony o Harmony (la extensión no está configurada en ese RVC). Si hay, mirar `REJECTED` y `Responses\REJECTED`.
3. Si hay payload y no hay factura: `Logs\` de POS.API, conexión a fiscalDB y mapeos de impuesto o forma de pago.

**Errores frecuentes** (SARA, manual Errores API Integraciones):
- `TaskCanceledException` / `AggregateException`: timeout de Harmony. Revisar el pool (8099), la salida a `servicios.mysatcomla.com` y los timeouts.
- Mapeo faltante: ver la sección 9.5.
- SQL: MSSQL o SQL Browser detenido, o el usuario sa cambió.
- Se acumulan pendientes: `sc.exe start FiscalXMLSender` / `sc.exe start "Satcom.FiscalService"`.

**Otros:**
- **Duplicados:** Simphony **recicla** CHECKNUMBER. La unicidad fiscal es NIT + establecimiento + punto + secuencial. Mismo CHECKNUMBER/Timestamp con otro IdRequerimiento = venta ya facturada, se descarta. (SARA + tickets)
- **Anulaciones:** VoidClosedCheck genera una NC (tipo 04) ligada al cheque. Utility Hub tiene `VoidClosedCheckHarmonized` con rol de gerente. (SARA)
- **Desde el POS:** Utility Hub > **FiscalProcessing** (`type=dll;appname=UtilityHub;filename=Satcom.Extensibility.UtilityHub.dll;function=FiscalProcessing`): filtrar por fecha y pulsar **Enviar** en los PendienteManual. También `Rebilling`. La reimpresión de un cheque cerrado reutiliza la clave. (SARA)
- **Plaza Danta / Santarena (CR):** de 189 checks reportados, 50 tenían fila en DOCUMENTO (se reprocesaron con `DOC_PROCESO_FE = 0`) y 139 no tenían ninguna. Se escaló como incidente de interfaz. (tickets)

---

## 10. Reenvío y reproceso: qué gasta número y qué no

| | Opera / FLIP | Simphony + Satcom.POS.API | Simphony + Api Integraciones |
|---|---|---|---|
| **Dónde queda la trama** | `sat_logging.dbo.log_tramas_flip` (central), Base64 + GZip | `fiscalDB.dbo.TRANSACCION_FE` (local), XML plano | Igual (SQL Server o MySQL) |
| **Reenvío que conserva el número** | ApiClientV5 `reprocesar` con el IdRequerimiento existente (tickets: FE116984) | ApiClientV5 `ProcesarArchivoSender` con `TF_TRAMA_SAT` (SARA; ruta confirmada en el lab) | `POST :8098/api/Harmony/ProcesarComprobantesPendientes {"ids":[TF_NUM]}` (**lab: conservó el número y no gastó secuencial**) |
| **Reenvío que saca número nuevo** | `procesar` (consume secuencial) | Reenviar el **payload** a `/api/Harmony/col` o `/bo` con `GenerarSecuencialSimphony = true` | Reenviar el payload; o el flujo de anulación y refacturación diferida (REFACTURA), que crea otro registro |
| **Reproceso nativo** | ToolsUI / web | `TF_ESTADO = -1` (Monitor FiscalXMLSender) o Reprocesar Trama Externa FE | `TF_ESTADO = -1` (barrido cada `EnviarPendientesCada`) o FiscalProcessing del POS |

- **Regla:** para Simphony **nunca** se reenvía el payload para reprocesar. (SARA; así lo hace `reenvio_simphony.py`)
- **Cuerpo de `ProcesarArchivoSender` según SARA:**
  - `TramaIn` = el XML de `TF_TRAMA_SAT`.
  - `Parametros`: NombreArchivo, NumeroDocumento, Establecimiento, Punto, CHECKNUMBER y `comprimido=False`. Con True, TramaIn va en Base64 de GZip UTF-8.
  - `Canal: 202` y `ProcesaOnline: true`.
  - El valor de Canal está por confirmar.
- **Duplicados en mySatcom:** sat_comprobante valida emisor + tipo + establecimiento + punto + secuencial. Si ya está autorizado, rechaza o devuelve el estado; si quedó en error, reintenta sobre el mismo. (SARA)
- **Cuidado:** una fila en 1 o -1 la vuelve a mandar sola el barrido de Api Integraciones. Para que no se envíe, se deja en otro estado (en el lab se usó 2). (lab)

---

## 11. Api Integraciones (Satcom.Api.Integracion 2.5.1.1)

### 11.1 Qué es e instalador

- **Qué es:** un servicio de Windows en .NET Core, no un sitio de IIS. Tiene el API/Harmony en **8098** y el sitio de administración en **8099**. (SARA + Julian)
  - Las rutas de Harmony son las mismas de POS.API.
  - Desde Harmony no lleva token (HamonyConfig en la Workstation). (SARA)
- **Instalador 2.5.1.1** (Julian: así es en producción):
  1. Datos del emisor.
  2. Configuraciones Adicionales:
     - `UrlLogs` trae por defecto `http://logs-sender.mysatcomla.com:5341/`.
     - En Ambiente, para pruebas solo salen Pruebas-Ecuador y Pruebas-CR; no hay de Colombia.
     - Proxy opcional.
  3. ApiClientV5:
     - La URL trae por defecto `https://webapi-testing.mysatcomla.com/`; en el lab se usó `http://localhost:9040/`.
     - Usuario `usuario&NEMONICO` del emisor.
  4. Base de datos:
     - SQL Server o MySQL.
     - **Solo login de SQL, sin autenticación de Windows**: SQL Server tiene que estar en modo mixto.
     - **El instalador crea fiscalDB solo.** (Julian)
  5. Configuraciones Servicio: **Puerto Api 8098** (el webApi de Harmony) y **Puerto Sitio 8099**. Se pueden cambiar, así que en soporte hay que revisar cuáles quedaron.
- **Sitio de administración:** `http://localhost:8099/PaginaInicio`. Menú: Auditoría, Parámetros, Clientes, Secuenciales, Usuarios, Herramientas, Configuraciones, Configuraciones de Procesos, Reportes, Configuración Reportes y Descuentos. (lab)
- **appsettings.json:** `CanalEnvio` (ApiClientV5), `PosEnviar`, `EnvioSincrono`, `EnviarPendientesCada` (minutos; 1 en el lab), `ConsultarEstadoComprobante*`, `ReintentosConsultaComprobante`, `UrlApiClient` y `UsuarioApiClient` / `ClaveApiClient` ofuscadas. `HabilitarLogsArchivo = false`: los logs van a Seq. (SARA + lab)

### 11.2 Swagger (`http://localhost:8098/swagger/v1/swagger.json`, lab)

- **Autenticación:** Basic. En el lab las rutas respondieron sin credenciales.
- **Harmony:**
  - `POST /api/Harmony/col`, `/cr`, `/ec`, `/py`, `/hn`, `/pa`, `/pe`, `/BOV2` reciben `{payloadSatcom}`.
  - `/ParaguayXml` recibe `{requerimientoSatcom}`.
  - **Para probar XSLT sin emitir:** `PruebaV2`, `TransformarRequerimiento` y `TransformarRespuesta` reciben `DtoRequestApiPos` (pais: EnumPais, 57 es Colombia; payloadSatcom, requerimientoSatcom, plantillas XSLT, esPrueba, esMultiEmisor, esAutoFirmado).
- **Reproceso:** `POST /api/Harmony/ProcesarComprobantesPendientes {"ids":[int]}`.
  - Los ids son **`TF_NUM`**.
  - Reenvía `TF_TRAMA_SAT` sin pasar por el XSLT y **conserva el número**.
  - Solo procesa `TF_ESTADO` -1 y 1; los 0 se saltan.
  - Sube `TF_NUMERO_REPROCESOS` y las fechas.
  - Es la misma llamada que usa FiscalProcessing.
  - SARA dijo que era síncrona; **en el lab respondió 202 y procesó en segundo plano**. (SARA + lab)
- **Consulta:**
  - `GET /api/Harmony/ObtenerTransacciones?fechaInicio=&fechaFin=` (yyyy-MM-dd). **En el lab da 500:** falta `fiscalDB.dbo.spfdb_obtener_transacciones_rango_fecha` en la base que creó el instalador.
  - También: `ProcesoEnEjecucion?jobID=`, `ValidaCuentaRefacturacion?guid=`, `EjecutarTareasAdicionales?fechaProceso=`, `BackUpMode?mode=`.
- **Utilidades:**
  - `GET /api/Harmony/probarconexion` → 200 «Exito en la conexión a la base de datos».
  - `GET /api/Version` → `{"version":"2.5.1.1","app":"Satcom.Api.Integracion"}`.
  - `updateTemplateXslt`.
- **Otros controladores:** Descuentos, ECommerce/EcommerceBridge, Integration/procesar, Resources (catálogos, RUC de Panamá, cliente de Costa Rica) y SimphonyTools/CreateAccount.

### 11.3 Secuenciales de Api Integraciones

- **Ya no hay un booleano** equivalente a `GenerarSecuencialSimphony`. (SARA)
  - Si hay rangos en `fiscalDB.dbo.SECUENCIALES` para ese tipo, establecimiento y punto, el servicio numera.
  - Si el XML trae `InformacionAdicional/Campo` con `Descripcion = SecuenciaDocumento`, usa ese número.
- **Campos** (pantalla Secuenciales > Agregar):
  - Tipo (texto) y Código Documento (01 factura, 91 NC, 92 ND).
  - Establecimiento y Punto (3 dígitos según SARA).
  - Estaciones de Trabajo (vacío = todas).
  - **Secuencia** = último número usado (para empezar en 1 se pone 0).
  - Ruc Emisor sin DV y Código Externo.
  - Validar Rangos (RangoInicio/FinSecuencia y RangoInicio/FinFecha).
- **Contraste:**
  - **SARA:** el prefijo va en Código Externo y el punto es 001.
  - **Julian y lab:** en las tramas reales de Colombia **el prefijo viaja en Punto** (FE, HBC, GHBF...), y Código Externo puede quedar vacío.
- **SP** (lab):
  - `spfdb_get_secuencial` busca por CodigoTipo + Establecimiento + Punto y entrega Secuencia + 1.
  - `spfdb_obtener_transacciones_pendientes` toma los estados -1, 1 y 5.

### 11.4 Prueba real en el lab (27/11, autorizada por Julian)

- **Datos de prueba:**
  - Secuencial LAB: Id 1, Código 01, Est 001, Punto LAB, Secuencia 3, rango 1–1000.
  - Facturas LAB 1 a 3 (cheques 9001 a 9003), insertadas en estado 2 para que el barrido no las enviara solas.
- **Llamada:** `ProcesarComprobantesPendientes {"ids":[1,3]}`, con LAB 1 en estado 1 y LAB 3 en 0.
- **Respuesta:** **HTTP 202** en 63 ms («Procesando comprobantes.»).
- **LAB 1:**
  - **Conservó el número 1**, establecimiento 001 y punto LAB.
  - `TF_NUMERO_REPROCESOS` pasó de 0 a 1 y se llenaron las fechas.
  - El proveedor de pruebas (SCOL 8585) rechazó con «La identificación del emisor del comprobante NO es válida(null)», lo esperado porque el XML de prueba no tiene emisor. La cadena completa funciona.
- **LAB 3 (estado 0) y LAB 2 (estado 2):** no se tocaron.
- **`SECUENCIALES.Secuencia`:** siguió en 3, **sin consumo**.
- **Barrido automático:** reenvió LAB 1 solo (llegó 2 veces al proveedor) hasta que se pasó al estado 2.
- **Decisión de Julian:** el punto y el secuencial LAB se quedan en el lab.
- **Scripts:** `respaldo_rediseno_20261127\lab_secuencial_y_pruebas.sql`, `lab_limpiar_pruebas.sql` y `lab_prueba_reenvio.ps1`, en el PC.

---

## 12. Laboratorio local (PC de Julian)

Sirve solo para pruebas sencillas: **lo que diga producción manda.**

- **Instancia y bases:** SQL `JAM\MSSQLSATCOM` con el .bak estándar (sat_catalogo, sat_comprobante, sat_logging y sat_seguridad, sin datos).
- **IIS:** SiteV5 9020, **ApiV5 9011** (Logitech G HUB ocupa el 9010 y responde 426) y ApiClientV5 9040.
- **Otros servicios:** Memurai 6379, RabbitMQ 5672 y Api Integraciones 2.5.1.1 en 8098/8099.
- **Lo que hizo falta para que levantara:**
  - ASP.NET Core Hosting Bundle 6.0 (sin él sale 500.19 / 0x8007000d).
  - Redis y Rabbit.
  - En `Web.config` de SiteV5: `requireSSL="false"`, `sameSite="Lax"` y `ForzarCookiesSeguras=false`.
  - En los appsettings: `HabilitarLogsRsyslog=false` y `CachingMemory=true`.
  - Emisor ADMIN (id 0): el portal solo dibuja el login si existe el emisor de la URL.
  - Usuarios desbloqueados.
  - Cada archivo cambiado tiene su `*.bak_20261126`.
- **Prueba FLIP de punta a punta (Colombia, SCOL 8585): funciona.** La primera trama salió **001-FE-01-FE100001** y el secuencial avanzó a 100002.
- **Mock `mock_mysatcom_api.py` v1.3** (puerto 9041):
  - Imita procesar, reprocesar, actualizar y Satcom.Client.
  - Simula errores con el header `X-Lab-Simular`.
  - Bug pendiente: `_activo` debe sembrar 0.
- **`satcom_lab.sql`:** alternativa sin .bak, con columnas supuestas que no coinciden con el .bak real.

---

## 13. Casos de referencia (tickets)

- **Metrotel HMR/CB008 (CO, Opera Cloud 26.4, 25/11):**
  - 15 folios en error porque los TrxCode 5130/5131/5132 no tenían bucket. El hotel confirmó GROUP_20 Misceláneos.
  - El consecutivo vigente es el id 1045 (FE 100001–200000); el id 34 está agotado.
  - FE116984 se autorizó con `reprocesar` + IdRequerimiento.
  - Quedaban 12 folios y 2 en $0 que decide el hotel.
- **Grand Hyatt Bogotá (ticket 52598, prefijo GHBF):** la factura 12216 llegó sin Detalles porque los SP no devolvieron datos. Se reconstruyó desde el folio de Opera (IVA 19 % e INC 8 %).
- **BK Brisas (BO):** error intermitente de la hora (12 h de diferencia) con 1002/1003/1009. Se resolvió con la regla de FechaEmision. En Est 28 / Punto 3, la regla 77777.
- **BK Sucre (BO, 17/11):** combo en InformacionAdicional y descuento que no viajó (1013/1018, DTO "Sin detalles"). Originó `in_a_dto.py`.
- **HLTA Los Tajibos (BO):** ticket de "facturas a reprocesar" por la web. Originó `reproceso_web.py`.
- **GM Hotel / TRYP Guayaquil (EC):**
  - Punto 005 probablemente no registrado (15 de 15 rechazados).
  - `<Identidad>` suelto e `<Impuesto>` vacío.
  - NC sin `<Codigo>01</Codigo>`.
  - `Procesar=false`.
- **Plaza Danta / Santarena (CR):** checks de Simphony que no llegan a DOCUMENTO (incidente de interfaz).
- **LIRRZ Ritz-Carlton (CR):** Resort Credit en GROUP_19, con Service Fee y Resort Fee.

---

## 14. Lo que falta confirmar o no está documentado

**No documentado en los manuales (SARA):**
- Cuerpo y respuesta de `procesar`, `reprocesar` y `actualizar`. Se puede escalar a Desarrollo.
- Catálogo del SIAT y su resolución, tolerancia de FechaEmision en Bolivia y flujo de contingencia.
- Carpeta real de `InComprobante_*.txt` y nombres de los archivos de Harmony.

**Por confirmar en producción:**
1. Puerto de FLIP (9040 según el manual contra 9010 en clientes).
2. Columnas y estados de la sección 6.3, y si el config está ofuscado o cifrado.
3. Qué esquema de Simphony tiene cada cliente, empezando por BK Sucre.
4. `POS_CANAL_ENVIO` y `ApiClientUrl` reales, y si POS.API o Api Integraciones están en 8098 u 8099.
5. Si `/api/Harmony/col` es igual en todos los países y qué Canal usa Simphony (SARA dice 202).
6. Si Api Integraciones ofusca solo el usuario y la clave del ApiClient.
7. `ProcesarComprobantesPendientes` con credenciales y emisor reales en un CAPS.
8. Qué SP faltan en la fiscalDB que crea el instalador (`spfdb_obtener_transacciones_rango_fecha`).

---

## 15. Documentos de SARA para seguir consultando

- **mysatcom-v6:** Crear/Configurar Sitios, mySatcom BDD (v1.3), ToolsUI, Arquitectura, Archivos de Configuración, Iniciar/Validar Servicios y Procesos, Finalización, Reprocesos, V6.4.1.
- **integraciones-oracle:** API Client, Flujo de datos, Generalidades, Requisitos, Configuración.
- **api-ofis-flip:** Actualizar Conector, Cambios en conector, Cambios versión 4.4.
- **integraciones-mysatcom:** Definición del Formato XML y TXT, Formas de Pago, Estructura de archivos, Impuestos, Métodos de integración, Generación de CUFE/CUDE, Tipo Identificación Co, Tipos Documentos CO, Formato CUFE PA, Anexo 4.4 CR, SRI Ecuador, Documento Equivalente para Juegos Localizados.
- **mysatcom-panamá:** Comprobantes Emitidos, Consulta, Consulta de RUC y DV. Además, Habilitación de Empresa PAC Gurusoft.
- **simphony:** Funcionalidades y Configuración (Utility Hub), Configuración Extension Application, Impresión Condicional, Creación Data Extensions, Funcionalidades V2 (Descuentos), ExtensibilityMethod Satcom.Pos.Restaunsa, App Carls Simphony, ChangeLog CO y CR, Instalación.
- **pos-api:** Generalidades, Instalación, Parámetros, ParserEC.xml, Versión 778.
- **api-integraciones:** Integración Simphony, Archivos Simphony, Aplicación, Instalación, appsettings, Diccionario, Ver comprobantes procesados, Reprocesos, Envío Diferido, Errores API Integraciones, Anulaciones, Actualización Subway CR, V1.2.22, V2.4.5, V2.5.2 Piloto.
- **autoimpresores-bridge:** Actualización Bolivia.
- **manuales-tecnicos-consultoria:** REVISION FELEC MICROS, Configuración Simphony 4.4 CR, Manual de Instalación de Extension Applications.
- **conciliación:** Información General.

Las respuestas en crudo están en `docs_satcom\sara_respuestas.md` (P1–P6) y `docs_satcom\sara_crudo\` (Simphony, tandas 1, 2 y 5).
