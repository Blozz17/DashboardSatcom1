# Revisión de normativas por país y del dashboard — 02/12/2026

Lo hice solo leyendo y probando: no cambié reglas ni código, no compilé, no me conecté a ninguna base de datos ni API y no envié nada.
Las fuentes oficiales en PDF de Hacienda CR y de la DIAN no se dejaron leer en automático (Hacienda devolvió 403 y el anexo de
la DIAN pesa más de 10 MB). Por eso cada punto dice qué tan confirmado está.

## 1. Dashboard y herramientas: sin errores encontrados

| Prueba | Resultado |
|---|---|
| Suite completa (`python -m unittest discover -s pruebas`) | 291/291 OK (274 + 17 de «¿Qué hago?») |
| `test_flip_rx.py datos` | 48/48 OK |
| Todos los `.py` del proyecto y de `pruebas\` compilan | OK |
| Revisión estática de nombres sin definir (posibles NameError) | 0 hallazgos |
| Dashboard abierto sin pantalla, recorriendo sus 8 páginas | 0 errores (bitacora.jsonl no cambió) |
| Ventanas de Doctor, Extractor RX, Mapa de buckets, Revisor Simphony y Pendientes abiertas sin pantalla, recorriendo pestañas | 0 errores |
| `catalogo_bolivia.json` | sin cambios (418d9c21) |

**Corrección (después de leer `satcom_app.py`):** `Herramientas SatcomLa\` es la carpeta de trabajo del .exe. El .exe
copia ahí sus módulos cada vez que arranca. Que hoy tenga versiones del 27–30/11 (sin Pendientes y con el `catalogo_bolivia.json`
anterior) solo quiere decir que el .exe todavía no se recompiló con lo de esta noche. Se pone al día sola al compilar. El
`catalogo_bolivia.json` del usuario solo se reemplaza si el del .exe trae una «version» mayor. No hay que hacer nada aparte.

**Error corregido (encontrado al revisar):** en el .exe, el botón «Abrir Reemisión CR» de Pendientes abría *otro Centro de
herramientas* en vez de Reemisión CR, porque no usaba `--ejecutar` como el Centro. Ya lo corregí (`pendientes.py`) y está
cubierto por una prueba.

## 1b. Nuevo: «¿Qué hago con este rechazo?» (`brujula.py`)
Pegas uno o varios mensajes de error, tal como llegan (del ente, de mySatcom, del log o del correo del hotel). Por cada uno muestra:
- un **semáforo**: verde = se reenvía ya · amarillo = corregir primero o lo hace el hotel · rojo = NO reenviar;
- el país (lo adivina por el texto: DIAN/FAD → CO, Hacienda/CABYS → CR, SIN/CUFD → BO, DGI/ITBMS → PA, SRI → EC), la causa,
  si llegó al ente y si gasta un número nuevo;
- los **pasos en orden** y la **herramienta exacta** con un botón «Abrir…» (Pendientes, Reproceso web, Reemisión CR, Doctor o
  Simphony);
- el **texto para el cliente**, sin jerga ni datos del huésped (los mismos textos del correo de cierre);
- «Copiar el plan» deja todo en texto para el ticket.

Usa las mismas reglas de Pendientes y del Doctor (y `reglas_pais.json`), así que nunca contradice lo que hacen esas herramientas.
No se conecta a nada. Está en el Centro, en «Más», con el nombre «¿Qué hago con este rechazo?». Tiene el botón «Ejemplo» para verlo
funcionar. También corre sin ventana: `python brujula.py --texto "…" --pais CO`. Lleva 17 pruebas nuevas; la suite queda en
291/291.

## 2. Normativa por país

### Costa Rica (Hacienda, v4.4)
- **Confirmado (anexo oficial v4.4):** `PlazoCredito` es obligatorio con CondicionVenta 02 o 10, va en días y es un entero de
  hasta 5 posiciones. CondicionVenta 99 exige el detalle (`CondicionVentaOtros`). Las reglas de `reglas_pais.json` coinciden.
  La clave numérica (50 dígitos) y el consecutivo (20 dígitos) también coinciden con lo que usan Reemisión CR y el Doctor.
- **NUEVO, vigente desde el 1/11/2026:** Hacienda actualizó los catálogos de la v4.4 (comunicado del 22/04/2026). Agregó
  códigos de referencia nuevos: 13 anula por error material, 14 corrige monto por error material, 15 sustituye por error material,
  **16 «sustituye comprobante electrónico rechazado»** y 17 pago (solo para el REP). El 12 pasa a ser la nota de crédito
  financiera por exoneración posterior. Fuentes: El Financiero, Delfino, Siempre al Día y Alegra (secundarias).
  - **Impacto:** Reemisión CR re-emite rechazados con consecutivo nuevo pero **no agrega `InformacionReferencia`**.
    Con el código 16, el comprobante nuevo «relaciona» al rechazado. Las fuentes de prensa no aclaran si es obligatorio ni qué campos van
    (Alegra dice TipoDocIR 10 = «comprobante rechazado», sin confirmar).
  - **Para confirmar antes de cambiar nada:** leer el comunicado oficial
    `hacienda.go.cr/docs/ActualizacionAnexosyEstructurasVersion4.4CEv2.pdf` en un navegador (a mí me dio 403) o preguntar a Sara
    o a mySatcom si el API ya agrega la referencia. Si es obligatorio, el cambio va en Reemisión CR y se prueba primero en testing.
- **NUEVO desde el 1/11/2026:** las sociedades nuevas pueden tener **cédula jurídica alfanumérica**. Las herramientas asumen
  cédula numérica dentro de la clave. Con una cédula así, Reemisión CR marcaría la fila como «clave inválida» y no la tocaría: es seguro,
  pero el mensaje no explica la causa. Por ahora solo afecta a emisores nuevos.

### Colombia (DIAN, anexo 1.9 vigente desde el 1/05/2024)
- **Coincide:** FAD09a/b y FAB08a = la fecha de emisión queda fuera de la vigencia de la autorización de numeración (FAB08a: fecha
  posterior a EndDate). El mensaje del catálogo está bien.
- **Probablemente mal descrito (por confirmar):** el catálogo dice que **FAJ26/FAB02** son «forma de pago no válida o mapeo de
  Simphony». En los anexos técnicos, **FAB02** valida las extensiones (DianExtensions y la firma) y **FAJ26** la
  responsabilidad tributaria del emisor (TaxLevelCode). Si en los tickets de Simphony el rechazo trae ese código con otra causa,
  puede ser una diferencia de versión. **No lo cambié:** hay que confirmarlo con el texto del anexo 1.9 o con un rechazo real.
- Prefijo + rango (FAD05) y consecutivo sin prefijo (Extractor RX 1.23): coherentes entre sí.

### Ecuador (SRI)
- La clave de acceso de 49 dígitos y el «error 80 = estructura de la clave» coinciden con lo que usa el catálogo; no encontré una fuente
  oficial que lo contradiga.
- La regla `ec_ruc_pruebas` (RUC 1790824845001 «identidad de pruebas») **no la pude confirmar** en fuentes públicas. Es solo un AVISO,
  así que no bloquea nada. Conviene que Sara confirme de dónde sale.

### Bolivia (SIN / SIAT en línea)
- La regla `bo_sello_3min` (el SIN rechaza si se envía 3 minutos después de la FechaEmision) **no aparece en las fuentes oficiales
  que pude leer**. El catálogo de errores del SIAT habla de fecha fuera del período (1041) y fuera de contingencia (1040), sin cifra
  de minutos. Si salió de tickets reales, conviene anotar el ticket en `reglas_pais.json`. Si no, confirmar con el SIN o con mySatcom.
  Es un AVISO con corrección automática de la hora: no la cambié.
- Contingencia: el SIN da hasta 360 días para la factura de contingencia y el CUFD dura 24 h (fuentes oficiales del SIN).

### Panamá (DGI / PAC)
- Los mensajes del catálogo (ubicación, totales ITBMS, UTF-8, token del PAC) son descriptivos y no encontré nada que los
  contradiga. No revisé cambios de 2026 en la DGI por falta de fuentes oficiales legibles.

## 3. Qué haría primero (en orden)
1. **CR código 16:** confirmar con el comunicado oficial si la re-emisión de rechazados debe llevar `InformacionReferencia`
   (código 16). Si sí, ajustar Reemisión CR y probarlo en testing. Es lo único con riesgo de rechazo real.
2. Compilar el .exe cuando quieras: eso pone al día `Herramientas SatcomLa\` y suma «¿Qué hago con este rechazo?».
3. **CO FAJ26/FAB02:** confirmar con un rechazo real y corregir el texto del catálogo (solo el texto; no toca envíos).
4. Anotar el origen (ticket o documento) de las reglas BO 3 min y EC RUC de pruebas.

## Fuentes
- Anexos y Estructuras v4.4 (Hacienda): https://www.hacienda.go.cr/docs/ANEXOS_Y_ESTRUCTURAS_V4.4.pdf ·
  texto de la norma: http://www.pgrweb.go.cr/DOCS/NORMAS/1/VIGENTE/S/2020-2029/2020-2024/2024/1936C/1701B7.HTML
- Códigos nuevos CR desde el 1/11/2026: https://www.elfinancierocr.com/finanzas/nuevos-codigos-de-facturacion-electronica-entran-a/F5MCQ4VHWRCOXFGPBHH22G6BAU/story/ ·
  https://delfino.cr/2026/10/nuevos-codigos-de-facturacion-electronica-entraran-en-vigor-este-domingo ·
  https://siemprealdia.co/costa-rica/impuestos/codigos-de-factura-electronica-4-4/ · https://blog.alegra.com/costa-rica/notas-de-credito-y-debito/
- DIAN, anexo técnico 1.9: https://www.dian.gov.co/impuestos/factura-electronica/Documents/Anexo-Tecnico-Factura-Electronica-de-Venta-vr-1-9.pdf ·
  plazo de la versión 1.9: https://normograma.dian.gov.co/dian/compilacion/docs/oficio_dian_1531_2024.htm
- SIAT, códigos de error: https://siatinfo.impuestos.gob.bo/index.php/facturacion-en-linea/implementacion-servicios-facturacion/codigos-error-siat
