#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
conciliador.py - Conciliador de consecutivos y rechazos desde la BD (Centro de herramientas SatcomLa).

Pestaña 1 · Consecutivos
    Cruza sat_logging.dbo.log_tramas_flip con la tabla de secuenciales (sc_emision_documento) y, si se pega, la lista
    de folios / bills de OPERA. Encuentra:
        NUMERO REPETIDO      dos folios distintos con el mismo número fiscal
        FOLIO DOBLE          el mismo folio (id_externo) quedó bien con dos números (factura duplicada)
        SOBRE EL SIGUIENTE   hay comprobantes con número >= ed_num_siguiente: la próxima factura choca
        FUERA DE RANGO       número fuera de SecuenciaInicio..SecuenciaFin de su resolución
        HUECO                números que faltan dentro de una serie (consumidos por un 'procesar' de más, otro canal...)
        POR REPROCESAR       el último intento del folio quedó en error y ya tiene número -> va a la lista del lote
        SIN NUMERO           el último intento quedó en error y no tiene número
        PENDIENTE            sin estado hace más de N horas
        NO LLEGO A FLIP      bill de la lista de OPERA que no aparece en log_tramas_flip (caso Plaza Danta)
    La salida "lista.txt" (bill número IdRequerimiento) entra directo al "Reproceso en lote" del Extractor RX.

Pestaña 2 · Rechazos BD
    Lee co_comprobante_rechazado (sat_comprobante), agrupa por emisor y código/mensaje y lo cruza con las causas
    conocidas del Doctor de tramas. Deja radar_bd.json para el radar del Centro de control (rechazos que no pasan
    por el OFIS: Simphony, POS, envíos de mySatcom). Las columnas se descubren en la BD (no hay DDL fijo): se puede
    elegir cuál es cuál.

Las dos pestañas arman también el T-SQL equivalente (solo lectura) para servidores sin el .exe.
Solo lee: no hace UPDATE ni INSERT. La conexión usa la misma lógica del Reprocesador de tramas (ODBC / python-tds).

Uso:  python conciliador.py            ventana
"""
import base64
import csv
import gzip
import json
import os
import re
import sys
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

VERSION = "1.3"                                        # cambio: agrupa los intentos por FolioNo (no por id_externo)
# cambio v1.1: consecutivos por pais (EC est-punto-secuencial, CR 20 digitos) y por tipo de documento

PATRON_ERROR = re.compile(r"ERR|FALL|FAIL|RECHAZ|DEVUEL|NO\s*AUTORIZ|INVALID|EXCEP|DENEG|ANULAD|TIMEOUT", re.I)   # = Reprocesador (cambio: FAIL, el FAILURE del OFIS)
NIVEL = {"NUMERO REPETIDO": "ERROR", "FOLIO DOBLE": "ERROR", "SOBRE EL SIGUIENTE": "ERROR", "FUERA DE RANGO": "AVISO",
         "HUECO": "AVISO", "POR REPROCESAR": "AVISO", "SIN NUMERO": "AVISO", "PENDIENTE": "AVISO",
         "NO LLEGO A FLIP": "ERROR"}
ORDEN = list(NIVEL)
SALTO = 1000                                             # diferencia a partir de la cual no se cuenta como hueco


# --------------------------------------------------------------------------
# Lógica (sin BD: se prueba con listas de dicts)
# --------------------------------------------------------------------------
# Estado numerico de log_tramas_flip (smallint), visto en el lab JAM\MSSQLSATCOM 26/11/2026:
#   NULL = sin procesar · 1 = procesado con numero · 2 = error de validacion · 3 = error al asignar secuencia
ESTADOS_NUM = {"1": "ok", "2": "error", "3": "error"}   # nuevo: se puede ampliar si otra instalacion usa otros


def clase_estado(estado):
    e = ("" if estado is None else str(estado)).strip()
    if not e or e.upper() == "NULL":
        return ""
    if re.fullmatch(r"-?\d+", e):                       # cambio: estado numerico (smallint)
        return ESTADOS_NUM.get(e, "ok")
    return "error" if PATRON_ERROR.search(e) else "ok"


def numero_partes(numero):
    """'001-FE-01-FE100001' -> ('001-FE-01-FE', 100001); 'FE116984' -> ('FE', 116984); '' -> ('', None).
    Ecuador '002-001-000183188' -> ('002-001-', 183188): la serie es establecimiento-punto.
    Costa Rica '00100001010000000123' -> ('001-00001-01-', 123): sucursal (3), terminal (5), tipo (2) y numero (10)."""
    s = ("" if numero is None else str(numero)).strip()
    m = re.fullmatch(r"(\d{3})(\d{5})(\d{2})(\d{10})", s)          # nuevo v1.1: consecutivo de Hacienda CR
    if m:
        return "%s-%s-%s-" % m.groups()[:3], int(m.group(4))
    m = re.fullmatch(r"(\d{3})-?(\d{3})-?(\d{9})", s)               # nuevo v1.1: SRI Ecuador (con o sin guiones)
    if m and ("-" in s or len(s) == 15):
        return "%s-%s-" % m.groups()[:2], int(m.group(3))
    m = re.match(r"^(.*?)(\d+)$", s)
    if not m or s.upper() in ("NULL", "0"):
        return "", None
    return m.group(1), int(m.group(2))


TIPOS_DOC = OrderedDict([                               # nuevo v1.1: codigos de tipo que usan las tablas de cada pais
    ("FACTURA", {"1", "FACTURA", "FE", "FA", "FV", "FAC", "FACTURAELECTRONICA"}),
    ("NCREDITO", {"4", "91", "3", "NCREDITO", "NC", "NOTACREDITO", "NOTADECREDITO"}),
    ("NDEBITO", {"5", "92", "2", "NDEBITO", "ND", "NOTADEBITO", "NOTADEDEBITO"}),
])


def _cod(v):
    v = re.sub(r"[\s_\-]", "", "" if v is None else str(v)).upper()
    return (v.lstrip("0") or "0") if v.isdigit() else v


def tipo_doc(v):
    """'FACTURA' / 'NCREDITO' / 'NDEBITO' desde FolioType o el codigo de la tabla ('' si no se reconoce).
    El 2 es ND en Costa Rica y el 3 NC: en Ecuador son 05 y 04 (no chocan con los de factura)."""
    c = _cod(v)
    return next((k for k, cods in TIPOS_DOC.items() if c in cods), "")


def cabecera_trama(trama, tope=6000):                    # nuevo v1.1: sin descomprimir el JSON entero
    """{tipo, pais, hotel, terminal} de la trama FLIP leyendo solo el comienzo del JSON. {} si no se puede."""
    import zlib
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
    for k, campo in (("tipo", "FolioType"), ("pais", "CountryCode"), ("hotel", "HotelCode"), ("terminal", "TerminalId")):
        m = re.search(r'"%s"\s*:\s*"([^"]*)"' % campo, texto)
        if m:
            out[k] = m.group(1)
    m = re.search(r'"FolioNo"\s*:\s*"?([^",}\s]*)', texto)        # nuevo v1.3: FolioNo (llave del folio)
    if not m:                                                      # nuevo v1.3: si viene tarde en el JSON, se lee entero
        for datos in (raw[4:], raw):
            try:
                m = re.search(r'"FolioNo"\s*:\s*"?([^",}\s]*)',
                              zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(datos).decode("utf-8", "replace"))
                break
            except zlib.error:
                continue
    if m and m.group(1).strip() not in ("", "0", "null"):
        out["folio"] = m.group(1).strip()
    if out.get("tipo") and not tipo_doc(out["tipo"]):      # Opera Cloud: FolioType "1" y el tipo en QueueName
        m = re.search(r'"QueueName"\s*:\s*"([^"]*)"', texto)
        if m and tipo_doc(m.group(1)):
            out["tipo"] = m.group(1)
    return out


def json_de_trama(trama):                                # nuevo: lo usa tambien el chequeo integral (Diagnostico)
    """El JSON de OPERA desde la trama FLIP: Base64 de (largo de 4 bytes + GZip(JSON)). None si no se puede."""
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", str(trama or "")) + "==")
        for datos in (raw[4:], raw):
            try:
                texto = gzip.decompress(datos).decode("utf-8", "replace")
                break
            except OSError:
                continue
        else:
            return None
        js = json.loads(texto)
        return js if isinstance(js, dict) else None
    except (ValueError, TypeError, AttributeError):
        return None


def bill_de_trama(trama):
    """BillNo (o FiscalFolioId) desde la trama FLIP. '' si no se puede."""
    di = (json_de_trama(trama) or {}).get("DocumentInfo", {})
    return str(di.get("BillNo") or di.get("FiscalFolioId") or "")


def txs_de_tramas(tramas):                               # nuevo: tramas de la BD -> mismo formato que flip_rx.leer_logs
    """Para mapa_buckets.mapear: [dict(json, hotel, bill, folio, fiscalid)]."""
    out = []
    for t in tramas:
        js = json_de_trama(t)
        if not js:
            continue
        di = js.get("DocumentInfo", {})
        fh = js.get("FolioInfo", {}).get("FolioHeaderInfo", {})
        out.append(dict(json=js, hotel=str(di.get("HotelCode") or ""), bill=str(di.get("BillNo") or fh.get("BillNo") or ""),
                        folio=str(fh.get("FolioNo") or ""), fiscalid=str(di.get("FiscalFolioId") or "")))
    return out


def _sec_de_serie(serie, secuenciales, doc=""):
    """Fila de secuenciales de la serie. None si no hay o si hay más de una (ambiguo).
    Con prefijo (CO): la fila cuyo Prefijo termina la serie. Sin prefijo (EC, CR): por establecimiento y punto
    (ed_id_establecimiento / ed_id_punto o sus codigos) y el tipo de documento (cambio v1.1)."""
    def del_tipo(cands):
        if doc and any(tipo_doc(s.get("ed_tipo_documento")) for s in cands):
            return [s for s in cands if tipo_doc(s.get("ed_tipo_documento")) == doc]
        return cands
    cands = [s for s in secuenciales if s.get("Prefijo") and serie.upper().endswith(str(s["Prefijo"]).upper())]
    if cands:
        cands = del_tipo(cands) if len(cands) > 1 else cands
        return cands[0] if len(cands) == 1 else None
    partes = [p for p in serie.split("-") if p]
    if len(partes) not in (2, 3) or not all(p.isdigit() for p in partes):
        return None
    est, punto = _cod(partes[0]), _cod(partes[1])
    if len(partes) == 3 and not doc:                     # CR: el tipo va dentro del consecutivo
        doc = {"1": "FACTURA", "3": "NCREDITO", "2": "NDEBITO"}.get(_cod(partes[2]), "")
    cands = [s for s in secuenciales
             if _cod(s.get("establecimiento_codigo") or s.get("ed_id_establecimiento")) == est
             and _cod(s.get("punto_codigo") or s.get("ed_id_punto")) == punto]
    cands = del_tipo(cands)
    return cands[0] if len(cands) == 1 else None


def _numero(serie, n):                                  # nuevo v1.1: con los ceros de su pais
    if re.fullmatch(r"\d{3}-\d{3}-", serie or ""):
        return "%s%09d" % (serie, n)
    if re.fullmatch(r"\d{3}-\d{5}-\d{2}-", serie or ""):
        return "%s%010d" % (serie, n)
    return "%s%s" % (serie, n)


def _et(serie, doc):                                     # nuevo v1.1: como se muestra la serie
    return ("%s %s" % (serie, doc)).strip() if doc else serie


def _motivo(f):                                         # nuevo: estado + detalle_proceso (el mensaje del error)
    e, d = str(f.get("estado") or "").strip(), re.sub(r"\s*\[carga_log [^\]]*\]", "", str(f.get("detalle_proceso") or "")).strip()
    return (e + (" · " + d if d and d != e else ""))[:140]


def llave_folio(f):                                      # nuevo v1.3
    """Llave del folio para agrupar intentos: hotel|FolioNo|tipo de documento.
    id_externo (FiscalFolioId) cambia en cada envio de Opera (HRSJ 03/12): con FolioNo los reenvios quedan juntos.
    El tipo va en la llave porque la factura y la NC del mismo folio son documentos distintos.
    Sin FolioNo (trama ilegible o filas viejas) se usa id_externo, como antes."""
    folio = str(f.get("folio") or "").strip()
    if folio:
        return "%s|%s|%s" % (str(f.get("hotel") or "").strip().upper(), folio, f.get("doc") or tipo_doc(f.get("tipo")))
    return str(f.get("id_externo") or "")


def _folio_de(intentos):                                 # nuevo v1.3: como se muestra el folio
    for x in reversed(intentos):
        if str(x.get("folio") or "").strip():
            return str(x["folio"]).strip()
    return str(intentos[-1].get("id_externo") or intentos[-1].get("id") or "") if intentos else ""


def conciliar(filas, secuenciales=(), bills_opera=(), horas_pendiente=2, max_huecos=200, ahora=None):
    """filas: dict(id, id_externo, numero_comprobante, fecha_in, estado, id_req, bill[, folio, hotel, tipo]).
    Los intentos se agrupan por llave_folio (FolioNo); cada hallazgo trae 'folio' (FolioNo, para mostrar) e
    'id_externo' (el del ultimo intento, para buscar en la BD).
    secuenciales: dict(llave, valor (siguiente), Prefijo, SecuenciaInicio, SecuenciaFin, ...).
    Devuelve dict(hallazgos=[...], plan=[(bill, numero, id_req)], resumen=Counter)."""
    ahora = ahora or datetime.now()
    H = []

    def h(tipo, serie="", numero="", id_externo="", detalle="", folio=""):
        H.append(dict(tipo=tipo, nivel=NIVEL[tipo], serie=serie, numero=str(numero), id_externo=str(id_externo or ""),
                      detalle=detalle, folio=str(folio or id_externo or "")))     # nuevo v1.3: folio = FolioNo
    por_folio = defaultdict(list)
    por_numero = defaultdict(set)
    series = defaultdict(set)
    for f in filas:
        f = dict(f)
        f["clase"] = clase_estado(f.get("estado"))
        f["serie"], f["n"] = numero_partes(f.get("numero_comprobante"))
        f["doc"] = tipo_doc(f.get("tipo"))               # nuevo v1.1: factura y NC llevan secuencias distintas
        f["llave"] = llave_folio(f)                      # cambio v1.3: por FolioNo, no por id_externo
        por_folio[f["llave"] or str(f.get("id") or "")].append(f)
        if f["n"] is not None:
            por_numero[(f["serie"], f["doc"], f["n"])].add(f["llave"])
            series[(f["serie"], f["doc"])].add(f["n"])
    # número repetido entre folios distintos (del mismo tipo de documento)
    for (serie, doc, n), folios in sorted(por_numero.items()):
        folios.discard("")
        if len(folios) > 1:
            exts = sorted({str(x.get("id_externo") or "") for k in folios for x in por_folio[k]} - {""})
            h("NUMERO REPETIDO", _et(serie, doc), _numero(serie, n), ", ".join(exts),
              "%d folios con el mismo número" % len(folios),
              ", ".join(sorted({_folio_de(por_folio[k]) for k in folios})))
    plan = []
    for llave, intentos in por_folio.items():
        intentos.sort(key=lambda x: str(x.get("fecha_in") or ""))
        folio = _folio_de(intentos)                      # cambio v1.3: lo que se muestra (FolioNo)
        ext = str(intentos[-1].get("id_externo") or "") or ("" if intentos[-1].get("folio") else llave)   # cambio v1.3: id_externo del ultimo intento (para la BD)
        buenos = {(x["serie"], x["n"]) for x in intentos if x["clase"] == "ok" and x["n"] is not None}
        if len(buenos) > 1:
            h("FOLIO DOBLE", "", ", ".join(_numero(*b) for b in sorted(buenos)), ext,
              ("el folio quedó procesado con %d números: revisar si hay factura duplicada. Si el segundo envío salió de un "
               "reenvío de folio fiscal desde Opera (Resend Fiscal Folio), la primera ya es válida: anular la repetida con "
               "nota de crédito y restringir ese permiso en Opera Cloud." % len(buenos)), folio)     # cambio 1.2 (tickets Zoho 09/12/2026)
        ult = intentos[-1]
        if ult["clase"] == "error" and not buenos:
            if ult["n"] is not None:
                h("POR REPROCESAR", _et(ult["serie"], ult["doc"]), ult.get("numero_comprobante"), ext, _motivo(ult), folio)
                id_req = str(ult.get("id_req") or "")
                plan.append((ult.get("bill") or ext, str(ult.get("numero_comprobante")),
                             id_req if re.fullmatch(r"\d{15,}", id_req) else ""))
            else:
                h("SIN NUMERO", "", "", ext, _motivo(ult), folio)
        elif ult["clase"] == "":
            try:
                t = ult.get("fecha_in")
                t = t if isinstance(t, datetime) else datetime.fromisoformat(str(t)[:19])
                if ahora - t > timedelta(hours=horas_pendiente):
                    h("PENDIENTE", _et(ult["serie"], ult["doc"]), ult.get("numero_comprobante") or "", ext,
                      "sin estado desde %s" % t.strftime("%Y-%m-%d %H:%M"), folio)
            except (ValueError, TypeError):
                pass
    # contra la tabla de secuenciales
    for (serie, doc), nums in sorted(series.items()):
        etq = _et(serie, doc)
        s = _sec_de_serie(serie, secuenciales, doc) if serie else None
        if s:
            try:
                sig = int(s.get("valor"))
                altos = sorted(n for n in nums if n >= sig)
                if altos:
                    h("SOBRE EL SIGUIENTE", etq, _numero(serie, altos[-1]), "",
                      "ed_num_siguiente=%d (fila %s) y ya hay %d comprobante(s) con número >= ese: la próxima factura "
                      "choca" % (sig, s.get("llave"), len(altos)))
            except (TypeError, ValueError):
                pass
            try:
                ini, fin = int(s.get("SecuenciaInicio")), int(s.get("SecuenciaFin"))
                fuera = sorted(n for n in nums if not ini <= n <= fin)
                if fuera:
                    h("FUERA DE RANGO", etq, ", ".join(str(n) for n in fuera[:6]), "",
                      "%d número(s) fuera del rango %d-%d de la resolución %s" % (len(fuera), ini, fin, s.get("Resolucion", "")))
            except (TypeError, ValueError):
                pass
        if len(nums) > 1:
            orden = sorted(nums)
            faltan, saltos = [], []
            for a, b in zip(orden, orden[1:]):
                if b - a > SALTO:                            # un salto grande no es un hueco: otra resolución o un número suelto
                    saltos.append((a, b))
                elif b - a > 1:
                    faltan.extend(range(a + 1, b))
            if faltan:
                h("HUECO", etq, rangos(faltan[:max_huecos]), "",
                  "%d número(s) sin comprobante entre %d y %d%s%s" % (
                      len(faltan), orden[0], orden[-1],
                      " (se muestran %d)" % max_huecos if len(faltan) > max_huecos else "",
                      "; saltos sin contar: %s" % ", ".join("%d->%d" % x for x in saltos[:3]) if saltos else ""))
    # lista de OPERA
    if bills_opera:
        vistos = ({str(f.get(k) or "").strip() for f in filas for k in ("bill", "id_externo", "folio")}   # cambio v1.3
                  | {k for k in por_folio if "|" not in k})
        for b in bills_opera:
            if str(b).strip() and str(b).strip() not in vistos:
                h("NO LLEGO A FLIP", "", "", b, "no aparece en log_tramas_flip en el periodo: revisar la interfaz OPERA -> OFIS")
    H.sort(key=lambda x: (ORDEN.index(x["tipo"]), x["serie"], x["numero"]))
    return dict(hallazgos=H, plan=plan, resumen=Counter(x["tipo"] for x in H), folios=len(por_folio))


def rangos(nums):
    """[880, 881, 882, 890] -> '880 a 882, 890'."""
    out, i = [], 0
    nums = sorted(nums)
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else "%d a %d" % (nums[i], nums[j]))
        i = j + 1
    return ", ".join(out)


def texto_plan(plan):
    """Formato de 'Reproceso en lote' del Extractor RX: bill<TAB>número<TAB>IdRequerimiento."""
    return "\n".join(["# bill\tnumero\tIdRequerimiento  (generado por el Conciliador %s)" % datetime.now().strftime("%Y-%m-%d %H:%M")] +
                     ["%s\t%s\t%s" % p for p in plan]) + "\n"


def leer_bills(texto):
    return [b for b in re.split(r"[\s,;|]+", texto or "") if b]


# ---- rechazos
PISTAS_COL = OrderedDict([
    ("fecha", r"fecha|date"),
    ("codigo", r"codigo|cod_|code|estado"),
    ("mensaje", r"mensaje|descrip|motivo|error|detalle|observ"),
    ("emisor", r"emisor|ruc|nit"),
    ("numero", r"numero|num_doc|documento|comprobante"),
])


def adivinar_columnas(cols):
    """{rol: columna} con la primera columna que encaja en cada rol (sin repetir)."""
    out, usadas = {}, set()
    for rol, pat in PISTAS_COL.items():
        c = next((x for x in cols if x not in usadas and re.search(pat, x, re.I)), "")
        out[rol] = c
        if c:
            usadas.add(c)
    return out


def _ruta_columnas():
    try:
        import satcom_sesion
        return satcom_sesion.ruta("rechazos_columnas.json")
    except ImportError:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "rechazos_columnas.json")


def guardar_columnas(cols):                              # nuevo: la eleccion manual se recuerda
    with open(_ruta_columnas(), "w", encoding="utf-8") as f:
        json.dump(cols, f, ensure_ascii=False, indent=1)


def columnas_guardadas(disponibles=None):
    """Las columnas elegidas a mano la ultima vez (solo las que siguen existiendo)."""
    try:
        with open(_ruta_columnas(), encoding="utf-8") as f:
            cols = json.load(f)
    except (OSError, ValueError):
        return {}
    if disponibles is not None:
        cols = {k: v for k, v in cols.items() if v in disponibles}
    return cols


def _causa(mensaje, codigo=""):
    """Causa conocida del Doctor: primero por el código (ZD07, 45...) y luego por el texto del mensaje."""
    try:
        import doctor_tramas as DT
    except ImportError:
        return "", ""
    for texto in ([codigo] if codigo else []) + [mensaje]:
        for patron, causa, accion, _ in DT.MENSAJES:
            if texto and re.search(patron, texto, re.I):
                return causa, accion
    return "", ""


def agrupar_rechazos(filas):
    """filas: dict(fecha, codigo, mensaje, emisor, numero). -> [dict(emisor, codigo, cantidad, ultimo, ejemplo, causa, accion)]."""
    g = OrderedDict()
    for f in filas:
        msg = re.sub(r"\s+", " ", str(f.get("mensaje") or "")).strip()
        cod = str(f.get("codigo") or "").strip() or (re.search(r"\b[A-Z]{2,4}\d{2,3}[a-z]?\b|\b\d{2,4}\b", msg) or [""])[0]
        k = (str(f.get("emisor") or "").strip(), cod or msg[:40])
        x = g.setdefault(k, dict(emisor=k[0], codigo=k[1], cantidad=0, ultimo="", ejemplo=msg[:160], numeros=[]))
        x["cantidad"] += 1
        t = str(f.get("fecha") or "")[:19]
        if t > x["ultimo"]:
            x["ultimo"], x["ejemplo"] = t, msg[:160] or x["ejemplo"]
        if f.get("numero") and len(x["numeros"]) < 8:
            x["numeros"].append(str(f["numero"]))
    out = sorted(g.values(), key=lambda x: -x["cantidad"])
    for x in out:
        x["causa"], x["accion"] = _causa(x["ejemplo"], x["codigo"])
    return out


def radar_bd(grupos, ruta):
    """Lo deja para el radar del Centro de control (se lee si tiene menos de 24 h)."""
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(dict(creado=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), grupos=grupos), f, ensure_ascii=False, indent=1)
    return ruta


# ---- T-SQL equivalente (solo lectura)
def sql_columnas():
    return "\n".join([
        "-- Paso 1: columnas de las tablas (para elegirlas en el Conciliador). Solo lectura.",
        "SELECT TABLE_CATALOG base, TABLE_NAME tabla, COLUMN_NAME columna, DATA_TYPE tipo",
        "FROM sat_comprobante.INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'co_comprobante_rechazado'",
        "UNION ALL SELECT TABLE_CATALOG, TABLE_NAME, COLUMN_NAME, DATA_TYPE",
        "FROM sat_logging.INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'log_tramas_flip'",
        "UNION ALL SELECT TABLE_CATALOG, TABLE_NAME, COLUMN_NAME, DATA_TYPE",
        "FROM sat_catalogo.INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'sc_emision_documento' ORDER BY 2, 3;",
    ])


def _ident(c):
    return "[" + str(c).replace("]", "]]") + "]"


def sql_consecutivos(dias=7, tabla="sat_logging.dbo.log_tramas_flip"):
    """Repetidos, folios dobles y el máximo por serie contra ed_num_siguiente."""
    return "\n".join([
        "-- Conciliador de consecutivos (solo lectura)",
        ("DECLARE @desde datetime = DATEADD(day, -%d, GETDATE());" % int(dias)) if dias and int(dias) > 0
        else "DECLARE @desde datetime = '19000101';   -- Todo",
        # cambio v1.3: el folio es hotel|FolioNo|FolioType de la trama (id_externo cambia en cada envio);
        # sin FolioNo legible queda id_externo. Necesita SQL Server 2016+ (DECOMPRESS / JSON_VALUE).
        "IF OBJECT_ID('tempdb..#f') IS NOT NULL DROP TABLE #f;",
        ";WITH j AS (SELECT id, id_externo, numero_comprobante, estado, fecha_in,",
        "  CAST(DECOMPRESS(SUBSTRING(CAST('' AS XML).value('xs:base64Binary(sql:column(\"trama\"))','varbinary(max)'),5,2147483647))"
        " AS varchar(max)) js",
        "  FROM %s WITH (NOLOCK) WHERE fecha_in >= @desde)" % tabla,
        "SELECT id, id_externo, numero_comprobante, estado, fecha_in,",
        "  COALESCE(CASE WHEN ISJSON(js) = 1 THEN ISNULL(JSON_VALUE(js,'$.DocumentInfo.HotelCode'),'') + '|'",
        "    + JSON_VALUE(js,'$.FolioInfo.FolioHeaderInfo.FolioNo') + '|' + ISNULL(JSON_VALUE(js,'$.DocumentInfo.FolioType'),'') END,",
        "    id_externo) folio",
        "INTO #f FROM j;",
        "-- 1) Mismo numero en folios distintos",
        "SELECT numero_comprobante, COUNT(DISTINCT folio) folios FROM #f",
        "WHERE ISNULL(numero_comprobante,'') <> ''",
        "GROUP BY numero_comprobante HAVING COUNT(DISTINCT folio) > 1;",
        "-- 2) Folio con mas de un numero (revisar el estado de cada uno: solo cuenta si quedaron bien los dos)",
        "SELECT folio, COUNT(DISTINCT numero_comprobante) numeros, MIN(numero_comprobante) primero, MAX(numero_comprobante) ultimo",
        "FROM #f WHERE ISNULL(numero_comprobante,'') <> ''",
        "GROUP BY folio HAVING COUNT(DISTINCT numero_comprobante) > 1;",
        "-- 3) Ultimo intento de cada folio en error (candidatos a reproceso)",
        ";WITH u AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY folio ORDER BY fecha_in DESC) r FROM #f)",
        "SELECT folio, id_externo, numero_comprobante, estado, fecha_in FROM u WHERE r = 1",
        "  AND (estado IN ('2','3') OR estado LIKE '%ERR%' OR estado LIKE '%RECHAZ%' OR estado LIKE '%FALL%') ORDER BY fecha_in;",
        "-- 4) Siguiente de cada consecutivo (comparar con el maximo numero de su serie)",
        "SELECT * FROM sat_catalogo.dbo.sc_emision_documento WITH (NOLOCK);",
    ])


def sql_rechazos(cols, dias=7, tabla="sat_comprobante.dbo.co_comprobante_rechazado"):
    sel = ", ".join("%s AS %s" % (_ident(cols[r]), r) for r in ("fecha", "codigo", "mensaje", "emisor", "numero") if cols.get(r))
    if not sel:
        return sql_columnas()
    donde = _desde(_ident(cols["fecha"]), dias) if cols.get("fecha") else ""
    grupo = [r for r in ("emisor", "codigo") if cols.get(r)] or [r for r in ("mensaje",) if cols.get(r)]
    g = ", ".join(_ident(cols[r]) for r in grupo)
    return "\n".join([
        "-- Rechazos agrupados (solo lectura)",
        "SELECT %s, COUNT(*) cantidad%s" % (g, (", MAX(%s) ultimo" % _ident(cols["fecha"])) if cols.get("fecha") else ""),
        "FROM %s WITH (NOLOCK) %s" % (tabla, donde),
        "GROUP BY %s ORDER BY cantidad DESC;" % g,
        "-- Detalle de los ultimos 30",
        "SELECT TOP (30) %s FROM %s WITH (NOLOCK) %s%s;" % (sel, tabla, donde,
                                                           (" ORDER BY %s DESC" % _ident(cols["fecha"])) if cols.get("fecha") else ""),
    ])


def captura_conciliacion(res):
    filas = [(x["nivel"], x["tipo"], x["serie"] + " " + x["numero"], (x.get("folio") or x["id_externo"])[:20], x["detalle"][:50])
             for x in res["hallazgos"] if x["tipo"] != "HUECO"][:20]
    filas += ["HUECO %s %s" % (x["serie"], x["numero"][:70]) for x in res["hallazgos"] if x["tipo"] == "HUECO"][:4]
    filas.append("%d folio(s): %s" % (res["folios"], ", ".join("%s %d" % kv for kv in res["resumen"].items()) or "sin novedades"))
    try:
        import satcom_sesion
        return satcom_sesion.para_captura("Conciliador de consecutivos", filas)
    except ImportError:
        return "\n".join(" ".join(f) if isinstance(f, tuple) else f for f in filas)


# --------------------------------------------------------------------------
# BD (usa las funciones del Reprocesador de tramas)
# --------------------------------------------------------------------------
def _rp():
    import reprocesador_tramas as RP
    return RP


def conexion_desde_perfil():
    """dict de conexión (con clave solo en memoria) desde el mySatcom.config del perfil de sesión, o None."""
    try:
        import satcom_sesion
        cfg = satcom_sesion.perfil().get("config", "")
    except ImportError:
        cfg = ""
    if not cfg or not os.path.isfile(cfg):
        return None, ""
    c = _rp().leer_mysatcom_config(cfg)
    return (c["conn"] if c.get("conn") and not c.get("encriptado") else None), cfg


def _desde(col, dias):                                   # nuevo: dias 0 = sin filtro de fecha (Todo)
    return "WHERE %s >= DATEADD(day, -%d, GETDATE())" % (col, int(dias)) if dias and int(dias) > 0 else ""


def fuera_del_rango(c, dias, tabla="dbo.log_tramas_flip", base="sat_logging"):   # nuevo
    """(cuantas filas hay MAS VIEJAS que el rango, fecha de la mas reciente de esas). (0, None) si dias = 0."""
    if not dias or int(dias) <= 0:
        return 0, None
    RP = _rp()
    _, r = RP.consultar(c, base, "SELECT COUNT(*), MAX(fecha_in) FROM %s WITH (NOLOCK) WHERE fecha_in < DATEADD(day, -%d, GETDATE())"
                        % (RP._qtabla(tabla), int(dias)))
    return (r[0][0] or 0), r[0][1]


def aviso_fuera(c, dias):                                # nuevo: texto corto para avisar que hay datos viejos
    try:
        n, ult = fuera_del_rango(c, dias)
    except Exception:
        return ""
    if not n:
        return ""
    return "Hay %d fila(s) más vieja(s) que %d días (la más reciente del %s): usa Días = Todo para verlas." % (
        n, int(dias), str(ult)[:10])


def leer_flip(c, dias=7, top=20000, tabla="dbo.log_tramas_flip", base="sat_logging", col_idreq="id_comprobante"):
    RP = _rp()
    cols = RP.listar_columnas(c, base, tabla)
    low = {x.lower(): x for x in cols}
    quiero = [x for x in ("id", "id_externo", "numero_comprobante", "fecha_in", "estado", "detalle_proceso", "trama")
              if x in low]                                   # cambio: + detalle_proceso (motivo del error)
    if col_idreq and col_idreq.lower() in low and col_idreq.lower() not in quiero:
        quiero.append(col_idreq.lower())
    if "fecha_in" not in low or "id_externo" not in low:
        raise ValueError("La tabla %s no tiene fecha_in / id_externo (columnas: %s)" % (tabla, ", ".join(cols)))
    sql = "SELECT TOP (%d) %s FROM %s WITH (NOLOCK) %s ORDER BY %s DESC" % (        # cambio: dias 0 = Todo
        int(top), ", ".join(RP._q(low[x]) for x in quiero), RP._qtabla(tabla), _desde(RP._q(low["fecha_in"]), dias),
        RP._q(low["fecha_in"]))
    nombres, rows = RP.consultar(c, base, sql)
    out = []
    for r in rows:
        d = dict(zip([n.lower() for n in nombres], r))
        d["id_req"] = d.get(col_idreq.lower(), "") if col_idreq else ""
        out.append(d)
    for d in out:
        cab = cabecera_trama(d.get("trama"))             # nuevo v1.1: tipo de documento para separar las series
        d["tipo"] = d.get("tipo") or cab.get("tipo", "")
        d["pais"] = cab.get("pais", "")
        d["folio"] = cab.get("folio", "")                # nuevo v1.3: FolioNo, la llave del folio
        d["hotel"] = cab.get("hotel", "")
    # bill solo de los que pueden ir al lote (el último intento en error): evita decodificar miles de tramas
    ultimo = {}
    for d in sorted(out, key=lambda x: str(x.get("fecha_in"))):
        ultimo[llave_folio(d) or str(d.get("id") or "")] = d     # cambio v1.3: ultimo intento por FolioNo
    for d in ultimo.values():
        if clase_estado(d.get("estado")) == "error":
            d["bill"] = bill_de_trama(d.get("trama"))
    for d in out:
        d.pop("trama", None)
    return out


def leer_tramas(c, dias=7, top=500, tabla="dbo.log_tramas_flip", base="sat_logging"):   # nuevo
    """Las ultimas 'top' tramas (texto Base64) de log_tramas_flip, para el mapa de buckets desde la BD."""
    RP = _rp()
    low = {x.lower(): x for x in RP.listar_columnas(c, base, tabla)}
    if "trama" not in low or "fecha_in" not in low:
        raise ValueError("%s no tiene las columnas trama / fecha_in" % tabla)
    _, rows = RP.consultar(c, base, "SELECT TOP (%d) %s FROM %s WITH (NOLOCK) %s ORDER BY %s DESC" % (   # cambio: Todo
        int(top), RP._q(low["trama"]), RP._qtabla(tabla), _desde(RP._q(low["fecha_in"]), dias), RP._q(low["fecha_in"])))
    return [r[0] for r in rows]


def leer_secuenciales(c, base="sat_catalogo", tabla=""):
    RP = _rp()
    tabla = tabla or next(iter(RP.listar_tablas_secuenciales(c, base)), "")
    if not tabla:
        return [], ""
    info = RP.info_tabla_sec(c, base, tabla)
    filas = RP.leer_tabla_secuenciales(c, base, tabla, info)
    try:                                                 # nuevo v1.1: codigos de establecimiento y punto (EC, CR)
        filas = RP.describir_secuenciales(c, base, info, filas)
    except Exception:
        pass
    return filas, tabla


def columnas_rechazos(c, base="sat_comprobante", tabla="dbo.co_comprobante_rechazado"):
    return _rp().listar_columnas(c, base, tabla)


def leer_rechazos(c, cols, dias=7, top=5000, base="sat_comprobante", tabla="dbo.co_comprobante_rechazado"):
    RP = _rp()
    roles = [r for r in ("fecha", "codigo", "mensaje", "emisor", "numero") if cols.get(r)]
    if not roles:
        raise ValueError("Elige al menos la columna del mensaje o del código.")
    sel = ", ".join("CAST(%s AS nvarchar(4000))" % RP._q(cols[r]) for r in roles)
    donde = _desde(RP._q(cols["fecha"]), dias) if cols.get("fecha") else ""        # cambio: dias 0 = Todo
    orden = "ORDER BY %s DESC" % RP._q(cols["fecha"]) if cols.get("fecha") else ""
    _, rows = RP.consultar(c, base, "SELECT TOP (%d) %s FROM %s WITH (NOLOCK) %s %s" % (int(top), sel, RP._qtabla(tabla), donde, orden))
    return [dict(zip(roles, r)) for r in rows]


# --------------------------------------------------------------------------
# Interfaz
# --------------------------------------------------------------------------
try:
    import satcom_theme as ST
except ImportError:
    ST = None
try:
    import satcom_sesion as SS
except ImportError:
    SS = None

QSS = """
#tarjeta { background: @surface; border: 1px solid @line; border-radius: 16px; }
QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; font-family: @f_mono;
                 font-size: 12px; color: @ink; }
QComboBox, QSpinBox { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
QTabWidget::pane { border: none; top: -1px; }
"""


def gui(ejecutar=True):
    import threading
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
                                   QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPlainTextEdit,
                                   QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                                   QWidget)
    T = ST.TEMA if ST else {"ok": "#B8E600", "warn": "#F5B53D", "bad": "#F2555A", "muted": "#9BA8BE"}
    TONO = {"ERROR": "bad", "AVISO": "warn", "INFO": "muted", "OK": "ok"}

    class Puente(QObject):
        listo = Signal(object)

        def __init__(self):
            super().__init__()
            self.listo.connect(lambda f: f())
    puente = Puente()

    def en_hilo(trabajo, fin):
        def w():
            try:
                res, err = trabajo(), None
            except Exception as ex:
                res, err = None, ex
            puente.listo.emit(lambda: fin(res, err))
        threading.Thread(target=w, daemon=True).start()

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

    def tabla(titulos, anchos=()):
        t = QTableWidget(0, len(titulos))
        t.setHorizontalHeaderLabels(list(titulos))
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate(anchos):
            t.setColumnWidth(i, w)
        return t

    def ver_texto(padre, titulo, texto, ayuda=""):
        QApplication.clipboard().setText(texto)
        d = QDialog(padre)
        d.setWindowTitle(titulo)
        d.resize(920, 480)
        v = QVBoxLayout(d)
        if ayuda:
            l = QLabel(ayuda, objectName="suave")
            l.setWordWrap(True)
            v.addWidget(l)
        e = QPlainTextEdit(texto)
        e.setReadOnly(True)
        v.addWidget(e, 1)
        v.addWidget(boton("Cerrar", "primario", d.accept), 0, Qt.AlignmentFlag.AlignRight)
        d.exec()

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Conciliador de consecutivos  v%s" % VERSION)
            self.setMinimumSize(860, 600)
            self.res = None
            self.grupos = []
            self.cols_rech = []
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 10)
            col.setSpacing(10)
            col.addWidget(QLabel("Conciliador de consecutivos", objectName="titulo"))
            c0, l0 = tarjeta("Conexión a SQL Server (solo lectura; la clave queda en memoria)")
            g = QGridLayout()
            self.e_srv = QLineEdit()
            self.e_srv.setPlaceholderText("SERVIDOR\\INSTANCIA")
            self.chk_win = QCheckBox("Autenticación de Windows")
            self.e_usr = QLineEdit()
            self.e_usr.setPlaceholderText("usuario SQL")
            self.e_clv = QLineEdit()
            self.e_clv.setEchoMode(QLineEdit.EchoMode.Password)
            self.e_clv.setPlaceholderText("clave")
            self.n_dias = QSpinBox()
            self.n_dias.setRange(1, 120)
            self.n_dias.setValue(7)
            self.n_dias.setSuffix(" días")
            for i, (lab, w) in enumerate((("Servidor", self.e_srv), ("Usuario", self.e_usr), ("Clave", self.e_clv),
                                          ("Periodo", self.n_dias))):
                g.addWidget(QLabel(lab, objectName="suave"), 0, i * 2)
                g.addWidget(w, 0, i * 2 + 1)
            g.addWidget(self.chk_win, 1, 1)
            g.addWidget(boton("Usar el mySatcom.config del perfil", "plano", self.desde_perfil), 1, 3, 1, 3)
            l0.addLayout(g)
            col.addWidget(c0)
            self.tabs = QTabWidget()
            self.tabs.addTab(self._tab_consec(), "1 · Consecutivos")
            self.tabs.addTab(self._tab_rech(), "2 · Rechazos BD")
            col.addWidget(self.tabs, 1)
            pie = QHBoxLayout()
            self.l_estado = QLabel("", objectName="suave")
            pie.addWidget(self.l_estado, 1)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma"))
            col.addLayout(pie)
            self.desde_perfil(silencioso=True)

        def estado(self, t):
            self.l_estado.setText(t)

        def conn(self):
            if not self.e_srv.text().strip():
                raise ValueError("Escribe el servidor (o usa el mySatcom.config del perfil).")
            return dict(servidor=self.e_srv.text().strip(), usuario=self.e_usr.text().strip(), clave=self.e_clv.text(),
                        win_auth=self.chk_win.isChecked())

        def desde_perfil(self, silencioso=False):
            try:
                c, cfg = conexion_desde_perfil()
            except Exception as ex:
                if not silencioso:
                    self.estado("No se pudo leer el config: %s" % ex)
                return
            if not c:
                if not silencioso:
                    self.estado("El perfil no tiene un mySatcom.config con la cadena sin encriptar.")
                return
            self.e_srv.setText(c.get("servidor", ""))
            self.e_usr.setText(c.get("usuario", ""))
            self.e_clv.setText(c.get("clave", ""))
            self.chk_win.setChecked(bool(c.get("win_auth")))
            self.estado("Conexión tomada de %s" % cfg)

        # ---- 1 · Consecutivos
        def _tab_consec(self):
            w = QWidget()
            v = QVBoxLayout(w)
            c1, l1 = tarjeta("Folios de OPERA (opcional)")
            self.e_bills = QPlainTextEdit()
            self.e_bills.setPlaceholderText("Pega los bills / folios de OPERA (uno por línea o separados por coma) para "
                                            "saber cuáles no llegaron a FLIP")
            self.e_bills.setFixedHeight(70)
            l1.addWidget(self.e_bills)
            fila = QHBoxLayout()
            self.e_idreq = QLineEdit("id_comprobante")
            self.e_idreq.setToolTip("Columna de log_tramas_flip que trae el IdRequerimiento (si existe)")
            self.n_horas = QSpinBox()
            self.n_horas.setRange(1, 72)
            self.n_horas.setValue(2)
            self.n_horas.setSuffix(" h")
            for lab, x in (("Columna IdReq", self.e_idreq), ("Pendiente después de", self.n_horas)):
                fila.addWidget(QLabel(lab, objectName="suave"))
                fila.addWidget(x)
            fila.addWidget(boton("Conciliar", "primario", self.conciliar))
            for txt, fn in (("Guardar lista para el lote", self.guardar_plan), ("Copiar para captura", self.copiar_c),
                            ("CSV...", self.csv_c), ("T-SQL (sin .exe)", lambda: ver_texto(
                                self, "Conciliador en T-SQL", sql_consecutivos(self.n_dias.value()),
                                "Copiado. Solo lectura, para SSMS en el servidor.")),
                            ("Agregar al incidente", self.incidente_c)):
                fila.addWidget(boton(txt, "secundario" if txt != "Agregar al incidente" else "plano", fn))
            fila.addStretch(1)
            l1.addLayout(fila)
            self.l_c = QLabel("", objectName="conteo")
            l1.addWidget(self.l_c)
            v.addWidget(c1)
            self.t_c = tabla(("Nivel", "Tipo", "Serie", "Número(s)", "Folio (FolioNo)", "id_externo", "Detalle"),   # cambio v1.3
                             (70, 150, 120, 220, 110, 150))
            v.addWidget(self.t_c, 1)
            return w

        def conciliar(self):
            try:
                c = self.conn()
            except ValueError as ex:
                self.estado(str(ex))
                return
            dias, horas, col_idreq = self.n_dias.value(), self.n_horas.value(), self.e_idreq.text().strip()
            bills = leer_bills(self.e_bills.toPlainText())
            self.estado("Leyendo log_tramas_flip y secuenciales...")

            def trabajo():
                filas = leer_flip(c, dias, col_idreq=col_idreq)
                try:
                    sec, tabla_sec = leer_secuenciales(c)
                except Exception:
                    sec, tabla_sec = [], ""
                return conciliar(filas, sec, bills, horas), len(filas), tabla_sec

            def fin(r, err):
                if err:
                    self.estado("Error: %s" % err)
                    return
                self.res, n, tabla_sec = r
                H = self.res["hallazgos"]
                self.t_c.setRowCount(len(H))
                for i, x in enumerate(H):
                    for j, val in enumerate((x["nivel"], x["tipo"], x["serie"], x["numero"], x.get("folio", ""), x["id_externo"],
                                              x["detalle"])):                      # cambio v1.3: + FolioNo
                        it = QTableWidgetItem(str(val))
                        it.setToolTip(str(val))
                        if j == 0:
                            it.setForeground(QColor(T.get(TONO.get(x["nivel"]), T["muted"])))
                        self.t_c.setItem(i, j, it)
                self.l_c.setText("%d fila(s) · %d folio(s) · %s · %d para el lote" % (
                    n, self.res["folios"], ", ".join("%s %d" % kv for kv in self.res["resumen"].items()) or "sin novedades",
                    len(self.res["plan"])))
                self.estado("Secuenciales: %s" % (tabla_sec or "no se encontró la tabla (no se revisó el siguiente)"))
            en_hilo(trabajo, fin)

        def guardar_plan(self):
            if not self.res or not self.res["plan"]:
                self.estado("No hay folios para el lote.")
                return
            defecto = SS.ruta("lista_lote_%s.txt" % datetime.now().strftime("%Y%m%d_%H%M")) if SS else "lista_lote.txt"
            r, _ = QFileDialog.getSaveFileName(self, "Lista para 'Reproceso en lote'", defecto, "Texto (*.txt)")
            if r:
                with open(r, "w", encoding="utf-8") as f:
                    f.write(texto_plan(self.res["plan"]))
                sin_id = sum(1 for p in self.res["plan"] if not p[2])
                self.estado("Guardada %s · %d folio(s)%s. Cárgala en el Extractor RX > Reproceso en lote." % (
                    r, len(self.res["plan"]), " · %d sin IdRequerimiento (complétalos)" % sin_id if sin_id else ""))

        def copiar_c(self):
            if self.res:
                QApplication.clipboard().setText(captura_conciliacion(self.res))
                self.estado("Resumen copiado.")

        def csv_c(self):
            if not self.res:
                return
            r, _ = QFileDialog.getSaveFileName(self, "Guardar CSV", "conciliacion.csv", "CSV (*.csv)")
            if r:
                with open(r, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.DictWriter(f, ("nivel", "tipo", "serie", "numero", "folio", "id_externo", "detalle"), delimiter=";",
                                       extrasaction="ignore")                          # cambio v1.3: + folio
                    w.writeheader()
                    w.writerows(self.res["hallazgos"])
                self.estado("Guardado %s" % r)

        def incidente_c(self):
            if not self.res:
                return
            if not SS or not SS.incidente_actual():
                self.estado("No hay un incidente abierto en el Centro de herramientas.")
                return
            r = self.res["resumen"]
            frase = "Se concilió la numeración de %d folio(s) de FLIP contra la tabla de consecutivos" % self.res["folios"]
            frase += (" y se identificaron: %s" % "; ".join("%d %s" % (v, k.lower()) for k, v in r.items())) if r else \
                ", sin diferencias"
            SS.anotar_evidencia("Conciliador", "Conciliación de consecutivos", frase, captura_conciliacion(self.res))
            self.estado("Agregado al incidente.")

        # ---- 2 · Rechazos BD
        def _tab_rech(self):
            w = QWidget()
            v = QVBoxLayout(w)
            c1, l1 = tarjeta("Columnas de co_comprobante_rechazado (se descubren en la BD)")
            fila = QHBoxLayout()
            fila.addWidget(boton("Leer columnas", "secundario", self.leer_cols))
            self.cb = {}
            for rol in PISTAS_COL:
                cb = QComboBox()
                cb.setMinimumWidth(130)
                self.cb[rol] = cb
                fila.addWidget(QLabel(rol.capitalize(), objectName="suave"))
                fila.addWidget(cb)
            fila.addStretch(1)
            l1.addLayout(fila)
            fila2 = QHBoxLayout()
            fila2.addWidget(boton("Agrupar rechazos", "primario", self.rechazos))
            for txt, fn in (("T-SQL (sin .exe)", lambda: ver_texto(
                    self, "Rechazos en T-SQL", sql_rechazos(self._cols(), self.n_dias.value()) if self._cols().get("mensaje") or
                    self._cols().get("codigo") else sql_columnas(),
                    "Copiado. Si todavía no sabes las columnas, el script es el paso 1 (las lista).")),
                            ("Copiar para captura", self.copiar_r), ("Agregar al incidente", self.incidente_r)):
                fila2.addWidget(boton(txt, "secundario" if txt != "Agregar al incidente" else "plano", fn))
            fila2.addStretch(1)
            l1.addLayout(fila2)
            self.l_r = QLabel("", objectName="conteo")
            l1.addWidget(self.l_r)
            v.addWidget(c1)
            self.t_r = tabla(("Emisor", "Código", "Cantidad", "Último", "Mensaje", "Causa conocida", "Qué hacer"),
                             (110, 110, 70, 140, 300, 220))
            v.addWidget(self.t_r, 1)
            return w

        def _cols(self):
            return {rol: cb.currentText() for rol, cb in self.cb.items() if cb.currentText() and cb.currentText() != "—"}

        def leer_cols(self):
            try:
                c = self.conn()
            except ValueError as ex:
                self.estado(str(ex))
                return

            def fin(cols, err):
                if err:
                    self.estado("Error: %s" % err)
                    return
                self.cols_rech = cols
                adiv = adivinar_columnas(cols)
                for rol, cb in self.cb.items():
                    cb.clear()
                    cb.addItems(["—"] + cols)
                    if adiv.get(rol):
                        cb.setCurrentText(adiv[rol])
                self.estado("%d columnas: %s" % (len(cols), ", ".join(cols)))
            en_hilo(lambda: columnas_rechazos(c), fin)

        def rechazos(self):
            try:
                c = self.conn()
            except ValueError as ex:
                self.estado(str(ex))
                return
            cols, dias = self._cols(), self.n_dias.value()

            def fin(g, err):
                if err:
                    self.estado("Error: %s" % err)
                    return
                self.grupos = g
                self.t_r.setRowCount(len(g))
                for i, x in enumerate(g):
                    for j, val in enumerate((x["emisor"], x["codigo"], x["cantidad"], x["ultimo"], x["ejemplo"],
                                             x["causa"], x["accion"])):
                        it = QTableWidgetItem(str(val))
                        it.setToolTip(str(val))
                        self.t_r.setItem(i, j, it)
                total = sum(x["cantidad"] for x in g)
                self.l_r.setText("%d rechazo(s) en %d grupo(s) · %d días" % (total, len(g), dias))
                if SS:
                    radar_bd(g, SS.ruta("radar_bd.json"))
                    self.estado("Quedó en radar_bd.json para el Centro de control.")
            en_hilo(lambda: agrupar_rechazos(leer_rechazos(c, cols, dias)), fin)

        def copiar_r(self):
            if not self.grupos:
                return
            filas = [(str(x["cantidad"]), x["emisor"][:14], x["codigo"][:14], x["ejemplo"][:60]) for x in self.grupos[:24]]
            QApplication.clipboard().setText(SS.para_captura("Rechazos BD", filas) if SS else
                                             "\n".join(" ".join(f) for f in filas))
            self.estado("Resumen copiado.")

        def incidente_r(self):
            if not self.grupos or not SS or not SS.incidente_actual():
                self.estado("Necesitas rechazos agrupados y un incidente abierto en el Centro.")
                return
            top = "; ".join("%s (%d)" % (x["codigo"], x["cantidad"]) for x in self.grupos[:5])
            SS.anotar_evidencia("Conciliador", "Rechazos BD",
                                "Se consultaron los rechazos registrados en la base de datos y los más frecuentes fueron: %s" % top)
            self.estado("Agregado al incidente.")

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    if ST:
        ST.preparar(app)
        app.setStyleSheet(ST.hoja(QSS, ST.TEMA))
    v = Ventana()
    if ST:
        ST.pulir(v, tema=T)
    v.showMaximized()
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Conciliador de consecutivos y rechazos desde la BD (solo lectura).")
    ap.add_argument("--sql", choices=("columnas", "consecutivos"), help="imprime el T-SQL y sale")
    ap.add_argument("--dias", type=int, default=7)
    ap.add_argument("--sin-animacion", action="store_true")
    a = ap.parse_args(argv)
    if a.sql:
        print(sql_columnas() if a.sql == "columnas" else sql_consecutivos(a.dias))
        return 0
    if a.sin_animacion and ST and hasattr(ST, "sin_animacion"):
        ST.sin_animacion()
    try:
        gui()
    except ImportError:
        print("Falta la libreria de la interfaz:  pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # cambio: aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Conciliador de consecutivos")
    sys.exit(main())
