#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pendientes.py - Pendientes: un solo flujo para dejar al día los comprobantes (Centro de herramientas SatcomLa).

Ecuador, Costa Rica, Colombia y Bolivia. La idea es que Julián no tenga que decidir paso por paso:
    1. DETECTA solo (lectura): abre el cliente con el mySatcom.config del perfil y lee
         - sat_logging.dbo.log_tramas_flip: el último intento de cada folio en error, folios sin número, sin estado,
           números repetidos, folios dobles, huecos y números sobre el siguiente (lógica del Conciliador);
         - huecos de BillNo por hotel (folios de Opera que nunca llegaron a FLIP), confirmados con consultaTramasFiltro
           cuando el config trae el usuario del API;
         - opcional: los no autorizados de la web de mySatcom (lógica de Reproceso web);
         - v1.2: en un servidor Simphony, los cheques rechazados o sin respuesta (lógica del Revisor de Simphony);
         - v1.2: numeración o resolución por agotarse o vencer (antes de que deje de facturar).
         - v1.3: en el CAPS de Simphony (appsettings del Api Integraciones), fiscalDB.TRANSACCION_FE (TF_ESTADO 1/-1/6,
           Rechazado/Error, En proceso > 6 h) y las carpetas NoAuthorizedRequerimientosSAT / NoAuthorizedPayloads
           cruzadas con fiscalDB. Solo TF_ESTADO 1/-1 con el requerimiento completo se reenvía en el mismo OK
           (ProcesarComprobantesPendientes por TF_NUM: mismo número y clave, no gasta secuencial); el resto, a revisar.
    2. AGRUPA por causa (ID inválido, timeout del SP, rechazo del ente, nunca llegó, configuración...).
    3. PROPONE la corrección según el país:
         Ecuador: el mismo secuencial.   Costa Rica: rechazado por Hacienda -> consecutivo nuevo (Reemisión CR, testing
         primero).   Colombia: rechazado por la DIAN -> número nuevo; nunca llegó -> el mismo.   Bolivia: lo que nunca
         llegó al SIN va con el mismo número; lo rechazado se re-emite por la web (CUF nuevo, fechas selladas).
    4. VISTA PREVIA: tabla por causa con qué se hace y qué riesgo tiene. Nada se envía todavía.
    5. UN SOLO OK ("Aplicar N correcciones"): reenvía por el API (con su mismo número: el secuencial se pone, se envía,
       se verifica y se devuelve; o con número nuevo: avanza el secuencial), reprocesa lo de la web y deja el informe
       y el respaldo en la carpeta de datos.

Al final, «Correo para el cliente» (cierre.py) arma el correo de cierre con la causa raíz, lo que hizo Satcom, lo que
tiene que hacer el hotel y la evidencia en CSV (v1.2).

Lo que no se puede arreglar solo (configuración del emisor, ID mal en Opera, rechazos de contenido que el Doctor no
sabe corregir, números repetidos) queda en la lista "Para revisar" con la causa y qué hacer.

Seguridad: lee con NOLOCK; no escribe nada sin el OK; respeta el candado de solo lectura; las claves (BD, API, web)
solo viven en memoria y nunca se guardan.

Uso:
    python pendientes.py                    ventana
    python pendientes.py --ensayo [--dias 7] [--config RUTA]   imprime el plan (solo lectura)
"""
import argparse
import base64
import json
import os
import re
import sys
import zlib
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

VERSION = "1.3"                                          # 09/12/2026 (tickets de reprocesos): causas ventana_fecha y direccion_cr, TLS del ente cuenta como sin conexión. 09/12/2026 (tickets Zoho): causas cuis_bo y sin_detalles, folio_cero distingue timeout; la cadena se queda en 1.3 porque test_noche la fija. 07/12/2026: la cadena pasa a 1.3 (antes se dejaba en 1.2 por una prueba; prueba actualizada). Cambio 05/12/2026 (1.3): Simphony en el CAPS: fiscalDB y NoAuthorized* en Pendientes, reenvío por TF_NUM en el mismo OK (Julian 05/12: «reenviar los seguros, resto a revisar»). Antes: cambio 03/12/2026 (1.2.1, la cadena sigue en 1.2 porque una prueba la fija): también lee el portal mySatcom (errores, rechazos y recibidos sin respuesta hace 6 h), sin enviar solo. 1.2 02/12/2026 (noche): «¿Quedaron?» a los 1, 3 y 6 minutos del reenvío; seguimiento (nuevos / resueltos / días que lleva), informe HTML, firma; correo de cierre para el cliente (cierre.py). 1.1: blindaje (revisa justo antes de enviar, nunca sube un secuencial, devuelve enseguida, se detiene ante lo raro). 1.0: rediseño

try:
    import satcom_sesion as SS
except Exception:
    SS = None
try:
    import satcom_theme as ST
except Exception:
    ST = None
try:
    import avisos_ui as AV                               # n30: un solo estilo de aviso, deslumbrante
except Exception:
    AV = None

PAISES = OrderedDict([("EC", "Ecuador"), ("CR", "Costa Rica"), ("CO", "Colombia"), ("BO", "Bolivia")])
_ALIAS_PAIS = {"ECU": "EC", "ECUADOR": "EC", "CRI": "CR", "COSTARICA": "CR", "COL": "CO", "COLOMBIA": "CO",
               "BOL": "BO", "BOLIVIA": "BO", "PAN": "PA", "PANAMA": "PA"}

# ---- acciones (qué se hace con cada pendiente)
A_MISMO = "mismo"            # reenviar por el API con su mismo número (secuencial protegido)
A_NUEVO = "nuevo"            # reenviar por el API con número nuevo (avanza el secuencial)
A_WEB = "web"                # reproceso por la web de mySatcom (corrige el DTO con el Doctor)
A_CR = "reemision_cr"        # Costa Rica: consecutivo nuevo con Reemisión CR (testing primero)
A_OPERA = "opera"            # reenviar desde Opera (Folio History): nunca llegó a FLIP
A_PERFIL = "perfil_opera"    # corregir el perfil en Opera y reenviar
A_NO = "no_reenviar"         # el ente ya lo tiene / lo procesa
A_REVISAR = "revisar"        # a mano, con la causa y qué hacer
A_SIMPHONY = "simphony_tfnum"   # nuevo 1.3: Simphony, ProcesarComprobantesPendientes por TF_NUM (mismo número y clave)
AUTOMATICAS = (A_MISMO, A_NUEVO, A_WEB, A_SIMPHONY)     # cambio 1.3: + A_SIMPHONY

TITULO_ACCION = OrderedDict([
    (A_MISMO, "Reenviar con su mismo número"),
    (A_NUEVO, "Reenviar con número nuevo (avanza el secuencial)"),
    (A_WEB, "Reprocesar en la web de mySatcom"),
    (A_SIMPHONY, "Simphony: reenviar con su mismo número y clave (por TF_NUM)"),     # nuevo 1.3
    (A_CR, "Reemisión Costa Rica (consecutivo nuevo, testing primero)"),
    (A_OPERA, "Reenviar desde Opera (Folio History)"),
    (A_PERFIL, "Corregir el perfil en Opera y reenviar"),
    (A_NO, "No reenviar: el ente ya lo tiene"),
    (A_REVISAR, "Revisar a mano"),
])

# ---- causas, en orden de prioridad: (clave, título, patrón, llegó al ente)
CAUSAS = [
    # nuevo (HRSJ 03/12/2026): errores de los SP de FLIP (log_tramas_flip estado 3) que no llegan al ente ni toman número
    ("id_repetido", "id_apiclient repetido: el SP trae dos filas",
     r"subconsulta ha devuelto m[aá]s de un valor|subquery returned more than 1 value", False),
    # nuevo 1.4 (tickets Zoho 09/12/2026): CUIS de Bolivia, factura sin detalles; «Sin datos de resumen» con palabras de timeout es timeout
    ("cuis_bo", "Bolivia: CUIS del punto inválido o vencido (913)",
     r"\b913\b.{0,60}CUFD|CUFD.{0,60}\b913\b|CUIS.{0,40}(inv[aá]lid|vencid)|C[OÓ]DIGO [UÚ]NICO DE INICIO DE SISTEMA", False),
    ("sin_detalles", "La factura no tiene detalles",
     r"sin detalles|no tiene detalles|no devuelve detalles", False),
    # nuevo 1.4 (tickets de reprocesos 09/12/2026): control de fecha de reproceso (EC) y dirección inválida (CR)
    ("ventana_fecha", "Ecuador: reproceso fuera de la fecha permitida (venció la ventana de 24 h)",
     r"EmisoresNoValidaFechaProcesoEC|fecha de emisi[oó]n.{0,80}(anterior|no (est[aá] )?permit|fuera de|control|es diferente a la fecha de proceso)", False),
    ("direccion_cr", "Costa Rica: dirección del receptor inválida",
     r"direcci[oó]n.{0,80}inv[aá]lid|(provincia|cant[oó]n|distrito).{0,60}(inv[aá]lid|no (existe|v[aá]lid|corresponde))", True),
    ("folio_cero", "Sin datos de resumen (¿folio en cero o timeout del SP?)",
     r"(?is)^(?!.*(time\s*out|timed\s*out|tiempo de espera|Execution Timeout)).*Sin datos de resumen", False),
    ("timeout", "Timeout del SP o del API",
     r"time\s*out|timed\s*out|tiempo de espera|Execution Timeout|CommandTimeout|SqlException.*-2\b", False),
    ("conexion", "Sin conexión con el ente o el API",
     r"ErrorEnvio|ErrorConexion|no se pudo conectar|servicio no disponible|connection|trust relationship|SSL/TLS|"
     r"conexi[oó]n|\b50[234]\b|unreachable|desconexi[oó]n", False),       # Sara r4: Colombia Error/ErrorEnvio/cola = mismo
    ("identificacion", "Identificación del receptor inválida",
     r"identificaci[oó]n.{0,40}inv[aá]lid|n[uú]mero de identificaci|tipo de identificaci|"
     r"(NIT|RUC|c[eé]dula|DNI|pasaporte).{0,30}(inv[aá]lid|incorrect|no v[aá]lid)", False),
    ("secuencia", "Error al asignar el número", r"secuencia|secuencial|consecutivo|rango.{0,20}(agotad|venc)|rango de numeraci", False),
    ("validacion", "El JSON o la trama no pasó la validación",
     r"json validation|validaci[oó]n|estructura|schema|cvc-|deserializ|formato", False),
    ("rechazo", "Rechazado por el ente fiscal",
     r"rechaz|no\s*autoriz|noautoriz|devuelt|observad|status\s*(code)?\s*[:=]?\s*99\b|\bRegla\s*:\s*\w+|denegad",
     True),                                                  # Sara r4: Colombia StatusCode 99 / «Regla: XXX» = la DIAN lo rechazó
]

# v1.2: estados que Satcom.Servicio.Pendientes reintenta solo (Sara r3) o que mySatcom tiene en cola: reenviarlos
# encima del reintento lo manda dos veces. Se espera HORAS_REINTENTO; si sigue igual, se trata como sin conexión.
REINTENTO_AUTO = r"ErrorEnvio\w*Autorizador|ErrorConexion\w*Autorizador|RecibidoMySatcom|\ben cola\b"
HORAS_REINTENTO = 6
MAX_INTENTOS = 3              # v1.2: si ya falló esto veces, reenviarlo igual no ayuda: a revisar

# tipos del Conciliador que no son errores de envío
TIPOS_REVISAR = {
    "NUMERO REPETIDO": "Dos folios con el mismo número fiscal: confirmar cuál quedó bien antes de tocar nada.",
    "FOLIO DOBLE": "El folio quedó bien con dos números: posible factura duplicada (anular una con nota de crédito).",
    "SOBRE EL SIGUIENTE": "Hay comprobantes con número igual o mayor al siguiente: la próxima factura va a chocar. "
                          "Subir el secuencial por encima del mayor emitido.",
    "FUERA DE RANGO": "Números fuera del rango de la resolución: pedir/configurar la resolución nueva.",
    "HUECO": "Números sin comprobante en la serie (consumidos por otro canal o por un envío que falló).",
    "PENDIENTE": "Sin estado hace horas: revisar que EnvioTramas y el servicio del API estén corriendo.",
    "POR VENCER": "La numeración o la resolución del punto se acaba pronto: pedir y configurar la nueva ANTES de que "
                  "deje de facturar (en Colombia la resolución la pide el cliente a la DIAN).",
}
DIAS_AVISO_RANGO = 20         # v1.2: avisar si al ritmo actual el rango se acaba en menos de esto
DIAS_AVISO_FECHA = 30         # v1.2: avisar si la resolución vence en menos de esto


# n32 (Giardini, factura 000035763): «La diferencia entre el total de la factura ($273.06) y el total de formas de pago
# ($325.50) es de $52.44, excediendo la tolerancia máxima permitida ($5.00). [Mensaje SRI:] 52-ERROR:ERROR EN DIFERENCIAS»
DIFERENCIAS_PAGO = r"total de formas de pago|tolerancia m[aá]xima permitida|ERROR EN DIFERENCIAS"


def diferencia_pago(mensaje):
    """(total_factura, total_pagos, diferencia) leídos del mensaje, o None. La diferencia se calcula si no viene."""
    msg = str(mensaje or "")
    def n(x):
        try:
            return round(float(x.replace(",", "")), 2)
        except (TypeError, ValueError, AttributeError):
            return None
    m = re.search(r"total de la factura\s*\(\s*\$?\s*([\d.,]+)\s*\).{0,40}?formas de pago\s*\(\s*\$?\s*([\d.,]+)\s*\)", msg, re.I)
    if not m or n(m.group(1)) is None or n(m.group(2)) is None:
        return None
    tot, pag = n(m.group(1)), n(m.group(2))
    d = re.search(r"es de\s*\$?\s*([\d.,]+)", msg, re.I)
    dif = n(d.group(1)) if d else None
    return tot, pag, dif if dif is not None else round(abs(pag - tot), 2)


def explicar_diferencias(mensaje, pais):
    """La explicación del SRI 52 / diferencias con el pago: las dos causas posibles y la diferencia ($)."""
    dp = diferencia_pago(mensaje)
    cifra = ("El total de la factura ($%.2f) no cuadra con las formas de pago ($%.2f): diferencia $%.2f. " % dp) if dp else \
        "El total de la factura no cuadra con las formas de pago. "
    return (cifra + "Dos posibilidades: (1) falta un cargo en Detalles (un TrxCode de Opera sin grupo: revisar el Mapa de "
            "buckets) y el pago está bien: se suma el cargo al detalle, NO se baja el total ni el pago; (2) el "
            "TotalComprobante quedó mal: TotalComprobante = TotalConImpuestos. Abrir la trama en el Doctor: dice cuál "
            "es y lo corrige." + (" Ecuador: se reenvía con el MISMO secuencial." if pais == "EC" else ""))


def pais_de(v):
    """'EC', 'ECU', 'Ecuador' -> 'EC'. '' si no se sabe."""
    t = re.sub(r"[^A-Z]", "", str(v or "").upper())
    if t in PAISES or t == "PA":
        return t
    return _ALIAS_PAIS.get(t, t[:2] if t[:2] in PAISES else "")


def clasificar(mensaje, estado=""):
    """(clave, título, llegó_al_ente) de un mensaje de error. Primero lo que sabe el Doctor (no reenviar, configuración)."""
    msg = str(mensaje or "")
    try:
        import doctor_tramas as DR
    except Exception:
        DR = None
    if DR and msg and hasattr(DR, "cr_consecutivo_usado"):    # Hacienda CR: el consecutivo no se reutiliza
        otro = DR.cr_consecutivo_usado(msg)
        if otro is not None:
            if otro:
                return "cr_consec_otro", "Consecutivo ya usado en Hacienda y otro error", True
            return "cr_consec_usado", "Consecutivo ya usado en Hacienda: reemitir con uno nuevo", True
    if DR and msg:
        alto = getattr(DR, "no_reenviar", lambda m: None)(msg)
        if alto:
            return "ya_en_ente", "El ente ya lo tiene o lo está procesando", True
        conf = getattr(DR, "requiere_config", lambda m: None)(msg)
        if conf:
            return "config", "Configuración del emisor (firma, licencia, XSLT, secuencial)", False
    if re.search(DIFERENCIAS_PAGO, msg, re.I):            # n32: SRI 52 / mySatcom: el total no cuadra con el pago
        return "diferencias_pago", "El total no cuadra con las formas de pago", True
    if re.search(r"firma\s+electr|certificado|\.p12\b|licencia|PendienteValidacion", msg, re.I):
        return "config", "Configuración del emisor (firma, licencia, XSLT, secuencial)", False
    if re.search(REINTENTO_AUTO, msg, re.I):            # v1.2: Sara r3, el servicio de pendientes lo reintenta solo
        return "reintento_auto", "En cola o reintento automático de mySatcom", False
    if str(estado).strip() == "3" and not msg.strip():
        return "secuencia", "Error al asignar el número", False
    for clave, titulo, patron, llego in CAUSAS:
        if msg and re.search(patron, msg, re.I):
            return clave, titulo, llego
    if not msg.strip():
        return "sin_mensaje", "Error sin mensaje", False
    return "otro", "Otro error", False


def causa_doctor(mensaje):
    """n31: (causa, acción, fix) específicas del catálogo del Doctor (reglas_pais.json incluido, sin los genéricos)
    para un mensaje, o None. Ej.: Bolivia «… expected: 'usuario'» -> el CAJERO llegó vacío."""
    msg = str(mensaje or "")
    try:
        import doctor_tramas as DR
    except Exception:
        return None
    genericos = {g[0] for g in getattr(DR, "_GENERICOS", [])}
    for patron, causa, accion, _fix in DR.MENSAJES:
        if patron in genericos:
            continue
        try:
            if msg and re.search(patron, msg, re.I):
                return causa, accion, _fix
        except re.error:
            continue
    return None


def regla_pais(pais, causa, llego, tiene_numero=True, origen="bd"):
    """(acción, explicación) según el país y si el documento llegó al ente. No inventa: lo que no sabe, a revisar."""
    nombre = PAISES.get(pais, pais or "país sin identificar")
    if causa == "ya_en_ente":
        return A_NO, "El ente ya tiene o procesa el documento: reenviarlo lo duplica. Consultar su estado."
    if causa == "cr_consec_usado":
        return A_CR, ("Hacienda ya tiene ese consecutivo y la numeración no se puede reutilizar (aviso oficial de "
                      "Hacienda): lo único es reemitir con consecutivo nuevo. Adelantar el secuencial y volver a cargar "
                      "la factura (Reemisión CR, testing primero). Nunca reenviar con el mismo número.")
    if causa == "cr_consec_otro":
        return A_CR, ("Hacienda ya tiene ese consecutivo y además trae otro error: corregir ese otro error y reemitir "
                      "con consecutivo nuevo (Reemisión CR, testing primero). El número viejo no se reutiliza.")
    if causa == "config":
        return A_REVISAR, "Falla de configuración (no del documento): corregirla primero y luego reprocesar."
    if causa == "diferencias_pago":                      # n32: nunca automático (ec_total bajaría el total)
        return A_REVISAR, explicar_diferencias("", pais)
    if causa == "id_repetido":                           # nuevo (HRSJ 03/12/2026)
        return A_OPERA, ("El id_apiclient de este envío ya lo usó otro folio de otra fecha: los SP leen flip_* solo por "
                         "ese id y traen dos filas. No es del SP ni toma número: reenviar el folio desde Opera (Cashiering > "
                         "Folio History) y escalar a Satcom (API.OFIS.FLIP repite el id). Ver en Diagnóstico de SP.")
    if causa == "cuis_bo":                               # nuevo 1.4 (tickets Zoho 09/12/2026)
        return A_REVISAR, ("Bolivia 913: el CUIS del punto de venta es inválido o venció, por eso el SIN no da el CUFD. "
                           "Reenviar antes de arreglar el CUIS no sirve: registrar un CUIS válido para ese punto y "
                           "luego reprocesar lo pendiente del punto con fecha de emisión actualizada.")
    if causa == "ventana_fecha":                         # nuevo 1.4 (tickets de reprocesos 09/12/2026)
        return A_REVISAR, ("Ecuador: mySatcom no crea comprobantes con fecha anterior a hoy (control EmisoresNoValidaFechaProcesoEC, "
                           "6.5.2/6.5.3). Primero consultar al SRI: si ya lo autorizó, no hay nada que reprocesar. Si no, cambiar la "
                           "fecha de emisión a hoy y borrar la clave de acceso, o pedir a Satcom que habilite ese emisor y esa fecha. "
                           "Nunca reenviarlo tal cual: vuelve a fallar.")
    if causa == "direccion_cr":                          # nuevo 1.4
        if pais == "CR":
            return A_CR, ("Hacienda rechazó la dirección del receptor (provincia, cantón o distrito). Corregirla o dejarla vacía y "
                          "reemitir con consecutivo nuevo (Reemisión CR, testing primero). Nunca reenviar con el mismo número.")
        return A_REVISAR, "Rechazo por dirección del receptor: revisar el país antes de reemitir."
    if causa == "sin_detalles":                          # nuevo 1.4
        return A_REVISAR, ("La factura sale sin líneas: casi siempre un TrxCode de ESE folio no tiene bucket. Abrirla en "
                           "Diagnóstico de SP (parte detalles) y revisar el Mapa de buckets. No se sube sin líneas.")
    if causa == "folio_cero":                            # nuevo (HRSJ 03/12/2026); 1.4: también puede ser timeout del SP
        return A_REVISAR, ("Abrir el folio en Diagnóstico de SP: si es un folio en cero (flip_totalinfo.grossamount = 0) "
                           "no hay nada que facturar y no se reprocesa; si tenía cargos, puede ser que el SP tardó y "
                           "cortó por timeout (ver los segundos de cada SP) o que no encontró los cargos (buckets/SP). "
                           "Si fue timeout, reenviar desde la BD con el mismo número y fecha de emisión.")
    if causa == "identificacion":
        return A_PERFIL, ("Corregir el tipo o número de identificación en el perfil de Opera (sin guiones ni puntos; "
                          "extranjero con pasaporte) y reenviar el folio.")
    if causa == "secuencia":
        return A_REVISAR, "Revisar el consecutivo del punto (rango, siguiente número) antes de reenviar."
    if origen == "web":
        if pais == "CO" and llego:                        # la DIAN lo rechazó: va con número nuevo, no se reprocesa igual
            return A_REVISAR, "Colombia: la DIAN lo rechazó; corregir y re-emitir con número nuevo (no reprocesar igual)."
        if pais not in PAISES:
            return A_REVISAR, "País no identificado: revisarlo antes de reprocesar."
        if pais == "CR":
            return A_CR, "Costa Rica: Hacienda no permite reprocesar; va con consecutivo nuevo (testing primero)."
        return A_WEB, "Se baja el DTO, el Doctor lo corrige si hace falta y se carga/reprocesa en la web."
    if not tiene_numero:
        if causa not in ("timeout", "conexion", "sin_mensaje") or pais not in PAISES:   # v1.1: ante la duda, no
            return A_REVISAR, "Sin número y con un error que reenviar no arregla (o país desconocido): revisarlo."
        return A_NUEVO, "Nunca tuvo número: al reenviarlo el API le da el siguiente (es su primera emisión)."
    if not llego:                                         # no llegó al ente: el número sigue libre para ese documento
        if causa == "validacion":
            return A_REVISAR, "La trama no pasó la validación: reenviarla igual falla otra vez. Revisar el JSON."
        if causa == "otro" or pais not in PAISES:
            return A_REVISAR, "No se sabe si llegó al ente: revisarlo antes de reenviar."
        return A_MISMO, "%s: no llegó al ente, se reenvía con el mismo número." % nombre
    # rechazado por el ente
    if pais == "EC":
        return A_REVISAR, ("Ecuador: se reusa el mismo secuencial, pero primero hay que corregir el dato que rechazó el "
                           "SRI (en Opera o en la trama).")
    if pais == "CR":
        return A_CR, "Costa Rica: Hacienda no permite reprocesar; va con consecutivo nuevo (testing primero)."
    if pais == "CO":
        return A_REVISAR, ("Colombia: la DIAN lo rechazó; corregir el dato y reenviar con número nuevo "
                           "(avanza el secuencial).")
    if pais == "BO":
        return A_REVISAR, "Bolivia: el SIN lo rechazó; se re-emite por la web (número y CUF nuevos, fechas selladas)."
    return A_REVISAR, "Rechazado por el ente y el país no está identificado: revisarlo."


def riesgos(accion):
    """Lo que no se puede deshacer de una acción automática."""
    return {A_MISMO: ("produccion",), A_NUEVO: ("produccion", "secuencial"), A_WEB: ("produccion",),
            A_SIMPHONY: ("produccion",)}.get(accion, ())             # cambio 1.3: Simphony por TF_NUM


def _horas_desde(fecha, ahora=None):
    """Horas desde 'YYYY-MM-DD HH:MM[:SS]' (o 'dd/mm/yyyy ...'). None si no se entiende."""
    t = str(fecha or "").strip()[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
                "%Y-%m-%d", "%d/%m/%Y"):
        try:
            d = datetime.strptime(t[:len(datetime(2000, 1, 1).strftime(fmt))], fmt)
            return ((ahora or datetime.now()) - d).total_seconds() / 3600.0
        except ValueError:
            continue
    return None


def pendiente(origen, tipo, mensaje="", estado="", pais="", **k):
    """Un pendiente con su causa y la acción propuesta."""
    p = dict(origen=origen, tipo=tipo, mensaje=str(mensaje or "")[:400], estado=str(estado or ""), pais=pais_de(pais),
             id=str(k.pop("id", "") or ""), id_externo=str(k.pop("id_externo", "") or ""),
             numero=str(k.pop("numero", "") or ""), bill=str(k.pop("bill", "") or ""),
             hotel=str(k.pop("hotel", "") or ""), fecha=str(k.pop("fecha", "") or "")[:19], serie=str(k.pop("serie", "") or ""))
    p.update(k)
    if tipo in TIPOS_REVISAR:
        p.update(causa=tipo.lower().replace(" ", "_"), titulo_causa=tipo.capitalize(), llego=None,
                 accion=A_REVISAR, explicacion=TIPOS_REVISAR[tipo])
    elif tipo.startswith("SIMPHONY"):                    # v1.2: cheques de Simphony (Revisor de Simphony)
        if k.get("faltan"):
            causa, titulo = "mapeo", "Forma de pago, impuesto o cargo sin mapeo en Satcom.POS.API"
        elif tipo.endswith("SIN RESPUESTA"):
            causa, titulo = "sin_respuesta_pos", "Satcom.POS.API no contestó a Harmony"
        else:
            causa, titulo, _l = clasificar(mensaje, estado)
        p.update(causa=causa, titulo_causa=titulo, llego=None, accion=A_REVISAR,
                 explicacion=k.get("que_hacer") or "Revisar el cheque con el Revisor de Simphony.")
    elif tipo == "NO LLEGO A FLIP" and k.get("confirmado") is False:
        p.update(causa="no_llego_posible", titulo_causa="BillNo salteado (sin confirmar)", llego=False, accion=A_REVISAR,
                 explicacion="No está en log_tramas_flip y no se pudo confirmar con el API: puede ser un bill no fiscal. "
                             "Verlo en Opera; si debía facturar, reenviarlo desde Folio History.")
    elif tipo == "NO LLEGO A FLIP":
        p.update(causa="no_llego", titulo_causa="Nunca llegó a FLIP", llego=False, accion=A_OPERA,
                 explicacion="El folio no está en log_tramas_flip: reenviarlo desde Opera (Cashiering > Folio History).")
    else:
        causa, titulo, llego = clasificar(mensaje, estado)
        if causa == "reintento_auto":
            if _horas_desde(p["fecha"]) is not None and _horas_desde(p["fecha"]) < HORAS_REINTENTO:
                p.update(causa=causa, titulo_causa=titulo, llego=False, accion=A_NO,
                         explicacion="mySatcom lo tiene en cola o lo reintenta solo: no se reenvía encima. Si en %d "
                                     "horas sigue igual, aparece para reenviar." % HORAS_REINTENTO)
                p["riesgos"] = []
                return p
            causa, titulo = "conexion", "Sin conexión con el ente o el API (el reintento automático no lo resolvió)"
        accion, expl = regla_pais(p["pais"], causa, llego, tiene_numero=bool(p["numero"]) or tipo != "SIN NUMERO",
                                  origen=origen)
        if causa == "diferencias_pago":                  # n32: con la diferencia leída del mensaje
            expl = explicar_diferencias(mensaje, p["pais"])
            titulo = "No cuadra con las formas de pago: falta un cargo en Detalles o TotalComprobante mal"
        if causa == "validacion" and accion in (A_REVISAR, A_WEB):   # n31: si el Doctor sabe qué dato falta, decirlo
            doc = causa_doctor(mensaje)
            if doc and (accion == A_REVISAR or not doc[2]):         # sin corrección automática: se llena a mano
                titulo, expl, accion = doc[0].split(". ")[0].rstrip(".") + ".", doc[1], A_REVISAR
        if causa == "cr_consec_otro":                    # que se vea QUÉ corregir
            import doctor_tramas as DR
            expl = "Corregir primero: «%s». Luego %s" % (DR.cr_consecutivo_usado(mensaje)[:160],
                                                         "adelantar el secuencial y reemitir con consecutivo nuevo "
                                                         "(Reemisión CR, testing primero); el número viejo no se reutiliza.")
        p.update(causa=causa, titulo_causa=titulo, llego=llego, accion=accion, explicacion=expl)
    p["riesgos"] = list(riesgos(p["accion"]))
    return p


# --------------------------------------------------------------------------
# Detección (sin BD: funciones puras que se prueban con listas)
# --------------------------------------------------------------------------
def de_conciliacion(res, filas):
    """Pendientes desde el resultado de conciliador.conciliar y las filas que leyó."""
    ultimo = {}
    for f in sorted(filas, key=lambda x: str(x.get("fecha_in") or "")):
        ultimo[str(f.get("id_externo") or f.get("id") or "")] = f
    fallos = Counter(str(f.get("id_externo") or "") for f in filas
                     if f.get("id_externo") and str(f.get("estado") or "").strip() in ("2", "3"))
    out = []
    for h in res.get("hallazgos", []):
        f = ultimo.get(h.get("id_externo", ""), {}) if h.get("id_externo") and "," not in h["id_externo"] else {}
        tipo = h["tipo"]
        if tipo in ("POR REPROCESAR", "SIN NUMERO"):
            out.append(pendiente("bd", tipo, f.get("detalle_proceso") or h.get("detalle", ""), f.get("estado", ""),
                                 f.get("pais", ""), id=f.get("id", ""), id_externo=h.get("id_externo", ""),
                                 numero=f.get("numero_comprobante") or h.get("numero", ""), bill=f.get("bill", ""),
                                 fecha=f.get("fecha_in", ""), serie=h.get("serie", ""), tipo_doc=f.get("tipo", "")))
            n = fallos.get(h.get("id_externo", ""), 0)
            if n >= MAX_INTENTOS and out[-1]["accion"] in (A_MISMO, A_NUEVO):
                out[-1].update(accion=A_REVISAR, riesgos=[], intentos=n,
                               explicacion="Ya falló %d veces: reenviarlo igual no lo arregla (folio con muchos cargos, "
                                           "bloqueos en log_tramas_flip o un dato malo). Revisar la causa primero." % n)
        else:
            out.append(pendiente("bd", tipo, h.get("detalle", ""), "", f.get("pais", ""), id=f.get("id", ""),
                                 id_externo=h.get("id_externo", ""), numero=h.get("numero", ""), serie=h.get("serie", ""),
                                 fecha=f.get("fecha_in", ""), bill=h.get("id_externo", "") if tipo == "NO LLEGO A FLIP" else ""))
    return out


def cabecera(trama, tope=8000):
    """{hotel, bill, pais, nit, terminal, tipo} leyendo solo el comienzo del JSON de la trama. {} si no se puede."""
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", str(trama or "")) + "==")
    except (ValueError, TypeError):
        return {}
    texto = ""
    for datos in (raw[4:], raw):
        try:
            texto = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(datos, tope).decode("utf-8", "replace")
            break
        except zlib.error:
            continue
    out = {}
    for k, campo in (("hotel", "HotelCode"), ("bill", "BillNo"), ("pais", "CountryCode"), ("nit", "PropertyTaxNumber"),
                     ("terminal", "TerminalId"), ("tipo", "FolioType"), ("fecha", "BusinessDate")):
        m = re.search(r'"%s"\s*:\s*"?([^",}]*)"?' % campo, texto)
        if m and m.group(1).strip():
            out[k] = m.group(1).strip()
    return out


def huecos_bill(bills, max_salto=30):
    """{hotel: [bills que faltan]} entre bills consecutivos de cada hotel. Un salto grande no cuenta (otro rango)."""
    por_hotel = defaultdict(set)
    for hotel, bill in bills:
        if str(bill).strip().isdigit():
            por_hotel[str(hotel or "")].add(int(bill))
    out = OrderedDict()
    for hotel in sorted(por_hotel):
        nums, faltan = sorted(por_hotel[hotel]), []
        for a, b in zip(nums, nums[1:]):
            if 1 < b - a <= max_salto:
                faltan.extend(range(a + 1, b))
        if faltan:
            out[hotel] = faltan
    return out


def _fecha_fin(v):
    t = str(v or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def por_vencer(filas, secs, dias=7, hoy=None):
    """v1.2: avisos ANTES de que falle: rango de numeración por agotarse (al ritmo de los últimos 'dias') y resolución
    por vencer o vencida (SecuenciaFin / FechaFin de la tabla de secuenciales). Solo lectura. Devuelve pendientes."""
    import conciliador as CC
    hoy = hoy or datetime.now().date()
    usados = defaultdict(set)
    for f in filas or []:
        serie, n = CC.numero_partes(f.get("numero_comprobante"))
        if n is None or not serie:
            continue
        s = CC._sec_de_serie(serie, secs or [], CC.tipo_doc(f.get("tipo")))
        if s is not None:
            usados[str(s.get("llave"))].add(n)
    out = []
    for s in secs or []:
        llave, etq = str(s.get("llave")), " ".join(str(x) for x in (s.get("Prefijo") or "", s.get("Resolucion") or "")
                                                    if x).strip() or "fila %s" % s.get("llave")
        avisos = []
        try:
            fin, sig = int(s.get("SecuenciaFin")), int(s.get("valor"))
            if fin <= 0:                                  # 1.2.1: fin 0 o vacío = punto sin rango (CR, PA, EC): no avisa
                raise ValueError("sin rango")
            quedan = fin - sig + 1
            ritmo = len(usados.get(llave, ())) / float(max(int(dias or 1), 1))
            if quedan <= 0:
                avisos.append("rango AGOTADO (fin %d, siguiente %d)" % (fin, sig))
            elif ritmo > 0 and quedan / ritmo < DIAS_AVISO_RANGO:
                avisos.append("quedan %d números (~%d días al ritmo de %.0f por día)" % (quedan, quedan / ritmo, ritmo))
        except (TypeError, ValueError):
            pass
        ff = _fecha_fin(s.get("FechaFin"))
        if ff and ff.year < 1900:                         # 1.2.1: 01/01/0001 = fecha vacía del sistema, no vencimiento
            ff = None
        if ff and ff < hoy:
            avisos.append("resolución VENCIDA el %s" % ff.strftime("%d/%m/%Y"))
        elif ff and (ff - hoy).days < DIAS_AVISO_FECHA:
            avisos.append("resolución vence el %s (en %d días)" % (ff.strftime("%d/%m/%Y"), (ff - hoy).days))
        if avisos:
            out.append(pendiente("bd", "POR VENCER", "; ".join(avisos), "", "", serie=etq, sec_llave_aviso=llave))
    return out


DIAS_AVISO_FIRMA = 30         # v1.2: firma electrónica (.p12) que vence en menos de esto


def leer_firmas(conn):
    """v1.2 (Sara r5, sin confirmar): sat_catalogo.dbo.sc_firma_emisor (fe_id_emisor, fe_fecha_expiracion). Solo lee esas
    dos columnas (nunca la firma ni su clave). Primero confirma que existan; si no, [] (no se adivina)."""
    RP = _rp()
    _, cols = RP.consultar(conn, "sat_catalogo", "SELECT LOWER(name) FROM sys.columns WHERE object_id = "
                           "OBJECT_ID('dbo.sc_firma_emisor')")
    cols = {str(c[0]) for c in cols}
    col = columna_vence_firma(cols)                    # cambio 03/12/2026: en el lab es fe_fecha_vigencia_firma
    if "fe_id_emisor" not in cols or not col:
        return []
    _, rows = RP.consultar(conn, "sat_catalogo", "SELECT fe_id_emisor, [%s] FROM dbo.sc_firma_emisor "
                           "WITH (NOLOCK)" % col)
    mejor = {}                                         # cambio: una firma vieja no tapa la renovada (la más lejana)
    for r in rows:
        e, v = str(r[0]), r[1]
        if v is not None and (e not in mejor or str(v) > str(mejor[e])):
            mejor[e] = v
    return [dict(emisor=e, vence=v) for e, v in mejor.items()]


def columna_vence_firma(cols):
    """nuevo 03/12/2026: la columna de vencimiento de sc_firma_emisor cambia por versión
    (fe_fecha_expiracion según Sara, fe_fecha_vigencia_firma en el lab). Preferidas primero; luego cualquier
    fe_fecha_* con expira/vigencia/vence. None si no hay (no se adivina más)."""
    cols = {str(c).lower() for c in cols}
    for c in ("fe_fecha_expiracion", "fe_fecha_vigencia_firma", "fe_fecha_vencimiento"):
        if c in cols:
            return c
    for c in sorted(cols):
        if c.startswith("fe_fecha") and re.search(r"expira|vigencia|vence|vencim", c):
            return c
    return None


def avisos_firma(firmas, hoy=None, dias_aviso=DIAS_AVISO_FIRMA):
    """[(nivel, emisor, texto)] de firmas vencidas o por vencer. nivel: VENCIDA / POR VENCER / OK."""
    hoy = hoy or datetime.now().date()
    out = []
    for f in firmas or []:
        v = f.get("vence")
        d = v.date() if isinstance(v, datetime) else (v if hasattr(v, "year") else _fecha_fin(v))
        if not d:
            continue
        faltan = (d - hoy).days
        if faltan < 0:
            out.append(("VENCIDA", f.get("emisor", ""), "firma electrónica VENCIDA el %s: no se puede firmar nada" %
                        d.strftime("%d/%m/%Y")))
        elif faltan < dias_aviso:
            out.append(("POR VENCER", f.get("emisor", ""), "firma electrónica vence el %s (en %d días)" % (
                d.strftime("%d/%m/%Y"), faltan)))
        else:
            out.append(("OK", f.get("emisor", ""), "firma vigente hasta el %s" % d.strftime("%d/%m/%Y")))
    return out


def agrupar(pendientes):
    """[dict(accion, causa, pais, titulo, cantidad, items, explicacion)] ordenado: automáticas primero."""
    g = OrderedDict()
    for p in pendientes:
        k = (p["accion"], p["causa"], p["pais"]) + ((p["titulo_causa"],) if p["causa"] == "validacion" else ())   # n31
        x = g.setdefault(k, dict(accion=p["accion"], causa=p["causa"], pais=p["pais"], titulo=p["titulo_causa"],
                                 explicacion=p["explicacion"], items=[]))
        x["items"].append(p)
    orden = list(TITULO_ACCION)
    out = sorted(g.values(), key=lambda x: (orden.index(x["accion"]), x["pais"], -len(x["items"])))
    for x in out:
        x["cantidad"] = len(x["items"])
    return out


def resumen_riesgo(pendientes):
    """Texto del único OK: qué se envía a producción y qué secuenciales avanzan."""
    auto = [p for p in pendientes if p["accion"] in AUTOMATICAS]
    c = Counter(p["accion"] for p in auto)
    lineas = []
    if c[A_MISMO]:
        lineas.append("%d se reenvían a PRODUCCIÓN con su mismo número (el secuencial se pone, se usa y se devuelve)."
                      % c[A_MISMO])
        lineas.append("   Mientras se reenvía cada uno, su punto queda unos segundos en el número viejo: mejor con poca "
                      "actividad en caja. Ante cualquier resultado raro se detiene todo.")
    if c[A_NUEVO]:
        lineas.append("%d se envían a PRODUCCIÓN con número nuevo: AVANZA el secuencial de su punto." % c[A_NUEVO])
    if c[A_WEB]:
        lineas.append("%d se corrigen y reprocesan en la web de mySatcom (PRODUCCIÓN)." % c[A_WEB])
    if c[A_SIMPHONY]:                                    # nuevo 1.3
        lineas.append("%d de Simphony se reenvían a PRODUCCIÓN por el Api Integraciones con su mismo número y clave "
                      "(por TF_NUM: no gasta secuencial). Antes de cada uno se vuelve a leer la fila; ante cualquier "
                      "resultado raro se detiene todo." % c[A_SIMPHONY])
    return auto, lineas


def informe(pendientes, resultados=None):
    """Texto del informe (para el respaldo y para copiar)."""
    out = ["Pendientes %s · %s" % (VERSION, datetime.now().strftime("%Y-%m-%d %H:%M")), ""]
    for g in agrupar(pendientes):
        out.append("== %s · %s · %s (%d)" % (TITULO_ACCION[g["accion"]], g["titulo"], PAISES.get(g["pais"], g["pais"] or "?"),
                                             g["cantidad"]))
        out.append("   " + g["explicacion"])
        for p in g["items"][:200]:
            r = (resultados or {}).get(_llave(p), "")
            out.append("   %-12s %-22s %-10s %s%s" % (p["bill"] or p["id_externo"], p["numero"][:22], p["fecha"][:10],
                                                     p["mensaje"][:90], ("  ->  " + r) if r else ""))
        out.append("")
    return "\n".join(out)


def _llave(p):
    return "|".join((p["origen"], p["id"], p["id_externo"], p["numero"], p["bill"], p["tipo"]))


def veredicto_folio(intentos):
    """v1.2 (para «Buscar folio»): cómo quedó UN folio mirando todos sus intentos en log_tramas_flip.
    intentos: [{estado ('1'/'2'/'3' o SUCCESS/ERROR), mensaje, fecha, numero, pais}]. Devuelve una frase corta."""
    if not intentos:
        return ""
    ok = lambda e: str(e or "").strip().upper() in ("1", "SUCCESS")
    orden = sorted(intentos, key=lambda x: str(x.get("fecha") or ""))
    buenos = [x for x in orden if ok(x.get("estado"))]
    nums_ok = sorted({str(x.get("numero") or "") for x in buenos if x.get("numero")})
    n = len(orden)
    if len(nums_ok) > 1:
        return ("OJO: quedó bien DOS veces con números distintos (%s): posible factura duplicada; anular una con nota "
                "de crédito." % ", ".join(nums_ok))
    if buenos:
        x = buenos[-1]
        extra = " Los %d intentos con error anteriores ya no importan: no reenviar." % (n - len(buenos)) \
            if n > len(buenos) else ""
        return "Quedó bien el %s con el número %s.%s" % (str(x.get("fecha") or "")[:16], x.get("numero") or "?", extra)
    ult = orden[-1]
    if not str(ult.get("estado") or "").strip():
        return "Sin respuesta todavía (%d intento(s)): revisar que EnvioTramas y el servicio del API estén corriendo." % n
    p = pendiente("bd", "POR REPROCESAR" if ult.get("numero") else "SIN NUMERO", ult.get("mensaje", ""),
                  "2", ult.get("pais", ""), numero=ult.get("numero", ""), fecha=ult.get("fecha", ""))
    if n >= MAX_INTENTOS and p["accion"] in (A_MISMO, A_NUEVO):
        return "No quedó bien: %d intentos, último «%s». Reenviarlo igual no lo arregla: revisar la causa primero." % (
            n, p["titulo_causa"])
    return "No quedó bien (%d intento(s)). Causa: %s. Qué hacer: %s%s" % (
        n, p["titulo_causa"], TITULO_ACCION[p["accion"]],
        " (desde «Pendientes», con un solo OK)." if p["accion"] in AUTOMATICAS else ". " + p["explicacion"])


# --------------------------------------------------------------------------
# Con la BD (lectura) y el API
# --------------------------------------------------------------------------
def _rp():
    import reprocesador_tramas as RP
    return RP


def config_del_perfil():
    try:
        cfg = SS.perfil().get("config", "") if SS else ""
    except Exception:
        cfg = ""
    return cfg if cfg and os.path.isfile(cfg) else ""


def leer_config(ruta):
    """(conexión BD, datos API) del mySatcom.config. Lanza ValueError si no se puede usar."""
    if not ruta or not os.path.isfile(ruta):
        raise ValueError("No encuentro el mySatcom.config (%s). Elígelo en Conexión." % (ruta or "sin ruta"))
    c = _rp().leer_mysatcom_config(ruta)
    if c.get("encriptado"):
        raise ValueError("La cadena de conexión del mySatcom.config está encriptada: escribe servidor, usuario y clave.")
    if not c.get("conn"):
        raise ValueError("El mySatcom.config no trae cadena de conexión (Transaccional).")
    return c["conn"], c.get("api") or {}


def bills_de_bd(conn, dias=7, top=20000):
    """[(hotel, bill, fecha, pais, nit)] de log_tramas_flip leyendo solo la cabecera de cada trama."""
    RP = _rp()
    _, rows = RP.consultar(conn, "sat_logging", "SELECT TOP (%d) [trama], [fecha_in] FROM [dbo].[log_tramas_flip] WITH (NOLOCK)"
                           " WHERE [fecha_in] >= DATEADD(day, -%d, GETDATE()) ORDER BY [fecha_in] DESC" % (int(top), int(dias)))
    out = []
    for trama, fecha in rows:
        c = cabecera(trama)
        if c.get("bill"):
            out.append((c.get("hotel", ""), c["bill"], str(fecha or ""), c.get("pais", ""), c.get("nit", "")))
    return out


def trama_de(conn, id_fila):
    RP = _rp()
    _, rows = RP.consultar(conn, "sat_logging", "SELECT [trama] FROM [dbo].[log_tramas_flip] WITH (NOLOCK) WHERE [id] = ?",
                           (id_fila,))
    if len(rows) != 1:
        raise ValueError("No encuentro la fila %s en log_tramas_flip" % id_fila)
    return rows[0][0]


def ya_emitido(conn, id_externo):
    """True si el folio ya tiene un intento procesado (estado 1) en log_tramas_flip: no se reenvía."""
    if not id_externo:
        return False
    _, rows = _rp().consultar(conn, "sat_logging", "SELECT COUNT(*) FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                              "WHERE [id_externo] = ? AND CAST([estado] AS varchar(20)) = '1'", (id_externo,))
    return bool(rows and rows[0][0])


def motivo_para_no_enviar(conn, p):
    """v1.1: lo que se revisa JUSTO antes de enviar (la BD pudo cambiar desde la búsqueda). '' si se puede enviar.
    Ante la duda, no se envía."""
    RP = _rp()
    if ya_emitido(conn, p["id_externo"]):
        return "ya quedó procesado después de la búsqueda"
    if p["id_externo"] and p["id"]:                       # Opera lo volvió a mandar: lo atiende ese intento
        _, rows = RP.consultar(conn, "sat_logging", "SELECT COUNT(*) FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                               "WHERE [id_externo] = ? AND [id] > ?", (p["id_externo"], p["id"]))
        if rows and rows[0][0]:
            return "hay un intento más nuevo del mismo folio (Opera lo reenvió)"
    if p["accion"] == A_MISMO and p["numero"]:            # el número ya lo usa OTRO folio que salió bien
        _, rows = RP.consultar(conn, "sat_logging", "SELECT COUNT(*) FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                               "WHERE [numero_comprobante] = ? AND CAST([estado] AS varchar(20)) = '1' "
                               "AND ISNULL([id_externo], '') <> ?", (p["numero"], p["id_externo"]))
        if rows and rows[0][0]:
            return "el número %s ya lo tiene otro folio emitido: reenviarlo con ese número lo duplicaría" % p["numero"]
    return ""


def valor_fila(sec, llave):
    """Siguiente número a usar de una fila de secuenciales (lo leído al preparar). None si no se sabe."""
    for f in (sec or {}).get("filas") or []:
        if str(f.get("llave")) == str(llave):
            try:
                return int(f.get("valor"))
            except (TypeError, ValueError):
                return None
    return None


def cliente_api(api, usuario="", clave=""):
    """ClienteAPI del Reprocesador con la URL y el usuario del mySatcom.config (o los escritos en pantalla)."""
    RP = _rp()
    s = dict(RP.cargar_settings())
    s["url_envio"] = RP.url_api_desde_config(api.get("url", ""), s.get("url_envio") or RP.URL_DEFAULT)
    usr, cla = usuario or api.get("usuario", ""), clave or api.get("clave", "")
    if not usr or not cla:
        raise ValueError("Falta el usuario del API (UsuarioAPI / ClaveAPI): escríbelo en Conexión, no se guarda.")
    return RP.ClienteAPI(s, usr, cla)


def fecha_vecina(bills_fechas, hotel, bill):
    """Fechas (aaaa-mm-dd) de los BillNo existentes justo antes y después del que falta: consultaTramasFiltro las pide."""
    nums = sorted((int(b), f) for (h, b), f in bills_fechas.items() if h == hotel and str(b).isdigit())
    antes = [f for n, f in nums if n < int(bill)][-1:]
    despues = [f for n, f in nums if n > int(bill)][:1]
    return list(OrderedDict.fromkeys(str(f)[:10] for f in antes + despues if f))


def confirmar_huecos(cli, huecos, nits, bills_fechas=None, tope=40, log=print):
    """Quita de los huecos los BillNo que el API sí tiene (consultaTramasFiltro). Devuelve (huecos, consultados)."""
    RP = _rp()
    out, n = OrderedDict(), 0
    for hotel, bills in huecos.items():
        quedan = []
        for b in bills:
            fechas = fecha_vecina(bills_fechas or {}, hotel, b)
            if n >= tope or not fechas or not nits.get(hotel):
                quedan.append(b)
                continue
            esta = False
            for f in fechas:
                n += 1
                try:
                    _, (_, cuerpo) = cli.consultar_tramas({"identificacion_emisor": nits[hotel], "bill_no": b,
                                                           "fecha_emision": f})
                    if RP.registros_de_respuesta(cuerpo):
                        esta = True
                        break
                except Exception as ex:
                    log("   consultaTramasFiltro no respondió para el bill %s: %s" % (b, str(ex)[:120]))
            if not esta:
                quedan.append(b)
        if quedan:
            out[hotel] = quedan
    return out, n


# nuevo 03/12/2026 (pedido de Julian): el portal mySatcom (sat_comprobante.dbo.com_log_comprobante_xml) como fuente.
# Lo que está en error o rechazado en el portal no siempre se ve en log_tramas_flip (p. ej. «No fue posible generar el
# documento electrónico», Error 50). Solo lectura. Nunca se envía solo desde aquí: queda para revisar / Reemisión CR.
PAIS_TEL = {57: "CO", 506: "CR", 591: "BO", 593: "EC", 507: "PA"}


def leer_portal(conn, dias=7):
    """Intentos del portal de los últimos 'dias' (dict por fila, columnas en minúscula)."""
    RP = _rp()
    cols, filas = RP.consultar(conn, "sat_comprobante",
                               "SELECT co_id_comprobante, co_id_emisor, co_num_comprobante, co_estatus, co_pais, co_hora_in, "
                               "co_fecha_in, co_id_externo, LEFT(CAST(co_detalle AS nvarchar(max)), 400) AS co_detalle "
                               "FROM dbo.com_log_comprobante_xml WITH (NOLOCK) "
                               "WHERE co_fecha_in >= DATEADD(day, ?, CAST(GETDATE() AS date))", (-max(int(dias or 1), 1),))
    return [dict(zip([str(c).lower() for c in cols], f)) for f in filas]


def folios_flip(conn, dias=7):
    """{id_apiclient: (folio, fecha_in)} y {folio: fecha_in del último intento} de log_tramas_flip (solo lectura).
    En el portal co_id_externo = id_apiclient del intento de FLIP (visto en el lab 03/12)."""
    RP = _rp()
    _c, filas = RP.consultar(conn, "sat_logging", "SELECT CAST(id_apiclient AS varchar(50)), CAST(id_externo AS varchar(50)), "
                                                  "fecha_in FROM dbo.log_tramas_flip WITH (NOLOCK) "
                                                  "WHERE fecha_in >= DATEADD(day, ?, GETDATE())", (-max(int(dias or 1), 1) - 1,))
    de, ultimo = {}, {}
    for apic, folio, fecha in filas:
        if not folio:
            continue
        f = str(fecha or "")
        if apic:
            de[str(apic)] = (str(folio), f)
        if f > ultimo.get(str(folio), ""):
            ultimo[str(folio)] = f
    return de, ultimo


def de_portal(filas, ya=(), nombres=None, ahora=None, flip=None):
    """Pendientes del portal: por emisor + número, el último intento; fuera los que tienen un intento autorizado,
    los que ya salieron de log_tramas_flip ('ya' = números), los que están en proceso hace menos de HORAS_REINTENTO
    y (flip = folios_flip) los que Opera ya volvió a mandar después (folio con un intento más nuevo)."""
    de_apic, ultimo_folio = flip or ({}, {})
    import estado_documento as ED
    nombres = nombres or ED.ESTADOS
    grupos = OrderedDict()
    for f in filas:
        num = str(f.get("co_num_comprobante") or "").strip()
        if num.strip("0-") == "":
            continue
        grupos.setdefault((str(f.get("co_id_emisor") or ""), num), []).append(f)
    out = []
    for (_emisor, num), intentos in grupos.items():
        estados = [ED._int(x.get("co_estatus")) for x in intentos]
        if any(e in ED.AUTORIZADOS for e in estados):
            continue
        if any(_mismo_numero(num, n) for n in ya if n):
            continue
        u = max(intentos, key=lambda x: (str(x.get("co_hora_in") or x.get("co_fecha_in") or ""),
                                          str(x.get("co_id_comprobante") or "")))
        cod = ED._int(u.get("co_estatus"))
        cuando = str(u.get("co_hora_in") or u.get("co_fecha_in") or "")[:19]
        folio, f_intento = de_apic.get(str(u.get("co_id_externo") or ""), ("", ""))
        if folio and ultimo_folio.get(folio, "") > f_intento:   # Opera ya lo volvió a mandar: este intento quedó atrás
            continue
        nombre = nombres.get(cod, cod)
        horas = _horas_desde(cuando, ahora)
        if cod in ED.EN_CAMINO:
            if horas is None or horas < HORAS_REINTENTO:
                continue
            msg = "Sigue en %s en el portal hace %d h (sin respuesta del ente)" % (nombre, int(horas))
        else:
            msg = "%s en el portal%s" % (nombre, (": " + str(u.get("co_detalle")).strip(" |")) if u.get("co_detalle") else "")
        try:
            pais = PAIS_TEL.get(int(u.get("co_pais")), "")
        except (TypeError, ValueError):
            pais = pais_de(u.get("co_pais"))
        p = pendiente("portal", "PORTAL", msg, str(nombre), pais, id=u.get("co_id_comprobante"),
                      id_externo=u.get("co_id_externo"), numero=num, fecha=cuando, intentos=len(intentos))
        if cod in ED.EN_CAMINO:                           # recibido y sin respuesta: puede que el ente sí lo tenga
            p.update(causa="sin_respuesta_ente", titulo_causa="En el portal sin respuesta del ente", accion=A_REVISAR,
                     riesgos=[], explicacion="Lleva %d h recibido sin respuesta del ente. Ver en el portal el Detalle "
                                             "Reporte (¿llegó al ente?) antes de reenviar: reenviarlo encima puede "
                                             "duplicarlo." % int(horas))
        elif p["accion"] in (A_MISMO, A_NUEVO, A_WEB):    # desde el portal nunca se envía solo
            p.update(accion=A_REVISAR, riesgos=[],
                     explicacion=p["explicacion"] + " Está en el portal (no en log_tramas_flip): reprocesarlo desde la "
                                                    "web (Reproceso web) o con el Reprocesador, después de ver la causa.")
        out.append(p)
    return out


def detectar(conn, dias=7, api=None, usuario_api="", clave_api="", log=print):
    """Todo lo pendiente desde la BD (solo lectura). Devuelve (pendientes, contexto)."""
    import conciliador as CC
    log("Leyendo log_tramas_flip (últimos %d días)…" % dias)
    filas = CC.leer_flip(conn, dias)
    try:
        secs, tabla = CC.leer_secuenciales(conn)
    except Exception as ex:
        secs, tabla = [], ""
        log("   sin tabla de secuenciales: %s" % str(ex)[:120])
    res = CC.conciliar(filas, secs)
    pend = de_conciliacion(res, filas)
    log("   %d folio(s), %d hallazgo(s)" % (res.get("folios", 0), len(pend)))
    ctx = dict(tabla_sec=tabla, folios=res.get("folios", 0), huecos_bill=0, portal=0)
    try:                                                 # nuevo 03/12: errores y rechazos del portal mySatcom
        log("Leyendo el portal mySatcom (sat_comprobante)…")
        ya = [p.get("numero") for p in pend] + [f.get("numero_comprobante") for f in filas
                                                if str(f.get("estado") or "").strip() in ("2", "3")]
        try:
            flip = folios_flip(conn, dias)
        except Exception:
            flip = None
        del_portal = de_portal(leer_portal(conn, dias), ya, flip=flip)
        pend += del_portal
        ctx["portal"] = len(del_portal)
        log("   %d comprobante(s) en error o rechazados en el portal" % len(del_portal))
    except Exception as ex:
        log("   no se pudo leer el portal: %s" % str(ex)[:160])
    try:                                                 # v1.2: antes de que deje de facturar
        avisos = por_vencer(filas, secs, dias)
        pend += avisos
        if avisos:
            log("   %d punto(s) con numeración o resolución por vencer" % len(avisos))
    except Exception as ex:
        log("   no se pudo revisar el vencimiento de rangos: %s" % str(ex)[:120])
    try:                                                 # v1.2: firma electrónica por vencer
        for nivel, emisor, texto in avisos_firma(leer_firmas(conn)):
            if nivel != "OK":
                pend.append(pendiente("bd", "POR VENCER", texto, "", "", serie="firma del emisor %s" % emisor))
    except Exception as ex:
        log("   no se pudo revisar la firma electrónica: %s" % str(ex)[:120])
    try:
        bl = bills_de_bd(conn, dias)
        huecos = huecos_bill([(h, b) for h, b, *_ in bl])
        nits = {h: nit for h, _b, _f, _p, nit in bl if nit}
        paises = {h: p for h, _b, _f, p, _n in bl if p}
        confirmado = False
        if huecos and api and (api.get("usuario") or usuario_api):
            try:
                cli = cliente_api(api, usuario_api, clave_api)
                fechas = {(h, b): f for h, b, f, _p, _n in bl}
                huecos, n = confirmar_huecos(cli, huecos, nits, fechas, log=log)
                confirmado = n > 0
                log("   %d BillNo confirmado(s) con consultaTramasFiltro" % n)
            except Exception as ex:
                log("   huecos de BillNo sin confirmar con el API: %s" % str(ex)[:160])
        for hotel, bills in huecos.items():
            for b in bills:
                pend.append(pendiente("bd", "NO LLEGO A FLIP", "", "", paises.get(hotel, ""), bill=b, hotel=hotel,
                                      confirmado=confirmado))
        ctx["huecos_bill"] = sum(len(v) for v in huecos.values())
        log("   %d BillNo sin llegar a FLIP" % ctx["huecos_bill"])
    except Exception as ex:
        log("   no se pudieron revisar los BillNo: %s" % str(ex)[:160])
    return pend, ctx


def detectar_simphony(documents=None, dias=7, log=print, ahora=None):
    """v1.2: si este equipo es un servidor Simphony (existe C:\\Micros\\Harmonized\\Documents), los cheques rechazados o
    sin respuesta de los últimos 'dias' (lógica del Revisor de Simphony; solo lectura). [] si no aplica."""
    try:
        import revisor_simphony as RS
    except Exception:
        return []
    documents = documents or RS.DOCUMENTS
    if not os.path.isdir(documents):
        return []
    log("Revisando cheques de Simphony en %s…" % documents)
    res = RS.revisar(documents, ahora=ahora)
    out = []
    for f in res["filas"]:
        if f["estado"] not in ("RECHAZADO", "SIN RESPUESTA"):
            continue
        h = _horas_desde(f.get("fecha"), ahora)
        if h is not None and h > 24 * max(int(dias or 1), 1):
            continue
        que = f.get("accion") or ""
        if f.get("faltan"):
            que = "; ".join(d for _q, d in f["faltan"][:3]) + ". " + que
        out.append(pendiente("simphony", "SIMPHONY " + f["estado"], f.get("motivo") or f.get("causa") or "", "", "",
                             bill=f.get("cheque", ""), hotel=f.get("rvc", ""), fecha=f.get("fecha", ""),
                             faltan=f.get("faltan") or [], que_hacer=que.strip()))
    log("   %d cheque(s) de Simphony por revisar" % len(out))
    return out


# --------------------------------------------------------------------------
# nuevo 1.3 (05/12/2026, CLAUDE.md §12.6): Simphony en el CAPS: fiscalDB y carpetas NoAuthorized*
# --------------------------------------------------------------------------
CARPETA_SIMPHONY = r"(?i)noauthor|^error"        # de rutas_pendientes, solo las del Api Integraciones (no el FTP)
MAX_ARCHIVOS_SIMPHONY = 1500                     # el CAPS es lento: los más nuevos primero
MAX_CRUCES_SIMPHONY = 300                        # archivos que se cruzan con fiscalDB en una búsqueda

TITULOS_SIMPHONY = {
    "simphony_reenviar": ("Simphony: error o pendiente con el requerimiento completo",
                          "TF_ESTADO 1 o -1 con el requerimiento armado y numerado: se reenvía por el Api Integraciones "
                          "(ProcesarComprobantesPendientes por TF_NUM) con su mismo número y clave; no gasta secuencial."),
    "simphony_ingresado": ("Simphony: quedó Ingresado (TF_ESTADO 6), el servicio no lo toma",
                           "Reprocesarlo en el Reprocesador Simphony (Diagnóstico): ahí se protege el secuencial y se "
                           "decide si va con su número o uno nuevo. Pendientes no lo manda por PruebaV2."),
    "simphony_en_proceso": ("Simphony: sin respuesta del ente hace más de 6 h (En proceso)",
                            "Consultarlo en el portal mySatcom antes de hacer nada: puede estar autorizado."),
    "simphony_error_comprobante": ("Simphony: TF_ESTADO 0 pero el comprobante dice Error",
                                   "Confirmar en el portal; si nunca llegó al ente, Reenvío avanzado con el mismo número."),
    "simphony_rechazo": ("Simphony: rechazado por el ente",
                         "Corregir el documento y reprocesarlo en el Reprocesador Simphony (la regla del país dice "
                         "si va con su número o uno nuevo)."),
    "simphony_sin_trama": ("Simphony: sin requerimiento o requerimiento incompleto",
                           "Reprocesar el payload en el Reprocesador Simphony (Diagnóstico); puede gastar secuencial."),
    "simphony_bucle": ("Simphony: el servicio ya lo reintentó muchas veces",
                       "Reenviarlo igual no lo arregla: revisar la causa en el Reprocesador Simphony."),
    "simphony_carpeta": ("Simphony: en NoAuthorized* y no figura autorizado en fiscalDB",
                         "Buscarlo en el Reprocesador Simphony (pestaña «2 · Buscar en carpetas») y reprocesarlo desde "
                         "ahí, que protege el secuencial. Confirmar antes en el portal que no esté autorizado."),
}


def _causa_simphony(fila, d):
    """La causa (clave de TITULOS_SIMPHONY) de una fila de TRANSACCION_FE ya decidida con el Reprocesador."""
    estado = str((fila or {}).get("estado") if (fila or {}).get("estado") is not None else "").strip()
    ec = str((fila or {}).get("estado_comprobante") or "")
    motivo = str((d or {}).get("motivo") or "")
    if re.search(r"(?i)reintento", motivo) and "OJO" in motivo:
        return "simphony_bucle"
    if (d or {}).get("camino") == "REENVIAR":
        return "simphony_reenviar"
    if re.search(r"(?i)rechaz", ec + " " + motivo):
        return "simphony_rechazo"
    if re.search(r"(?i)en proceso", ec):
        return "simphony_en_proceso"
    if estado == "0" and re.search(r"(?i)^\s*error", ec):
        return "simphony_error_comprobante"
    if estado == "6":
        return "simphony_ingresado"
    return "simphony_sin_trama"


def de_fiscaldb(decididos, pais=""):
    """Pendientes desde filas de TRANSACCION_FE ya decididas: [(fila, decision de RS.decidir)]. Función pura.
    Solo REENVIAR (TF_ESTADO 1/-1 con el requerimiento completo, sin bucle) es automático (A_SIMPHONY); Costa Rica
    rechazada va a la lista de Reemisión CR; lo demás a revisar con el motivo del Reprocesador."""
    out = []
    for fila, d in decididos:
        fila, d = fila or {}, d or {}
        if d.get("camino") == "NADA" and not re.search(r"(?i)rechaz|error|en proceso|sin significado",
                                                        str(d.get("motivo") or "")):
            continue                                     # ya autorizado: no es pendiente
        causa = _causa_simphony(fila, d)
        p_doc = fila.get("pais") or pais
        ec = str(fila.get("estado_comprobante") or "").strip()
        msg = " · ".join(x for x in (ec, re.sub(r"\s+", " ", str(fila.get("mensaje") or ""))[:200],
                                     str(fila.get("rechazo") or "")[:160]) if x) or "TF_ESTADO %s" % fila.get("estado")
        p = pendiente("fiscaldb", "SIMPHONY FISCALDB", msg, str(fila.get("estado") or ""), p_doc,
                      id="TF:%s" % fila.get("tf_num"), numero=fila.get("numero") or "", bill=fila.get("cheque") or "",
                      fecha=str(fila.get("fecha") or fila.get("fecha_respuesta") or ""),
                      tf_num=fila.get("tf_num"), motivo=d.get("motivo", ""))
        titulo, expl = TITULOS_SIMPHONY[causa]
        accion = A_SIMPHONY if causa == "simphony_reenviar" else A_REVISAR
        if causa == "simphony_rechazo" and p["pais"] == "CR":
            accion, expl = A_CR, ("Costa Rica: Hacienda no acepta el mismo consecutivo; reemitir con consecutivo nuevo "
                                  "(Reemisión CR, testing primero) o reservarlo en Secuencial del Reprocesador Simphony.")
        p.update(causa=causa, titulo_causa=titulo, llego=None, accion=accion, explicacion=expl,
                 riesgos=list(riesgos(accion)))
        out.append(p)
    return out


def _autorizado_simphony(fila):
    """True si la fila de TRANSACCION_FE dice que ya salió bien (TF_ESTADO 0 sin rechazo, error ni «en proceso»)."""
    if not fila or str(fila.get("estado")).strip() != "0":
        return False
    return not re.search(r"(?i)rechaz|^\s*error|en proceso|recibid", str(fila.get("estado_comprobante") or ""))


def de_carpetas_simphony(docs, buscar_fila, ya=(), dias=7, ahora=None):
    """Pendientes desde los archivos de NoAuthorized* (resultado de RS.escanear). buscar_fila(valor) -> fila de
    TRANSACCION_FE o None. Se saltan: los más viejos que 'dias', los que fiscalDB ya tiene autorizados y los TF_NUM
    que ya salieron por fiscalDB ('ya'). Un pendiente por factura o cheque (payload y requerimiento juntos)."""
    ya = {str(x) for x in ya}
    grupos = OrderedDict()
    for doc in docs:
        h = _horas_desde(doc.get("fecha_archivo"), ahora)
        if h is not None and h > 24 * max(int(dias or 1), 1):
            continue
        clave = str(doc.get("factura") or doc.get("cheque") or "").strip()
        if not clave:
            clave = os.path.splitext(doc.get("archivo") or "")[0]
        grupos.setdefault(clave, []).append(doc)
    out = []
    for clave, ds in list(grupos.items())[:MAX_CRUCES_SIMPHONY]:
        fila = None
        for v in [clave] + [d.get("cheque") for d in ds if d.get("cheque") and d.get("cheque") != clave]:
            try:
                fila = buscar_fila(v)
            except Exception:
                fila = None
            if fila:
                break
        if fila and (_autorizado_simphony(fila) or str(fila.get("tf_num")) in ya):
            continue
        d0 = ds[0]
        donde = ", ".join(sorted({os.path.basename(str(d.get("carpeta") or "").rstrip("\\/")) for d in ds}))
        msg = "En %s (%s)%s" % (donde, ", ".join(d.get("archivo", "") for d in ds[:2]),
                                "; en fiscalDB: TF_ESTADO %s %s" % (fila.get("estado"), fila.get("estado_comprobante") or "")
                                if fila else "; no está en fiscalDB")
        titulo, expl = TITULOS_SIMPHONY["simphony_carpeta"]
        p = pendiente("simphony_carpeta", "SIMPHONY CARPETA", msg, "", "",
                      id=os.path.basename(d0.get("ruta") or d0.get("archivo") or ""),
                      numero=d0.get("factura") or "", bill=d0.get("cheque") or "", fecha=d0.get("fecha_archivo") or "",
                      archivos=[d.get("ruta") for d in ds], tf_num=(fila or {}).get("tf_num"))
        p.update(causa="simphony_carpeta", titulo_causa=titulo, llego=None, accion=A_REVISAR, explicacion=expl,
                 riesgos=[])
        out.append(p)
    return out


def contexto_simphony(ruta_appsettings=None):
    """Lo que hace falta para fiscalDB y el Api Integraciones del CAPS, o None si este equipo no lo tiene."""
    try:
        import reprocesador_simphony as RS
    except Exception:
        return None
    ruta = ruta_appsettings or RS.RUTA_APPSETTINGS
    if not os.path.isfile(ruta):
        return None
    cfg = RS.leer_appsettings(ruta)
    return dict(cfg=cfg, base=cfg.get("url_api") or "http://localhost:8098/", cn=None, pais="", pais_iso="")


def detectar_simphony_bd(ctx=None, dias=7, log=print, ahora=None):
    """Lo pendiente en fiscalDB y en NoAuthorized* del CAPS (solo lectura). Devuelve (pendientes, ctx); ctx queda con
    la conexión para el envío y la verificación. ([], None) si no hay appsettings del Api Integraciones."""
    import reprocesador_simphony as RS
    ctx = ctx or contexto_simphony()
    if not ctx:
        return [], None
    if ctx.get("cn") is None:
        log("Conectando a fiscalDB del Api Integraciones…")
        ctx["cn"] = RS.conectar(ctx["cfg"]["conn"])
    cn = ctx["cn"]
    codigo = RS.pais_de_bd(cn)
    ctx["pais"] = str(codigo or "")
    ctx["pais_iso"] = RS.ISO_PAIS.get(codigo, "") if codigo else ""
    log("Leyendo fiscalDB.TRANSACCION_FE (últimos %d días)…" % dias)
    probs = RS.problemas_fiscaldb(cn, dias)
    if probs:
        log("   " + RS.resumen_problemas(probs))
    decididos = []
    for pr in probs:
        fila = RS.leer_filas(cn, "TF:%s" % pr["tf_num"]) or dict(pr, trama="", payload="")
        fila["pais"] = RS.pais_del_documento(fila.get("trama") or "") or ctx["pais_iso"]
        decididos.append((fila, RS.decidir(fila, ctx["pais"] or "cr")))
    out = de_fiscaldb(decididos, ctx["pais_iso"])
    log("   %d en fiscalDB (%d se reenvían por TF_NUM)" % (len(out), sum(p["accion"] == A_SIMPHONY for p in out)))
    try:
        rutas = [(e, r) for e, r in RS.rutas_pendientes(ctx["cfg"])
                 if re.search(CARPETA_SIMPHONY, os.path.basename(r.rstrip("\\/"))) and os.path.isdir(r)]
        if rutas:
            log("Revisando %s…" % ", ".join(sorted({os.path.basename(r) for _e, r in rutas})))
            docs = RS.escanear(rutas, limite=MAX_ARCHIVOS_SIMPHONY, max_archivos=MAX_ARCHIVOS_SIMPHONY)
            car = de_carpetas_simphony(docs, lambda v: RS.leer_filas(cn, v), ya=[p.get("tf_num") for p in out],
                                       dias=dias, ahora=ahora)
            out += car
            log("   %d en carpetas NoAuthorized* sin autorizar" % len(car))
    except Exception as ex:
        log("   no se pudieron revisar las carpetas NoAuthorized*: %s" % str(ex)[:160])
    return out, ctx


def _reenviar_simphony(RS, ctx, p, log=print):
    """Un pendiente A_SIMPHONY: vuelve a leer la fila; si sigue para REENVIAR, ProcesarComprobantesPendientes por
    TF_NUM. Devuelve (resultado, seguir)."""
    fila = RS.leer_filas(ctx["cn"], "TF:%s" % p["tf_num"])
    d = RS.decidir(fila, ctx.get("pais") or "cr") if fila else {"camino": "", "motivo": "ya no está en TRANSACCION_FE"}
    if d.get("camino") != "REENVIAR" or "OJO" in str(d.get("motivo") or ""):
        return "NO ENVIADO: cambió desde la búsqueda (%s)" % str(d.get("motivo") or "")[:160], True
    r = RS.reenviar_pendientes(ctx["base"], [p["tf_num"]])
    texto = re.sub(r"\s+", " ", str(r.get("texto") or ""))[:160]
    if r.get("http") != 200:
        return "ERROR HTTP %s: %s (revisar en el portal antes de reintentar)" % (r.get("http"), texto), False
    return "HTTP 200 · reenviado por TF_NUM %s%s" % (p["tf_num"], (": " + texto) if texto else ""), True


def veredicto_simphony(fila):
    """(marca, texto) de un reenviado de Simphony mirando su fila de TRANSACCION_FE."""
    if _autorizado_simphony(fila):
        return MARCA_OK, MARCA_OK + (" (%s)" % fila.get("numero") if fila.get("numero") else "")
    estado = str((fila or {}).get("estado")).strip()
    if fila and (estado == "1" or re.search(r"(?i)rechaz|^\s*error", str(fila.get("estado_comprobante") or ""))):
        return MARCA_ERROR, "%s: %s" % (MARCA_ERROR, re.sub(r"\s+", " ", "%s %s" % (
            fila.get("estado_comprobante") or "", fila.get("mensaje") or ""))[:160].strip() or "TF_ESTADO 1")
    return MARCA_ESPERA, MARCA_ESPERA


def _reproceso_web():
    """Reproceso web solo existe en la edicion Escritorio: aqui se pide con aviso claro si falta."""
    try:
        import reproceso_web
    except ImportError:
        raise RuntimeError("Esta funcion usa Reproceso web, que viene en la edicion Escritorio.")
    return reproceso_web


def detectar_web(base, usuario, clave, emisor, pais, desde, hasta, log=print):
    """No autorizados de la web de mySatcom (Reproceso web). Devuelve (pendientes, cliente)."""
    RW = _reproceso_web()
    receta, _ = RW.receta_para(base)
    cli = RW.ClienteWeb(receta)
    log("Entrando a %s…" % base)
    cli.ingresar(usuario, clave, emisor, pais)
    filas = cli.todas(desde, hasta)
    out = []
    for ped in RW.pedidos_de_web(filas):
        p = pendiente("web", "WEB", ped.get("estado_web", ""), ped.get("estado_web", ""), pais,
                      numero=ped.get("completo") or ped["numero"], fecha=ped.get("fecha", ""))
        p["pedido"] = ped
        out.append(p)
    log("   %d comprobante(s) en la web · %d sin autorizar" % (len(filas), len(out)))
    return out, cli


# --------------------------------------------------------------------------
# Aplicar (solo después del OK)
# --------------------------------------------------------------------------
def _mismo_numero(a, b):
    """'001-001-000000010' == '001001000000010'; si uno trae solo el número, compara el último grupo."""
    da, db = re.sub(r"\D", "", str(a or "")), re.sub(r"\D", "", str(b or ""))
    if not da or not db:
        return False
    if da == db:
        return True
    ga, gb = re.findall(r"\d+", str(a)), re.findall(r"\d+", str(b))
    return (len(ga) == 1 or len(gb) == 1) and int(ga[-1]) == int(gb[-1])


def _orden_envio(p):
    """Facturas antes que notas de crédito, y lo más viejo primero (los números nuevos siguen el orden de fechas)."""
    nc = bool(p.get("asoc")) or str(p.get("tipo_doc") or "").upper() in ("NCREDITO", "NC")
    return (nc, str(p.get("fecha") or ""))


def preparar_envio(conn, pendientes, log=print):
    """Para cada pendiente A_MISMO / A_NUEVO: payload, fila de secuencial y número. Lo que no se pueda ubicar con
    seguridad pasa a 'revisar' (no se adivina). Devuelve (listos, sec)."""
    RP = _rp()
    import conciliador as CC
    sec = None
    try:
        filas_sec, tabla = CC.leer_secuenciales(conn)
        if tabla:
            info = RP.info_tabla_sec(conn, "sat_catalogo", tabla)
            sec = dict(conn=conn, base="sat_catalogo", tabla=tabla, info=info, filas=filas_sec)
    except Exception as ex:
        log("   no se pudo leer la tabla de secuenciales: %s" % str(ex)[:160])
    mapa = (RP.cargar_settings() or {}).get("mapa_sec") or {}
    listos = []

    def a_revisar(p, porque):
        p.update(accion=A_REVISAR, riesgos=[], explicacion=porque)

    for p in pendientes:
        if p["accion"] not in (A_MISMO, A_NUEVO) or p["origen"] != "bd":
            continue
        try:
            motivo = motivo_para_no_enviar(conn, p)
            if motivo:
                a_revisar(p, "No se envía: %s." % motivo)
                continue
            payload = RP.decodificar(trama_de(conn, p["id"]))["raw_texto"]
            js = json.loads(payload)
        except Exception as ex:
            a_revisar(p, "No se pudo revisar o leer la trama: %s" % str(ex)[:120])
            continue
        if not isinstance(js, dict) or not isinstance(js.get("DocumentInfo"), dict):
            a_revisar(p, "La trama no es un RX de Opera válido (sin DocumentInfo).")
            continue
        p["payload"] = payload
        fh = (js.get("FolioInfo") or {}).get("FolioHeaderInfo") or {}
        if isinstance(fh, dict) and fh.get("AssociatedBillFiscalBillNo"):   # nota de crédito: la factura que corrige
            p["asoc"] = str(fh["AssociatedBillFiscalBillNo"])
        if p["accion"] == A_MISMO:
            num = RP.numero_de_comprobante(p["numero"])
            llave = ""
            if sec and num:
                llave, _porque, _n = RP.sugerir_fila_sec({"id_emisor": "", "numero_comprobante": p["numero"]}, js,
                                                         sec["filas"], mapa)
            if not (sec and num and llave):
                a_revisar(p, "No sé con seguridad qué consecutivo usa este punto: envíalo una vez con el Reprocesador "
                             "de tramas para que lo aprenda (o falta la tabla de secuenciales).")
                continue
            sig = valor_fila(sec, llave)
            if sig is None or int(num) >= sig:            # v1.1: nunca SUBIR un secuencial para reusar un número
                a_revisar(p, "El número %s no está por debajo del siguiente del punto (%s): reusarlo movería el "
                             "secuencial hacia adelante. Revisar a mano." % (int(num), sig))
                continue
            p["sec_llave"], p["sec_num"] = llave, int(num)
        listos.append(p)
    # v1.2: nota de crédito cuya factura TAMBIÉN está pendiente = el folio se anuló después de fallar. Emitir las dos
    # deja una factura y su anulación; no emitir ninguna puede ser lo correcto. Lo decide Julián: las dos a revisar.
    for nc in [p for p in listos if p.get("asoc")]:
        fac = [q for q in pendientes if q is not nc and q["numero"] and _mismo_numero(q["numero"], nc["asoc"])
               and (not q["hotel"] or not nc["hotel"] or q["hotel"] == nc["hotel"])]
        if fac:
            for q in fac + [nc]:
                a_revisar(q, "Factura y su nota de crédito están pendientes (folio anulado después de fallar): decidir "
                             "si se emiten las dos o ninguna.")
                if q in listos:
                    listos.remove(q)
    # v1.1: dos pendientes con el mismo número en la misma fila no se reenvían (uno de los dos duplicaría)
    vistos = Counter((p.get("sec_llave"), p.get("sec_num")) for p in listos if p["accion"] == A_MISMO)
    for p in list(listos):
        if p["accion"] == A_MISMO and vistos[(p["sec_llave"], p["sec_num"])] > 1:
            a_revisar(p, "Hay otro pendiente con el mismo número %s: revisar cuál es el bueno." % p["sec_num"])
            listos.remove(p)
    return listos, sec


def _enviar_uno(RP, conn, cli, sec, p, log):
    """Un envío. Devuelve (resultado, seguir). Cualquier cosa rara -> seguir=False (se detiene todo)."""
    motivo = motivo_para_no_enviar(conn, p)               # otra vez, justo antes (el OK pudo tardar)
    if motivo:
        p.update(accion=A_REVISAR, riesgos=[])
        return "NO ENVIADO: %s" % motivo, True
    if p["accion"] == A_NUEVO:
        status, cuerpo = cli.enviar(p["payload"])
        m = RP.sin_numero_fiscal(cuerpo)
        return (("NO EMITIDO: " + m), False) if m else ("HTTP %s · enviado con número nuevo" % status, True)
    llave, num = p["sec_llave"], p["sec_num"]
    actual = RP.leer_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave)
    if actual is None or int(actual) <= num:              # se lee ANTES de tocar: nunca se sube un secuencial
        return "NO ENVIADO: el siguiente del punto (%s) ya no está por encima del %s" % (actual, num), False
    antes = RP.asignar_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave, num)
    log("%s: secuencial %s -> %s" % (p["numero"], antes, num))
    try:
        if antes is None or int(antes) <= num:            # cambió entre la lectura y el cambio: no se envía
            if antes is not None and int(antes) < num:
                RP.asignar_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave, int(antes))
            return "NO ENVIADO: el siguiente del punto (%s) ya no está por encima del %s" % (antes, num), False
        status, cuerpo = cli.enviar(p["payload"])
        m = RP.sin_numero_fiscal(cuerpo)
        ahora = int(RP.leer_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave))
        if ahora != num + 1:
            return ("REVISAR: el API no usó el número %s (la fila quedó en %s)%s" % (
                num, ahora, " · " + m if m else "")), False
        return (("NO EMITIDO: " + m), False) if m else ("HTTP %s · enviado con su número %s" % (status, num), True)
    finally:
        # v1.1: se devuelve ENSEGUIDA (no al final): así el punto queda con el número viejo solo unos segundos.
        # Solo si nadie más usó la fila mientras tanto; si no, se avisa y se detiene.
        try:
            ahora = int(RP.leer_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave))
            if ahora in (num, num + 1) and antes is not None and int(antes) > ahora:
                RP.asignar_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave, int(antes))
                log("   secuencial devuelto a %s" % antes)
            elif antes is not None and ahora < int(antes):
                log("OJO: la fila %s quedó en %s (antes %s): alguien más emitió en el punto mientras tanto. "
                    "Se devuelve al final con la copia; revisar números repetidos." % (llave, ahora, antes))
        except Exception as ex:
            log("OJO: no se pudo devolver el secuencial de %s ahora (%s): se intenta al final con la copia."
                % (llave, str(ex)[:120]))


def aplicar(conn, cli, pendientes, sec, log=print, cliente_web=None, carpeta="", simphony=None):
    """Envía los pendientes automáticos. Devuelve {llave: resultado}. Requiere el OK previo (lo pide la ventana).
    v1.1: primero los de número nuevo (con los secuenciales sin tocar), después los de su mismo número con copia de
    la tabla y devolución inmediata; ante el primer resultado raro se detiene todo."""
    RP = _rp()
    if SS:
        SS.exigir_escritura("reenviar comprobantes pendientes")
    res = {}
    nuevos = sorted([p for p in pendientes if p["accion"] == A_NUEVO and p.get("payload")], key=_orden_envio)
    mismos = sorted([p for p in pendientes if p["accion"] == A_MISMO and p.get("payload") and p.get("sec_llave")],
                    key=_orden_envio)
    seguir = True
    for p in nuevos:
        if not seguir:
            res[_llave(p)] = "NO ENVIADO: se detuvo por el error anterior"
            continue
        try:
            res[_llave(p)], seguir = _enviar_uno(RP, conn, cli, sec, p, log)
        except Exception as ex:
            res[_llave(p)], seguir = "ERROR: %s (puede que sí haya emitido: revisar en mySatcom)" % str(ex)[:200], False
        log("%s -> %s" % (p["numero"] or p["bill"] or p["id_externo"], res[_llave(p)]))
    copia = None
    if mismos and seguir:
        if not sec:
            raise RuntimeError("No hay tabla de secuenciales: no se envía nada con su mismo número.")
        copia = RP.crear_copia_secuenciales(sec["conn"], sec["base"], sec["tabla"])   # después de los nuevos
        log("Copia de secuenciales: %s" % copia)
    try:
        for p in mismos:
            if not seguir:
                res[_llave(p)] = "NO ENVIADO: se detuvo por el error anterior"
                continue
            try:
                res[_llave(p)], seguir = _enviar_uno(RP, conn, cli, sec, p, log)
            except Exception as ex:
                res[_llave(p)], seguir = "ERROR: %s (puede que sí haya emitido: revisar en mySatcom)" % str(ex)[:200], False
            log("%s -> %s" % (p["numero"], res[_llave(p)]))
    finally:
        if copia:                                        # red de seguridad: nada queda MÁS BAJO que al inicio
            try:
                dif = RP.diferencias_secuenciales(sec["conn"], sec["base"], sec["tabla"], copia, sec["info"])
                bajas = [f for f in dif["filas"] if f["antes"] is not None and f["ahora"] is not None
                         and int(f["ahora"]) < int(f["antes"])]
                if bajas:
                    hechos, saltados = RP.restaurar_secuenciales(sec["conn"], sec["base"], sec["tabla"], copia,
                                                                 sec["info"], bajas)
                    log("Secuenciales devueltos con la copia: %d%s" % (
                        hechos, " · sin tocar (cambiaron): %s" % saltados if saltados else ""))
            except Exception as ex:
                log("OJO: no se pudieron revisar los secuenciales (%s). Copia: %s" % (str(ex)[:160], copia))
    web = [p for p in pendientes if p["accion"] == A_WEB and p.get("pedido")]
    for p in web:
        if not seguir:
            res[_llave(p)] = "NO ENVIADO: se detuvo por el error anterior"
            continue
        if not cliente_web:
            res[_llave(p)] = "NO ENVIADO: sin sesión en la web"
            continue
        RW = _reproceso_web()
        hoy = datetime.now().date()
        try:
            r = RW.procesar_pedido(cliente_web, p["pedido"], carpeta or ".", hoy - timedelta(days=45), hoy,
                                   aplicar=True, log=log)
            res[_llave(p)] = r.get("resultado", "") or r.get("accion", "")
        except Exception as ex:
            res[_llave(p)], seguir = "ERROR: %s" % str(ex)[:200], False
    simph = sorted([p for p in pendientes if p["accion"] == A_SIMPHONY and p.get("tf_num")],   # nuevo 1.3
                   key=lambda p: (_orden_envio(p), int(p["tf_num"])))
    if simph:
        import reprocesador_simphony as RS
    for p in simph:
        if not seguir:
            res[_llave(p)] = "NO ENVIADO: se detuvo por el error anterior"
            continue
        if not simphony or simphony.get("cn") is None:
            res[_llave(p)] = "NO ENVIADO: sin conexión a fiscalDB"
            continue
        try:
            res[_llave(p)], seguir = _reenviar_simphony(RS, simphony, p, log)
        except Exception as ex:
            res[_llave(p)], seguir = "ERROR: %s (puede que sí haya salido: revisar en el portal)" % str(ex)[:200], False
        log("TF_NUM %s (cheque %s) -> %s" % (p["tf_num"], p["bill"], res[_llave(p)]))
    return res


# ── 1.2 (noche): ¿quedaron? Después de reenviar, se mira (solo lectura) el último intento de cada folio ──
ESPERAS_VERIFICACION = (60, 180, 360)    # segundos desde el envío: 1, 3 y 6 minutos; se deja de mirar si ya no falta nada
MARCA_OK, MARCA_ERROR, MARCA_ESPERA = "QUEDÓ AUTORIZADO", "SIGUE CON ERROR", "SIN RESPUESTA TODAVÍA"


def enviados(pendientes, resultados):
    """Los que salieron por el API (resultado HTTP…) y todavía no tienen veredicto."""
    out = []
    for p in pendientes:
        r = str((resultados or {}).get(_llave(p), "") or "")
        if r.startswith("HTTP") and MARCA_OK not in r and MARCA_ERROR not in r and (
                p.get("id_externo") or (p.get("accion") == A_SIMPHONY and p.get("tf_num"))):   # cambio 1.3
            out.append(p)
    return out


def ultimo_intento(conn, id_externo):
    """(id, estado, detalle, numero) del intento más nuevo del folio en log_tramas_flip, o None. Solo lectura."""
    RP = _rp()
    for cols in ("[id], [estado], [detalle_proceso], [numero_comprobante]", "[id], [estado], '', [numero_comprobante]"):
        try:
            _, rows = RP.consultar(conn, "sat_logging", "SELECT TOP 1 %s FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                                   "WHERE [id_externo] = ? ORDER BY [id] DESC" % cols, (id_externo,))
            return tuple(rows[0]) if rows else None
        except Exception:
            continue
    return None


def veredicto_reenvio(p, ya_ok, ultimo):
    """(marca, texto) de un reenviado: autorizado, sigue con error (con el mensaje nuevo) o sin respuesta todavía."""
    import conciliador as CC
    if ya_ok:
        num = str(ultimo[3] or "") if ultimo else ""
        return MARCA_OK, MARCA_OK + (" (%s)" % num if num else "")
    if ultimo and str(ultimo[0]) != str(p.get("id") or "") and CC.clase_estado(ultimo[1]) == "error":
        return MARCA_ERROR, "%s: %s" % (MARCA_ERROR, re.sub(r"\s+", " ", str(ultimo[2] or "sin detalle"))[:160])
    return MARCA_ESPERA, MARCA_ESPERA


def verificar_reenvios(conn, pendientes, resultados, log=print, simphony=None):
    """Agrega a cada resultado HTTP… cómo quedó (« · QUEDÓ AUTORIZADO» / « · SIGUE CON ERROR: …»). Devuelve
    (autorizados, con_error, esperando). Solo lectura; un folio que no se pudo mirar queda esperando."""
    ok = mal = espera = 0
    for p in enviados(pendientes, resultados):
        k = _llave(p)
        try:
            if p.get("accion") == A_SIMPHONY:            # nuevo 1.3: la fila de TRANSACCION_FE
                import reprocesador_simphony as RS
                marca, texto = veredicto_simphony(RS.leer_filas(simphony["cn"], "TF:%s" % p["tf_num"]))
            else:
                marca, texto = veredicto_reenvio(p, ya_emitido(conn, p["id_externo"]), ultimo_intento(conn, p["id_externo"]))
        except Exception as ex:
            marca, texto = MARCA_ESPERA, MARCA_ESPERA
            log("   no se pudo mirar %s: %s" % (p.get("numero") or p.get("id_externo"), str(ex)[:120]))
        base = str(resultados[k]).split(" · " + MARCA_ESPERA)[0]
        resultados[k] = base + " · " + texto
    for p in pendientes:                                  # la cuenta es de todo el envío, no solo de esta vuelta
        r = str((resultados or {}).get(_llave(p), "") or "")
        if r.startswith("HTTP") and (p.get("id_externo") or p.get("accion") == A_SIMPHONY):   # cambio 1.3
            ok, mal = ok + (MARCA_OK in r), mal + (MARCA_ERROR in r)
            espera += MARCA_OK not in r and MARCA_ERROR not in r
    return ok, mal, espera


def texto_verificacion(ok, mal, espera, final=False):
    partes = ["%d autorizado(s)" % ok]
    if mal:
        partes.append("%d siguen con error (vuelve a Buscar: la causa nueva ya sale en su grupo)" % mal)
    if espera:
        partes.append("%d sin respuesta %s" % (espera, "aún: míralos en mySatcom" if final else "todavía, se vuelve a mirar"))
    return "¿Quedaron? " + ", ".join(partes) + "."


def filtrar_folio(pendientes, folios):
    """Solo los pendientes de esos folios (BillNo, IdExterno, número fiscal, id de la fila o FiscalFolioId; el número
    también por su final: «183188» encuentra 002-001-000183188). Sin folios, todos."""
    agujas = [re.sub(r"\s+", "", str(f)).lower() for f in (folios or []) if str(f).strip()]
    if not agujas:
        return list(pendientes)
    out = []
    for p in pendientes:
        campos = [str(p.get(c) or "").lower() for c in ("bill", "id_externo", "id", "numero", "fiscal_id")]
        num = re.sub(r"\D", "", campos[3])
        for a in agujas:
            if a in campos or (a.isdigit() and len(a) >= 4 and num.endswith(a) and num.lstrip("0").endswith(a.lstrip("0"))):
                out.append(p)
                break
    return out


def _lista_corta(folios, n=5):
    folios = list(folios or [])
    return ", ".join(folios[:n]) + (" y %d más" % (len(folios) - n) if len(folios) > n else "")


def _servidor(conn):
    """Servidor SQL de la conexión (para el seguimiento). Nunca usa usuario ni clave."""
    return str((conn or {}).get("servidor") or "") if isinstance(conn, dict) else ""


def carpeta_salida(prefijo=""):
    raiz = SS.carpeta_datos() if SS else os.path.dirname(os.path.abspath(__file__))
    return os.path.join(raiz, "pendientes", prefijo + datetime.now().strftime("%Y%m%d_%H%M%S"))


def informe_html(pendientes, resultados=None, cliente="", dias=7, ctx=None, seg=None):
    """v1.2: «Informe del día» en HTML (informe_dia.py). v1.3: seg = nuevos / resueltos (seguimiento.py)."""
    import informe_dia as ID
    return ID.armar(pendientes, agrupar(pendientes), TITULO_ACCION, PAISES, resultados, cliente, dias, ctx, seg)


def guardar_informe(pendientes, resultados=None, carpeta=None, cliente="", dias=7, ctx=None, fuente="", parcial=False):
    """fuente: el servidor SQL (nunca la clave). El seguimiento se lleva por servidor para no mezclar hoteles.
    parcial: la ventana se abrió con un folio (solo una parte de los pendientes): no cuenta como revisión del día."""
    carpeta = carpeta or carpeta_salida("folio_" if parcial else "")
    os.makedirs(carpeta, exist_ok=True)
    ruta = os.path.join(carpeta, "informe.txt")
    seg = None
    try:                                                 # v1.3: qué es nuevo y qué se resolvió desde la vez anterior
        import seguimiento
        seg = None if parcial else seguimiento.seguir(pendientes, carpeta, fuente or cliente, dias)
    except Exception:
        seguimiento = None
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(informe(pendientes, resultados))
        if seg and seguimiento:
            f.write("\n" + seguimiento.texto(seg) + "\n")
    try:                                                 # v1.2: el mismo informe, para leerlo en el navegador
        with open(os.path.join(carpeta, "informe.html"), "w", encoding="utf-8") as f:
            f.write(informe_html(pendientes, resultados, cliente, dias, ctx, seg))
    except Exception:
        pass
    try:                                                 # v1.2: si hay algo que el hotel debe hacer, el borrador del correo
        if any(p.get("accion") in (A_OPERA, A_PERFIL) or p.get("tipo") == "POR VENCER" for p in pendientes):
            import cierre as CI                          # queda listo en la carpeta (no se envía nada)
            asunto, cuerpo = CI.correo(pendientes, resultados, hotel=cliente)
            CI.guardar(carpeta, asunto, cuerpo, CI.evidencia_csv(pendientes, resultados))
    except Exception:
        pass
    lista = [p for p in pendientes if p["accion"] == A_CR]
    if lista:                                            # para Reemisión CR
        with open(os.path.join(carpeta, "costa_rica_reemision.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join("%s\t%s\t%s" % (p["numero"], p["fecha"], p["mensaje"][:120]) for p in lista) + "\n")
    return ruta


# --------------------------------------------------------------------------
# Ventana
# --------------------------------------------------------------------------
def gui(ejecutar=True, folios=None, dias=None):
    import threading
    from PySide6.QtCore import QObject, Qt, QTimer, Signal
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
                                   QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
                                   QPlainTextEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
                                   QWidget)

    class Puente(QObject):
        listo = Signal(object)
        linea = Signal(str)

    def boton(texto, tipo="secundario", fn=None):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        return b

    def tarjeta(titulo):
        f = QFrame(objectName="tarjeta")
        v = QVBoxLayout(f)
        v.setContentsMargins(18, 14, 18, 16)
        v.addWidget(QLabel(titulo.upper(), objectName="seccion"))
        return f, v

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Pendientes  v%s" % VERSION)
            self.setMinimumSize(980, 680)
            self.pend, self.grupos, self.conn, self.api, self.cli_web, self.resultados = [], [], None, {}, None, {}
            self.simph = None                            # nuevo 1.3: fiscalDB y Api Integraciones del CAPS
            self.carpeta = ""
            self.folios, self.todos = [f for f in (folios or []) if str(f).strip()], []
            self.p = Puente()
            self.p.listo.connect(lambda f: f())
            self.p.linea.connect(lambda s: self.log.appendPlainText(s))
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 12)
            col.setSpacing(10)
            col.addWidget(QLabel("Pendientes", objectName="titulo"))
            sub = QLabel("Busca solo lo que quedó mal, lo agrupa por causa y propone la corrección de cada país. "
                         "Nada se envía hasta que pulses Aplicar y confirmes una vez.", objectName="suave")
            sub.setWordWrap(True)
            col.addWidget(sub)

            c0, l0 = tarjeta("Conexión (las claves quedan solo en memoria)")
            g = QGridLayout()
            self.e_cfg = QLineEdit(config_del_perfil())
            self.e_cfg.setPlaceholderText("mySatcom.config del cliente")
            g.addWidget(QLabel("mySatcom.config"), 0, 0)
            g.addWidget(self.e_cfg, 0, 1, 1, 3)
            g.addWidget(boton("Elegir…", fn=self.elegir_cfg), 0, 4)
            self.s_dias = QSpinBox()
            self.s_dias.setRange(1, 90)
            self.s_dias.setValue(7)
            g.addWidget(QLabel("Días"), 1, 0)
            g.addWidget(self.s_dias, 1, 1)
            self.e_uapi, self.e_capi = QLineEdit(), QLineEdit()
            self.e_uapi.setPlaceholderText("usuario del API (solo si el config no lo trae)")
            self.e_capi.setPlaceholderText("clave del API")
            self.e_capi.setEchoMode(QLineEdit.EchoMode.Password)
            g.addWidget(self.e_uapi, 1, 2)
            g.addWidget(self.e_capi, 1, 3)
            self.k_web = QCheckBox("Revisar también la web de mySatcom")
            self.k_web.toggled.connect(lambda si: self.f_web.setVisible(si))
            g.addWidget(self.k_web, 2, 0, 1, 2)
            l0.addLayout(g)
            self.f_web = QWidget()
            gw = QGridLayout(self.f_web)
            gw.setContentsMargins(0, 0, 0, 0)
            self.c_srv = QComboBox()
            try:
                RW = _reproceso_web()
                for n, b in RW.servidores().items():
                    self.c_srv.addItem(n, b)
            except Exception:
                pass
            self.e_wusr, self.e_wpwd, self.e_wemi = QLineEdit(), QLineEdit(), QLineEdit()
            self.e_wpwd.setEchoMode(QLineEdit.EchoMode.Password)
            self.e_wusr.setPlaceholderText("usuario web")
            self.e_wpwd.setPlaceholderText("clave web")
            self.e_wemi.setPlaceholderText("emisor")
            self.c_pais = QComboBox()
            for k, n in PAISES.items():
                self.c_pais.addItem(n, k)
            for i, w in enumerate((self.c_srv, self.e_wusr, self.e_wpwd, self.e_wemi, self.c_pais)):
                gw.addWidget(w, 0, i)
            self.f_web.setVisible(False)
            l0.addWidget(self.f_web)
            col.addWidget(c0)

            fila = QHBoxLayout()
            self.b_buscar = boton("Buscar pendientes", "primario", self.buscar)
            self.b_aplicar = boton("Aplicar", "primario", self.aplicar)
            self.b_aplicar.setEnabled(False)
            fila.addWidget(self.b_buscar)
            fila.addWidget(self.b_aplicar)
            fila.addStretch(1)
            fila.addWidget(boton("Copiar informe", fn=self.copiar))
            self.b_html = boton("Informe del día", fn=self.informe_dia)                  # v1.2
            self.b_html.setEnabled(False)
            fila.addWidget(self.b_html)
            self.b_correo = boton("Correo para el cliente", fn=self.correo_cliente)    # v1.2
            self.b_correo.setEnabled(False)
            fila.addWidget(self.b_correo)
            self.b_cr = boton("Abrir Reemisión CR", fn=self.abrir_cr)
            self.b_cr.setVisible(False)
            fila.addWidget(self.b_cr)
            col.addLayout(fila)

            self.f_folio = QWidget()                     # aviso de filtro: «Solo 4402 · Ver todos»
            ff = QHBoxLayout(self.f_folio)
            ff.setContentsMargins(0, 0, 0, 0)
            self.l_folio = QLabel("", objectName="suave")
            ff.addWidget(self.l_folio, 1)
            ff.addWidget(boton("Ver todos los pendientes", fn=self.ver_todos))
            self.f_folio.setVisible(False)
            col.addWidget(self.f_folio)
            if dias:
                self.s_dias.setValue(max(1, min(90, int(dias))))

            self.t = QTableWidget(0, 5)
            self.t.setHorizontalHeaderLabels(["Qué se hace", "Causa", "País", "Cuántos", "Por qué"])
            self.t.verticalHeader().setVisible(False)
            self.t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.t.horizontalHeader().setStretchLastSection(True)
            for i, w in enumerate((290, 230, 90, 70)):
                self.t.setColumnWidth(i, w)
            self.t.itemSelectionChanged.connect(self.ver_grupo)
            col.addWidget(self.t, 3)
            self.det = QPlainTextEdit(readOnly=True)
            self.det.setPlaceholderText("Elige un grupo para ver sus comprobantes.")
            col.addWidget(self.det, 2)
            self.log = QPlainTextEdit(readOnly=True)
            self.log.setMaximumHeight(120)
            col.addWidget(self.log)
            if ST:
                try:
                    self.setStyleSheet(ST.hoja())
                except Exception:
                    pass

        def decir(self, s):
            self.p.linea.emit(s)

        def en_hilo(self, trabajo, fin):
            def w():
                try:
                    r, e = trabajo(), None
                except Exception as ex:
                    r, e = None, ex
                self.p.listo.emit(lambda: fin(r, e))
            threading.Thread(target=w, daemon=True).start()

        def elegir_cfg(self):
            r, _ = QFileDialog.getOpenFileName(self, "mySatcom.config", self.e_cfg.text(), "Config (*.config);;Todos (*)")
            if r:
                self.e_cfg.setText(r)

        def buscar(self):
            self.b_buscar.setEnabled(False)
            self.b_aplicar.setEnabled(False)
            self.log.clear()
            cfg, dias = self.e_cfg.text().strip().strip('"'), self.s_dias.value()
            uapi, capi = self.e_uapi.text().strip(), self.e_capi.text()
            web = self.k_web.isChecked() and (self.c_srv.currentData(), self.e_wusr.text().strip(), self.e_wpwd.text(),
                                             self.e_wemi.text().strip(), self.c_pais.currentData())

            def trabajo():
                pend, cli_web = [], None
                if cfg:
                    self.conn, self.api = leer_config(cfg)
                    p, _ctx = detectar(self.conn, dias, self.api, uapi, capi, log=self.decir)
                    pend += p
                if web and all(web[:4]):
                    hoy = datetime.now().date()
                    p, cli_web = detectar_web(*web, hoy - timedelta(days=dias), hoy, log=self.decir)
                    pend += p
                try:                                     # v1.2: en un servidor Simphony se suma solo
                    simph = detectar_simphony(dias=dias, log=self.decir)
                except Exception as ex:
                    simph = []
                    self.decir("   no se pudo revisar Simphony: %s" % str(ex)[:160])
                pend += simph
                ctx_s = None
                try:                                     # nuevo 1.3: fiscalDB y NoAuthorized* del Api Integraciones
                    p, ctx_s = detectar_simphony_bd(contexto_simphony(), dias, log=self.decir)
                    pend += p
                except Exception as ex:
                    self.decir("   no se pudo revisar fiscalDB de Simphony: %s" % str(ex)[:160])
                self.simph = ctx_s
                if not cfg and not web and not simph and not ctx_s:
                    raise ValueError("Elige el mySatcom.config del cliente (o marca la web con usuario y clave).")
                return pend, cli_web

            def fin(r, e):
                self.b_buscar.setEnabled(True)
                if e:
                    self.decir("ERROR: %s" % e)
                    if self.folios:
                        self.l_folio.setText("Solo %s: no se pudo buscar (mira el mensaje)." % _lista_corta(self.folios))
                    return QMessageBox.warning(self, "Pendientes", str(e))
                self.pend, self.cli_web = r
                if self.folios:                          # abierto desde el dashboard con un folio: solo ese
                    self.todos = self.pend
                    self.pend = filtrar_folio(self.pend, self.folios)
                    self.l_folio.setText("Solo %s: %s" % (_lista_corta(self.folios), "%d pendiente(s)" % len(self.pend) if self.pend else
                                         "no está entre los pendientes de los últimos %d días: ya quedó, o es más viejo "
                                         "(sube Días y busca de nuevo)" % dias))
                    self.f_folio.setVisible(True)
                self.carpeta = ""                    # búsqueda nueva: el próximo informe es otra corrida (seguimiento)
                self.resultados = {}
                self.pintar()
            self.en_hilo(trabajo, fin)

        def pintar(self):
            self.grupos = agrupar(self.pend)
            self.t.setRowCount(0)
            for g in self.grupos:
                i = self.t.rowCount()
                self.t.insertRow(i)
                for j, v in enumerate((TITULO_ACCION[g["accion"]], g["titulo"], PAISES.get(g["pais"], g["pais"] or "?"),
                                       str(g["cantidad"]), g["explicacion"])):
                    it = QTableWidgetItem(v)
                    if j == 0 and AV and g["accion"] in (A_NO, A_REVISAR):   # n30: no reenviar / revisar, deslumbrantes
                        AV.celda(it, "bad" if g["accion"] == A_NO else "warn")
                    self.t.setItem(i, j, it)
            auto, _ = resumen_riesgo(self.pend)
            self.b_aplicar.setText("Aplicar %d corrección(es)" % len(auto) if auto else "Nada automático por aplicar")
            self.b_aplicar.setEnabled(bool(auto))
            self.b_cr.setVisible(any(p["accion"] == A_CR for p in self.pend))
            self.b_correo.setEnabled(True)
            self.b_html.setEnabled(True)
            self.decir("Listo: %d pendiente(s), %d automático(s), %d para revisar." % (
                len(self.pend), len(auto), len(self.pend) - len(auto)))
            if self.grupos:
                self.t.selectRow(0)

        def ver_grupo(self):
            filas = sorted({i.row() for i in self.t.selectedIndexes()})
            if not filas:
                return
            g = self.grupos[filas[0]]
            self.det.setPlainText(g["explicacion"] + "\n\n" + "\n".join(
                "%-12s %-24s %-10s %s%s" % (p["bill"] or p["id_externo"], p["numero"][:24], p["fecha"][:10], p["mensaje"][:110],
                                           "  ->  " + self.resultados[_llave(p)] if _llave(p) in self.resultados else "")
                for p in g["items"]))

        def aplicar(self):
            if SS and SS.solo_lectura():
                return QMessageBox.warning(self, "Candado", "El candado de solo lectura está puesto: no se envía nada.")
            cli_api = None
            if any(p["accion"] in (A_MISMO, A_NUEVO) for p in self.pend):
                try:
                    cli_api = cliente_api(self.api or {}, self.e_uapi.text().strip(), self.e_capi.text())
                except Exception as ex:
                    return QMessageBox.warning(self, "API", str(ex))
            self.b_aplicar.setEnabled(False)
            self.decir("Preparando el envío (lectura)…")

            def preparar():
                return preparar_envio(self.conn, self.pend, log=self.decir) if self.conn else ([], None)

            def listo(r, e):
                if e:
                    self.b_aplicar.setEnabled(True)
                    return QMessageBox.warning(self, "Pendientes", str(e))
                _listos, sec = r
                self.pintar()
                auto, lineas = resumen_riesgo(self.pend)
                if not auto:
                    return QMessageBox.information(self, "Pendientes", "Después de revisar, no queda nada automático.")
                texto = "\n".join(lineas) + "\n\nNo se puede deshacer. ¿Aplicar?"
                if QMessageBox.question(self, "Confirmar", texto) != QMessageBox.StandardButton.Yes:
                    self.b_aplicar.setEnabled(True)
                    return self.decir("Cancelado: no se envió nada.")
                self.carpeta = carpeta_salida("folio_" if self.folios else "")

                def enviar():
                    return aplicar(self.conn, cli_api, auto, sec, log=self.decir, cliente_web=self.cli_web,
                                   carpeta=self.carpeta, simphony=self.simph)

                def fin(res, e2):
                    if e2:
                        self.decir("ERROR: %s" % e2)
                    self.resultados = res or {}
                    ruta = guardar_informe(self.pend, self.resultados, self.carpeta, fuente=_servidor(self.conn),
                                           parcial=bool(self.folios))
                    self.decir("Informe: %s" % ruta)
                    try:                                 # v1.2: queda en el expediente del incidente activo
                        if SS:
                            ok = sum(1 for r in self.resultados.values() if str(r).startswith("HTTP"))
                            SS.anotar_evidencia("Pendientes", "Pendientes: reenvío con un solo OK",
                                                "Se revisaron %d comprobantes pendientes y se reenviaron %d" % (
                                                    len(self.pend), ok), "", archivos=(ruta,))
                    except Exception:
                        pass
                    self.ver_grupo()
                    if (self.conn or self.simph) and enviados(self.pend, self.resultados):    # ¿quedaron? (solo lectura)
                        self.decir("En 1 minuto miro si quedaron autorizados (solo lectura)…")
                        self._verificar(0)
                self.en_hilo(enviar, fin)
            self.en_hilo(preparar, listo)

        def ver_todos(self):
            self.folios = []
            self.f_folio.setVisible(False)
            if self.todos and not self.resultados:
                self.pend, self.todos = self.todos, []
                self.pintar()
            else:
                self.buscar()

        def _verificar(self, i):
            """¿Quedaron?: a los 1, 3 y 6 minutos del envío mira cada reenviado en log_tramas_flip y lo anota en el resultado."""
            carpeta, pend, res, conn, parcial = self.carpeta, self.pend, self.resultados, self.conn, bool(self.folios)
            simph = self.simph                           # nuevo 1.3
            espera = ESPERAS_VERIFICACION[i] - (ESPERAS_VERIFICACION[i - 1] if i else 0)

            def mirar():
                return verificar_reenvios(conn, pend, res, log=self.decir, simphony=simph)

            def fin(r, e):
                if self.resultados is not res:                 # hubo otra búsqueda: esta verificación ya no aplica
                    return
                if e:
                    return self.decir("No se pudo verificar el reenvío: %s" % str(e)[:160])
                ok, mal, falta = r
                final = not falta or i + 1 >= len(ESPERAS_VERIFICACION)
                self.decir(texto_verificacion(ok, mal, falta, final))
                try:
                    guardar_informe(pend, res, carpeta, fuente=_servidor(conn), parcial=parcial)
                except Exception:
                    pass
                self.ver_grupo()
                if not final:
                    self._verificar(i + 1)
                elif mal:
                    QMessageBox.information(self, "¿Quedaron?", texto_verificacion(ok, mal, falta, True))
            QTimer.singleShot(espera * 1000, lambda: self.en_hilo(mirar, fin))

        def copiar(self):
            QApplication.clipboard().setText(informe(self.pend, self.resultados))
            self.decir("Informe copiado.")

        def informe_dia(self):
            """v1.2: el informe en HTML, en la carpeta de datos, y se abre en el navegador."""
            carpeta = self.carpeta = self.carpeta or carpeta_salida("folio_" if self.folios else "")   # abrirlo otra vez no cuenta como revisión nueva
            try:
                inc = (SS.incidente_actual() if SS else None) or {}
            except Exception:
                inc = {}
            guardar_informe(self.pend, self.resultados, carpeta, inc.get("cliente", ""), self.s_dias.value(),
                            fuente=_servidor(self.conn), parcial=bool(self.folios))
            ruta = os.path.join(carpeta, "informe.html")
            self.decir("Informe del día: %s" % ruta)
            try:
                os.startfile(ruta)
            except Exception:
                pass

        def correo_cliente(self):
            """v1.2: asunto + cuerpo editables y la evidencia en CSV; no se envía nada, se copia."""
            import cierre as CI
            from PySide6.QtWidgets import QDialog
            d = QDialog(self)
            d.setWindowTitle("Correo de cierre para el cliente")
            d.resize(760, 640)
            v = QVBoxLayout(d)
            g = QGridLayout()
            e_hotel, e_contacto, e_caso = QLineEdit(), QLineEdit(), QLineEdit()
            e_hotel.setPlaceholderText("hotel (vacío = los códigos de hotel)")
            e_contacto.setPlaceholderText("nombre de quien recibe (opcional)")
            e_caso.setPlaceholderText("número de caso (opcional)")
            try:                                         # prellenar con el incidente activo (ticket y cliente)
                inc = (SS.incidente_actual() if SS else None) or {}
            except Exception:
                inc = {}
            e_hotel.setText(inc.get("cliente", ""))
            e_caso.setText(inc.get("ticket", ""))
            for i, (t, w) in enumerate((("Hotel", e_hotel), ("Para", e_contacto), ("Caso", e_caso))):
                g.addWidget(QLabel(t), 0, 2 * i)
                g.addWidget(w, 0, 2 * i + 1)
            v.addLayout(g)
            e_asunto = QLineEdit()
            v.addWidget(e_asunto)
            txt = QPlainTextEdit()
            v.addWidget(txt, 1)
            hasta = datetime.now().date()
            desde = hasta - timedelta(days=self.s_dias.value())

            def armar():
                a, c = CI.correo(self.pend, self.resultados, hotel=e_hotel.text().strip(),
                                 contacto=e_contacto.text().strip(), caso=e_caso.text().strip(),
                                 desde=desde.strftime("%d/%m/%Y"), hasta=hasta.strftime("%d/%m/%Y"))
                e_asunto.setText(a)
                txt.setPlainText(c)
            for w in (e_hotel, e_contacto, e_caso):
                w.editingFinished.connect(armar)
            armar()
            fila = QHBoxLayout()

            def copiar():
                QApplication.clipboard().setText(txt.toPlainText())
                self.decir("Correo copiado (pégalo en el correo; el asunto está arriba).")

            def guardar():
                carpeta = self.carpeta or carpeta_salida("folio_" if self.folios else "")
                r1, r2 = CI.guardar(carpeta, e_asunto.text(), txt.toPlainText(),
                                    CI.evidencia_csv(self.pend, self.resultados))
                self.decir("Correo: %s  ·  Evidencia (adjuntar): %s" % (r1, r2))
                try:
                    if SS:
                        SS.anotar_evidencia("Pendientes", "Correo de cierre al cliente",
                                            "Se preparó para el cliente el correo de cierre con el detalle por folio",
                                            e_asunto.text(), archivos=(r1, r2))
                except Exception:
                    pass
                try:
                    os.startfile(carpeta)                    # Windows: abre la carpeta para adjuntar el CSV
                except Exception:
                    pass
            fila.addWidget(boton("Copiar asunto", fn=lambda: QApplication.clipboard().setText(e_asunto.text())))
            fila.addWidget(boton("Copiar correo", "primario", copiar))
            fila.addWidget(boton("Guardar correo y evidencia", fn=guardar))
            fila.addStretch(1)
            v.addLayout(fila)
            if ST:
                try:
                    d.setStyleSheet(ST.hoja())
                except Exception:
                    pass
            d.exec()

        def abrir_cr(self):
            ruta = guardar_informe(self.pend, self.resultados, self.carpeta or None, fuente=_servidor(self.conn),
                                   parcial=bool(self.folios))
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reemision_cr.py")
            self.decir("Costa Rica: lista en %s" % os.path.join(os.path.dirname(ruta), "costa_rica_reemision.txt"))
            if os.path.isfile(script):
                import subprocess
                orden = ([sys.executable, "--ejecutar", script] if getattr(sys, "frozen", False)   # en el .exe va
                         else [sys.executable, script])                  # por --ejecutar (antes abría otro Centro)
                subprocess.Popen(orden, cwd=os.path.dirname(script))
            else:
                QMessageBox.information(self, "Reemisión CR", "Abre la tarjeta «Reemisión Costa Rica» con esa lista.")

    app = QApplication.instance() or QApplication(sys.argv)
    if ST:
        try:
            ST.preparar(app)
        except Exception:
            pass
    v = Ventana()
    if v.folios:                                         # desde el dashboard: busca sola (solo lectura) y muestra ese folio
        v.f_folio.setVisible(True)
        if v.e_cfg.text().strip():
            v.l_folio.setText("Buscando %s en la BD (solo lectura)…" % _lista_corta(v.folios))
            QTimer.singleShot(400, v.buscar)
        else:
            v.l_folio.setText("Solo %s: elige el mySatcom.config del cliente y pulsa Buscar pendientes." % _lista_corta(v.folios))
    v.show()
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pendientes: detecta, agrupa y propone (el envío solo desde la ventana).")
    ap.add_argument("--ensayo", action="store_true", help="imprime el plan desde la BD y sale (solo lectura)")
    ap.add_argument("--config", default="")
    ap.add_argument("--dias", type=int, default=7)
    ap.add_argument("--html", action="store_true", help="con --ensayo: guarda y abre el «Informe del día» (v1.2)")
    ap.add_argument("--cliente", default="", help="nombre para el título del informe")
    ap.add_argument("folio", nargs="*", help="abre la ventana solo con estos folios (BillNo, IdExterno o número) y busca sola")
    a = ap.parse_args(argv)
    if a.ensayo:
        try:
            pend, ctx = [], {}
            cfg = a.config or config_del_perfil()
            if cfg or not os.path.isdir(r"C:\Micros\Harmonized\Documents"):
                conn, api = leer_config(cfg)
                pend, ctx = detectar(conn, a.dias, api)
            pend += detectar_simphony(dias=a.dias)
            try:                                         # nuevo 1.3: fiscalDB y NoAuthorized* del CAPS
                pend += detectar_simphony_bd(contexto_simphony(), a.dias)[0]
            except Exception as ex:
                print("   no se pudo revisar fiscalDB de Simphony: %s" % str(ex)[:160])
        except Exception as ex:
            print("ERROR: %s" % ex)
            return 1
        print(informe(pend))
        if a.html:
            carpeta = carpeta_salida()
            guardar_informe(pend, None, carpeta, a.cliente, a.dias, ctx, fuente=_servidor(conn if cfg else None))
            ruta = os.path.join(carpeta, "informe.html")
            print("Informe del día: %s" % ruta)
            try:
                os.startfile(ruta)                       # Windows: lo abre en el navegador
            except Exception:
                pass
        return 0
    try:
        gui(folios=a.folio, dias=((a.dias if a.dias != 7 else 30) if a.folio else None))   # un folio puede ser más viejo
    except ImportError:
        print("Falta la libreria de la interfaz:  pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    if "--ensayo" not in sys.argv and "-h" not in sys.argv and "--help" not in sys.argv:
        try:
            import satcom_theme as _acceso
            _acceso.exigir_clave_o_salir("Pendientes")
        except ImportError:
            sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    sys.exit(main())
