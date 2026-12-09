#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
revisor_simphony.py - Revisor de Simphony (Centro de herramientas SatcomLa).  nuevo v3.3

Problema: "el cheque no facturó" en un cliente con Simphony + Harmony + Satcom.POS.API. Hoy se revisa a mano
carpeta por carpeta (Requests, Responses), luego los mapeos de Resources y luego fiscalDB.

Qué hace (solo lectura, no toca nada):
    1. Lee C:\\Micros\\Harmonized\\Documents (o la carpeta que le des): payloads de Requests\\CREATED, APPROVED y
       REJECTED y las respuestas de Responses\\APPROVED y REJECTED. Une cada payload con su respuesta por el nombre
       del archivo o el GUID.
    2. Por cada cheque dice en qué quedó:
         APROBADO       hay respuesta aprobada
         RECHAZADO      el motivo (OraPayloadResponseRejectReason) y, si el Doctor lo conoce, la causa y qué hacer
         SIN RESPUESTA  el payload se creó pero no hay respuesta (Satcom.POS.API caído, timeout de Harmony...)
    3. Con la carpeta Resources de Satcom.POS.API revisa los mapeos: formas de pago (ObjectNumber) que no están en
       TenderMediaMapping.xml, impuestos (Index / TaxId) que no están en TaxMappingV2.xml y cargos de servicio que
       no están en ServiceChargeMapping.xml. Es la causa típica de "no factura" al estrenar una forma de pago.
    4. Arma el T-SQL de solo lectura para fiscalDB (TRANSACCION_FE) de esos cheques y de los pendientes.

Los formatos salen del manual (SARA, docs_satcom/simphony.md sección 12). Los nombres de los nodos se buscan sin
importar mayúsculas ni el nivel, porque el nombre de los archivos y algunos nodos no están documentados: si en un
servidor real cambian, se ajusta aquí.

Uso:
    python revisor_simphony.py                                   ventana
    python revisor_simphony.py DOCUMENTS [--resources RUTA] [--cheque 124] [--csv salida.csv]
    python revisor_simphony.py --sql 124 125                     imprime el T-SQL de fiscalDB
"""
import csv
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import OrderedDict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

VERSION = "1.3"  # cambio 1.3 (09/12/2026): detecta el mismo numero de cheque con distinto GUID (secuencial cruzado entre estaciones, ticket 41439). cambio 1.2 previo; cambio 1.1 (03/12/2026): ve rechazos con TF_ESTADO 0 por TF_ESTADO_COMPROBANTE. Antes: cambio: CSV en carpeta nueva; abre aunque lo lancen desde otra carpeta

DOCUMENTS = r"C:\Micros\Harmonized\Documents"
RESOURCES = (r"C:\mySatcom\Satcom.POS.API\Resources", r"C:\SATCOM\Satcom.POS.API\Resources")
CARPETAS = (("Requests", "CREATED"), ("Requests", "APPROVED"), ("Requests", "REJECTED"),
            ("Responses", "APPROVED"), ("Responses", "REJECTED"))
RE_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
MINUTOS_SIN_RESPUESTA = 10          # un payload sin respuesta más viejo que esto ya no es "en curso"


# --------------------------------------------------------------------------
# Lectura
# --------------------------------------------------------------------------
def leer_xml(ruta):
    """Raíz ElementTree de un XML en UTF-8 o UTF-16 (con o sin BOM). None si no es XML."""
    datos = open(ruta, "rb").read()
    for cod in (("utf-16",) if datos[:2] in (b"\xff\xfe", b"\xfe\xff") else ()) + ("utf-8-sig", "latin-1"):
        try:
            texto = datos.decode(cod)
            texto = re.sub(r"^\s*<\?xml[^>]*\?>", "", texto)
            return ET.fromstring(texto.strip())
        except (UnicodeDecodeError, ET.ParseError):
            continue
    return None


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _hijos(elem, nombre):
    """Todos los descendientes con ese nombre de nodo (sin namespace ni mayúsculas)."""
    n = nombre.lower()
    return [e for e in elem.iter() if _local(e.tag) == n]


def campos(elem):
    """{nombre: valor} de un bloque: OraPayloadField name=/value= (y su alias), atributos y nodos hoja."""
    out = {}
    for k, v in elem.attrib.items():
        out[k.lower()] = v
    for e in elem:
        t = _local(e.tag)
        if t.startswith("orapayload") and "name" in {k.lower() for k in e.attrib}:
            a = {k.lower(): v for k, v in e.attrib.items()}
            out[a["name"].lower()] = a.get("value", (e.text or "").strip())
            if a.get("alias"):
                out[a["alias"].lower()] = out[a["name"].lower()]
        elif len(e) == 0 and (e.text or "").strip():
            out[t] = e.text.strip()
    return out


def _uno(d, *nombres):
    for n in nombres:
        if d.get(n.lower()) not in (None, ""):
            return d[n.lower()]
    return ""


def leer_payload(ruta):
    """dict del payload de Harmony: cheque, rvc, total, fecha, tipo, guid, pagos, impuestos, cargos, descuentos."""
    raiz = leer_xml(ruta)
    if raiz is None:
        return None
    cab = {}
    for h in _hijos(raiz, "Header") or [raiz]:
        cab.update(campos(h))
    p = dict(cheque=_uno(cab, "CheckNumber", "CheckNum", "CHECKNUMBER"), rvc=_uno(cab, "RVC", "RevenueCenter", "RvcObjNum"),
             total=_uno(cab, "Total", "CheckTotal"), fecha=_uno(cab, "BusinessDate", "CurrentDateTime", "Timestamp"),
             tipo=_uno(cab, "DocumentType"), cliente=_uno(cab, "CustomerDocNumber", "CustomerName"),
             guid=_uno(cab, "Guid", "CheckGuid", "TransactionGuid"), pagos=[], impuestos=set(), cargos=[], descuentos=[])
    for t in _hijos(raiz, "TenderMedia"):
        c = campos(t)
        p["pagos"].append((_uno(c, "ObjectNumber", "ObjNum"), _uno(c, "Name"), _uno(c, "Total", "Amount")))
    for t in _hijos(raiz, "Tax"):
        c = {k.lower(): v for k, v in t.attrib.items()}
        p["impuestos"].add((c.get("index", ""), c.get("taxid", "")))
    for t in _hijos(raiz, "ServiceCharge"):
        c = campos(t)
        p["cargos"].append((_uno(c, "ObjectNumber", "CodigoPropina"), _uno(c, "Name"), _uno(c, "Total", "MontoPropina")))
    for t in _hijos(raiz, "Discount"):
        c = campos(t)
        p["descuentos"].append((_uno(c, "ObjectNumber"), _uno(c, "Name"), _uno(c, "Amount", "Total")))
    p["es_payload"] = bool(p["cheque"] or p["pagos"] or _hijos(raiz, "MenuItem"))
    return p


def leer_respuesta(ruta):
    """dict(codigo, motivo, descripcion) de una respuesta (Responses) o None."""
    raiz = leer_xml(ruta)
    if raiz is None:
        return None
    d = {}
    for e in raiz.iter():
        t = _local(e.tag)
        if t in ("orapayloadresponsecode", "orapayloadresponserejectreason", "orapayloadresponsedescription"):
            d[t] = (e.text or "").strip()
    if not d:
        return None
    return dict(codigo=d.get("orapayloadresponsecode", ""), motivo=d.get("orapayloadresponserejectreason", ""),
                descripcion=d.get("orapayloadresponsedescription", ""))


def leer_mapeos(carpeta):
    """{'pagos': {objectNumber: (field, codigo)}, 'impuestos': {('index'|'taxid', n): (field, codigo)},
    'cargos': {codigo: field}, 'archivos': [...]} de la carpeta Resources. Vacío si no existe."""
    m = dict(pagos={}, impuestos={}, cargos={}, archivos=[])
    if not carpeta or not os.path.isdir(carpeta):
        return m
    for n in sorted(os.listdir(carpeta)):
        r = os.path.join(carpeta, n)
        if not n.lower().endswith(".xml") or not os.path.isfile(r):
            continue
        raiz = leer_xml(r)
        if raiz is None:
            continue
        usado = False
        for e in _hijos(raiz, "OraConfigTenderMedia"):
            a = {k.lower(): v for k, v in e.attrib.items()}
            m["pagos"][a.get("objectnumber", "")] = (a.get("field", ""), a.get("value", ""))
            usado = True
        for e in _hijos(raiz, "OraConfigTax"):
            a = {k.lower(): v for k, v in e.attrib.items()}
            for clave in ("index", "taxid"):
                if a.get(clave):
                    m["impuestos"][(clave, a[clave])] = (a.get("field", ""), a.get("fiscalcode", ""))
            usado = True
        for e in _hijos(raiz, "OraConfigServiceCharge"):
            a = {k.lower(): v for k, v in e.attrib.items()}
            m["cargos"][a.get("codigopropina", "")] = a.get("field", "")
            usado = True
        if usado:
            m["archivos"].append(n)
    return m


def buscar_resources(documents=""):
    for r in RESOURCES + ((os.path.join(documents, "Resources"),) if documents else ()):
        if os.path.isdir(r):
            return r
    return ""


# --------------------------------------------------------------------------
# Revisión
# --------------------------------------------------------------------------
def _clave(ruta):
    """Lo que une payload y respuesta: el GUID del nombre o, si no hay, el nombre sin extensión."""
    n = os.path.splitext(os.path.basename(ruta))[0]
    g = RE_GUID.search(n)
    return (g.group(0) if g else n).lower()


def _archivos(documents):
    out = []
    for a, b in CARPETAS:
        d = os.path.join(documents, a, b)
        if os.path.isdir(d):
            for n in os.listdir(d):
                r = os.path.join(d, n)
                if os.path.isfile(r) and n.lower().endswith((".xml", ".txt")):
                    out.append((a, b, r))
    return out


def faltantes(p, mapeos):
    """Hallazgos de mapeo de un payload: [(que, detalle)]."""
    out = []
    if mapeos["pagos"]:
        for obj, nombre, total in p["pagos"]:
            if obj and obj not in mapeos["pagos"]:
                out.append(("FORMA DE PAGO SIN MAPEO", "ObjectNumber %s (%s, %s) no está en TenderMediaMapping.xml" % (
                    obj, nombre or "?", total or "?")))
    if mapeos["impuestos"]:
        for idx, tid in sorted(p["impuestos"]):
            if not ((idx and ("index", idx) in mapeos["impuestos"]) or (tid and ("taxid", tid) in mapeos["impuestos"])):
                out.append(("IMPUESTO SIN MAPEO", "Index %s / TaxId %s no está en TaxMappingV2.xml" % (idx or "-", tid or "-")))
    if mapeos["cargos"]:
        for obj, nombre, total in p["cargos"]:
            if obj and obj not in mapeos["cargos"]:
                out.append(("CARGO SIN MAPEO", "Service Charge %s (%s) no está en ServiceChargeMapping.xml" % (obj, nombre or "?")))
    return out


def _causa(motivo):
    """(causa, acción) del catálogo del Doctor para el motivo de rechazo, o ('', '')."""
    try:
        import doctor_tramas as DT
    except ImportError:
        return "", ""
    for patron, causa, accion, _ in DT.MENSAJES:
        if motivo and re.search(patron, motivo, re.I):
            return causa, accion
    return "", ""


def cruces(filas):
    """[(fila, texto)] para las filas cuyo número de cheque se repite con otro GUID el mismo día (secuencial cruzado
    entre estaciones/RVC de Simphony: la factura queda rechazada por secuencia o se pisa con otra). No mira los ceros."""
    grupos = {}
    for f in filas:
        n = str(f.get("cheque") or "").strip().lstrip("0")
        if not n:
            continue
        dia = str(f.get("fecha") or "")[:10]
        grupos.setdefault((n, dia), []).append(f)
    out = []
    for (n, dia), fs in grupos.items():
        if len({str(f.get("guid")) for f in fs}) > 1:
            rvcs = sorted({str(f.get("rvc") or "?") for f in fs})
            for f in fs:
                out.append((f, "Cheque %s repetido en %d documentos distintos (RVC %s)" % (n, len(fs), ", ".join(rvcs))))
    return out


def revisar(documents=DOCUMENTS, resources=None, cheque="", ahora=None):
    """dict(filas=[...], mapeos=..., carpetas=[...], documents, resources). Cada fila: archivo, carpeta, cheque, rvc,
    fecha, total, estado, motivo, causa, accion, faltan=[(que, detalle)]."""
    ahora = ahora or datetime.now()
    resources = resources if resources is not None else buscar_resources(documents)
    mapeos = leer_mapeos(resources)
    payloads, respuestas = OrderedDict(), {}
    for a, b, r in _archivos(documents):
        if a == "Responses":
            resp = leer_respuesta(r)
            if resp:
                resp["carpeta"] = b
                respuestas[_clave(r)] = resp
            continue
        p = leer_payload(r)
        if not p or not p["es_payload"]:
            continue
        p.update(archivo=r, carpeta=b, mtime=os.path.getmtime(r))
        k = p["guid"].lower() if p["guid"] else _clave(r)
        previo = payloads.get(k)
        orden = {"CREATED": 0, "REJECTED": 1, "APPROVED": 2}
        if not previo or orden[b] > orden[previo["carpeta"]]:   # el mismo cheque en CREATED y APPROVED: manda APPROVED
            payloads[k] = p
    filas = []
    for k, p in payloads.items():
        if cheque and str(p["cheque"]) != str(cheque):
            continue
        resp = respuestas.get(k) or respuestas.get(_clave(p["archivo"]))
        faltan = faltantes(p, mapeos)
        motivo = ""
        if resp and (resp["codigo"] == "1" or resp["carpeta"] == "APPROVED") and not resp["motivo"]:
            estado = "APROBADO"
        elif resp or p["carpeta"] == "REJECTED":
            estado = "RECHAZADO"
            motivo = (resp or {}).get("motivo") or (resp or {}).get("descripcion") or "sin motivo en la respuesta"
        elif p["carpeta"] == "APPROVED":
            estado = "APROBADO"
        else:
            minutos = (ahora.timestamp() - p["mtime"]) / 60
            estado = "EN CURSO" if minutos < MINUTOS_SIN_RESPUESTA else "SIN RESPUESTA"
        causa, accion = _causa(motivo)
        if estado == "SIN RESPUESTA" and not faltan:
            accion = ("Harmony creó el payload y Satcom.POS.API no contestó: revisar el sitio en IIS (8099) y su pool, "
                      "los Logs de POS.API y Seq a esa hora; luego fiscalDB (TRANSACCION_FE) por si quedó pendiente.")
        if faltan:
            accion = "Agregar el mapeo en Resources (o la Data Extension DE_SATCOM_*), reciclar el pool y reprocesar " \
                     "desde Utility Hub > FiscalProcessing o con TF_ESTADO = -1."
        filas.append(dict(archivo=p["archivo"], carpeta=p["carpeta"], cheque=p["cheque"], rvc=p["rvc"], fecha=p["fecha"],
                          total=p["total"], tipo=p["tipo"], guid=p["guid"] or k, estado=estado, motivo=motivo,
                          causa=causa, accion=accion, faltan=faltan))
    for f, c in cruces(filas):
        f["cruce"] = c
        if not f["accion"]:
            f["accion"] = ("Secuencial de cheque repetido entre estaciones: en EMC revisar que cada estación (WS) tenga su propio "
                           "rango de Check Number y reprocesar el cheque rechazado sin reutilizar el número.")
    orden = {"RECHAZADO": 0, "SIN RESPUESTA": 1, "EN CURSO": 2, "APROBADO": 3}
    filas.sort(key=lambda f: (orden.get(f["estado"], 9), -len(f["faltan"]), f["fecha"]))
    carpetas = ["%s\\%s" % (a, b) for a, b in CARPETAS if os.path.isdir(os.path.join(documents, a, b))]
    return dict(filas=filas, mapeos=mapeos, carpetas=carpetas, documents=documents, resources=resources)


def resumen(res):
    fs = res["filas"]
    cuenta = OrderedDict((e, sum(1 for f in fs if f["estado"] == e)) for e in ("RECHAZADO", "SIN RESPUESTA", "EN CURSO", "APROBADO"))
    lineas = ["%d cheque(s): %s" % (len(fs), ", ".join("%d %s" % (n, e.lower()) for e, n in cuenta.items() if n))]
    if not res["carpetas"]:
        lineas.append("No encontré Requests/Responses en %s: revisar la ruta (o Harmony no está activo)." % res["documents"])
    if res["resources"]:
        m = res["mapeos"]
        lineas.append("Mapeos de %s: %d forma(s) de pago, %d impuesto(s), %d cargo(s)%s" % (
            res["resources"], len(m["pagos"]), len(m["impuestos"]), len(m["cargos"]),
            "" if m["archivos"] else " (sin archivos de mapeo: puede que use Data Extensions)"))
    else:
        lineas.append("Sin carpeta Resources de Satcom.POS.API: no se revisaron los mapeos.")
    sin_mapeo = OrderedDict()
    for f in fs:
        for que, det in f["faltan"]:
            sin_mapeo.setdefault(det, 0)
            sin_mapeo[det] += 1
    for det, n in sin_mapeo.items():
        lineas.append("FALTA MAPEO  %s  (%d cheque(s))" % (det, n))
    for f in fs:
        if f.get("cruce"):
            lineas.append("SECUENCIAL CRUZADO  %s" % f["cruce"])
    for f in fs:
        if f["estado"] in ("RECHAZADO", "SIN RESPUESTA"):
            lineas.append("%-13s cheque %s RVC %s %s total %s  %s" % (f["estado"], f["cheque"] or "?", f["rvc"] or "?",
                                                                   f["fecha"], f["total"], (f["causa"] or f["motivo"])[:90]))
    return lineas


def captura(res):
    lineas = resumen(res)
    try:
        import satcom_sesion
        return satcom_sesion.para_captura("Revisor de Simphony", lineas)
    except ImportError:
        return "\n".join(lineas)


# nuevo 1.1 (MARINA 03/12/2026): TF_ESTADO 0 solo dice que el Api lo envio; el resultado del ente va en
# TF_ESTADO_COMPROBANTE (Rechazado, Error..., En proceso del Autorizador que no se movio en 6 h)
NO_AUTORIZADO_SQL = ("TF_ESTADO_COMPROBANTE LIKE '%rechaz%' OR TF_ESTADO_COMPROBANTE LIKE 'Error%' OR "
                     "(TF_ESTADO_COMPROBANTE LIKE 'En proceso%' AND TF_FECHA_RECEPCION < DATEADD(HOUR, -6, GETDATE()))")


def sql_fiscaldb(cheques=(), dias=2):
    """T-SQL de solo lectura sobre fiscalDB.TRANSACCION_FE: los cheques pedidos y los pendientes o con error."""
    nums = [re.sub(r"\D", "", str(c)) for c in cheques if re.sub(r"\D", "", str(c))]
    filtro = ("TF_CHECK_NUM IN (%s)" % ", ".join("'%s'" % n for n in nums)) if nums else \
        "(TF_ESTADO <> 0 OR %s) AND TF_FECHA_RECEPCION >= DATEADD(DAY, -%d, GETDATE())" % (NO_AUTORIZADO_SQL, int(dias))
    return "\n".join([
        "-- Revisor de Simphony: solo lectura. Columnas según el manual (SARA); si alguna no existe, quitarla.",
        "-- TF_ESTADO: 0 enviado OK, 1 error, -1 pendiente (el Monitor FiscalXMLSender / EnvioTramas lo reintenta)",
        "-- OJO: 0 NO es autorizado: mirar TF_ESTADO_COMPROBANTE (Rechazado/Error: el motivo esta en el portal mySatcom)",
        "USE fiscalDB;",
        "SELECT TOP 200 TF_NUM, TF_GUID, TF_CHECK_NUM, TF_TIPO_DOCUMENTO, TF_NUMERO_DOCUMENTO, TF_ESTADO,",
        "       TF_AUTORIZADO, TF_ESTADO_COMPROBANTE, TF_NUMERO_REPROCESOS, TF_FECHA_RECEPCION, TF_FECHA_ENVIO,",
        "       LEFT(CAST(TF_TRAMA_SAT_RESPONSE AS nvarchar(max)), 300) AS respuesta",
        "FROM dbo.TRANSACCION_FE",
        "WHERE %s" % filtro,
        "ORDER BY TF_NUM DESC;",
        "",
        "",                                                           # cambio 1.2 (tickets Zoho 09/12/2026)
        "-- Mismo cheque con dos documentos distintos (posible factura duplicada); solo lectura:",
        "SELECT TF_CHECK_NUM, COUNT(DISTINCT TF_NUMERO_DOCUMENTO) AS documentos, MIN(TF_NUM) AS primero, MAX(TF_NUM) AS ultimo",
        "FROM dbo.TRANSACCION_FE",
        "WHERE TF_FECHA_RECEPCION >= DATEADD(DAY, -%d, GETDATE()) AND TF_NUMERO_DOCUMENTO IS NOT NULL" % int(dias),
        "GROUP BY TF_CHECK_NUM HAVING COUNT(DISTINCT TF_NUMERO_DOCUMENTO) > 1;",
        "",
        "-- Para reenviar UNO (con copia antes, revisado y en transacción):",
        "-- BEGIN TRAN; UPDATE dbo.TRANSACCION_FE SET TF_ESTADO = -1 WHERE TF_NUM = <n> AND TF_ESTADO = 1; -- COMMIT / ROLLBACK",
    ])


CAMPOS_CSV = ("estado", "cheque", "rvc", "fecha", "total", "tipo", "carpeta", "motivo", "causa", "accion", "faltan", "guid", "archivo")


def exportar_csv(res, ruta):
    if os.path.dirname(os.path.abspath(ruta)):           # cambio: la carpeta del CSV puede no existir
        os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, CAMPOS_CSV, delimiter=";", extrasaction="ignore")
        w.writeheader()
        for fila in res["filas"]:
            w.writerow(dict(fila, faltan=" | ".join(d for _, d in fila["faltan"])))
    return ruta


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
QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
"""


def gui(documents=None, ejecutar=True):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                                   QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
                                   QVBoxLayout, QWidget)
    T = ST.TEMA if ST else {"ok": "#B8E600", "warn": "#F5B53D", "bad": "#F2555A", "muted": "#9BA8BE"}
    TONO = {"RECHAZADO": "bad", "SIN RESPUESTA": "bad", "EN CURSO": "warn", "APROBADO": "ok"}

    def boton(texto, tipo="secundario", fn=None):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        return b

    def ver_texto(padre, titulo, texto, ayuda=""):
        QApplication.clipboard().setText(texto)
        d = QDialog(padre)
        d.setWindowTitle(titulo)
        d.resize(900, 460)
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
            self.setWindowTitle("Revisor de Simphony  v%s" % VERSION)
            self.setMinimumSize(880, 580)
            self.res = None
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 10)
            col.setSpacing(10)
            col.addWidget(QLabel("Revisor de Simphony", objectName="titulo"))
            l = QLabel("Por qué un cheque no facturó: payloads de Harmony (Requests / Responses), mapeos de Satcom.POS.API "
                       "(formas de pago, impuestos, cargos) y el T-SQL de fiscalDB. Solo lectura.", objectName="suave")
            l.setWordWrap(True)
            col.addWidget(l)
            f1 = QHBoxLayout()
            self.e_doc = QLineEdit(documents or DOCUMENTS)
            self.e_res = QLineEdit(buscar_resources(documents or DOCUMENTS))
            self.e_res.setPlaceholderText(r"C:\mySatcom\Satcom.POS.API\Resources (opcional)")
            self.e_chq = QLineEdit()
            self.e_chq.setPlaceholderText("Cheque (opcional)")
            self.e_chq.setMaximumWidth(140)
            f1.addWidget(QLabel("Documents", objectName="suave"))
            f1.addWidget(self.e_doc, 2)
            f1.addWidget(boton("...", "plano", lambda: self._elegir(self.e_doc)))
            f1.addWidget(QLabel("Resources", objectName="suave"))
            f1.addWidget(self.e_res, 2)
            f1.addWidget(boton("...", "plano", lambda: self._elegir(self.e_res)))
            f1.addWidget(self.e_chq)
            col.addLayout(f1)
            f2 = QHBoxLayout()
            f2.addWidget(boton("Revisar", "primario", self.revisar))
            for txt, fn in (("T-SQL fiscalDB", self.ver_sql), ("Copiar para captura", self.copiar_captura),
                            ("CSV...", self.csv), ("Agregar al incidente", self.al_incidente)):
                f2.addWidget(boton(txt, "secundario" if txt != "Agregar al incidente" else "plano", fn))
            f2.addStretch(1)
            col.addLayout(f2)
            self.l_res = QLabel("", objectName="conteo")
            self.l_res.setWordWrap(True)
            col.addWidget(self.l_res)
            caja = QFrame(objectName="tarjeta")
            cv = QVBoxLayout(caja)
            self.t = QTableWidget(0, 8)
            self.t.setHorizontalHeaderLabels(["Estado", "Cheque", "RVC", "Fecha", "Total", "Motivo / mapeo faltante",
                                              "Qué hacer", "Archivo"])
            self.t.verticalHeader().setVisible(False)
            self.t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.t.horizontalHeader().setStretchLastSection(True)
            for i, w in enumerate((120, 80, 60, 150, 80, 320, 320)):
                self.t.setColumnWidth(i, w)
            cv.addWidget(self.t)
            col.addWidget(caja, 1)
            pie = QHBoxLayout()
            self.l_estado = QLabel("", objectName="suave")
            pie.addWidget(self.l_estado, 1)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma"))
            col.addLayout(pie)
            if documents:
                self.revisar()

        def _elegir(self, campo):
            r = QFileDialog.getExistingDirectory(self, "Carpeta", campo.text())
            if r:
                campo.setText(r)

        def revisar(self):
            doc = self.e_doc.text().strip()
            self.l_estado.setText("Leyendo %s..." % doc)
            QApplication.processEvents()
            try:
                self.res = revisar(doc, self.e_res.text().strip(), self.e_chq.text().strip())
            except Exception as ex:
                self.l_estado.setText("No se pudo leer: %s" % ex)
                return
            fs = self.res["filas"]
            self.t.setRowCount(len(fs))
            for r, f in enumerate(fs):
                motivo = "; ".join(d for _, d in f["faltan"]) or f["causa"] or f["motivo"]
                vals = (f["estado"], f["cheque"], f["rvc"], f["fecha"], f["total"], motivo, f["accion"],
                        os.path.basename(f["archivo"]))
                for c, v in enumerate(vals):
                    it = QTableWidgetItem(str(v))
                    it.setToolTip(str(v) if c != 5 else (f["motivo"] or motivo))
                    if c == 0:
                        it.setForeground(QColor(T.get("bad" if f["faltan"] else TONO.get(f["estado"], "muted"), T["muted"])))
                    self.t.setItem(r, c, it)
            self.l_res.setText("\n".join(resumen(self.res)[:4]))
            self.l_estado.setText("Carpetas leídas: %s" % (", ".join(self.res["carpetas"]) or "ninguna"))

        def ver_sql(self):
            chq = [self.e_chq.text().strip()] if self.e_chq.text().strip() else \
                [f["cheque"] for f in (self.res or {}).get("filas", []) if f["estado"] in ("RECHAZADO", "SIN RESPUESTA")]
            ver_texto(self, "fiscalDB (TRANSACCION_FE)", sql_fiscaldb(chq),
                      "Copiado. Solo lectura, para SSMS en el CAPS o servidor de la propiedad (fiscalDB es local).")

        def copiar_captura(self):
            if self.res:
                QApplication.clipboard().setText(captura(self.res))
                self.l_estado.setText("Resumen copiado.")

        def csv(self):
            if not self.res:
                return
            r, _ = QFileDialog.getSaveFileName(self, "Guardar CSV", "revisor_simphony.csv", "CSV (*.csv)")
            if r:
                exportar_csv(self.res, r)
                self.l_estado.setText("Guardado %s" % r)

        def al_incidente(self):
            if not self.res:
                return
            if not SS or not SS.incidente_actual():
                self.l_estado.setText("No hay un incidente abierto en el Centro de herramientas.")
                return
            fs = self.res["filas"]
            malos = [f for f in fs if f["estado"] in ("RECHAZADO", "SIN RESPUESTA")]
            frase = "Se revisaron %d cheque(s) de Simphony en los documentos de Harmony" % len(fs)
            frase += (" y %d no quedaron autorizados" % len(malos)) if malos else " y todos quedaron autorizados"
            SS.anotar_evidencia("Revisor de Simphony", "Revisor de Simphony", frase, captura(self.res))
            self.l_estado.setText("Agregado al incidente.")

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
    ap = argparse.ArgumentParser(description="Revisor de Simphony: por qué un cheque no facturó (Harmony + Satcom.POS.API).")
    ap.add_argument("documents", nargs="?", help=r"carpeta Documents de Harmony (sin nada abre la ventana)")
    ap.add_argument("--resources", help="carpeta Resources de Satcom.POS.API (si no, se busca en las rutas de siempre)")
    ap.add_argument("--cheque", default="", help="solo ese número de cheque")
    ap.add_argument("--csv", metavar="RUTA", help="guarda el resultado en CSV")
    ap.add_argument("--sql", nargs="*", metavar="CHEQUE", help="imprime el T-SQL de fiscalDB y sale")
    ap.add_argument("--gui", action="store_true", help="abre la ventana con la carpeta cargada")
    ap.add_argument("--sin-animacion", action="store_true", help="interfaz sin animaciones")
    a = ap.parse_args(argv)
    if a.sql is not None:
        print(sql_fiscaldb(a.sql))
        return 0
    if a.sin_animacion and ST and hasattr(ST, "sin_animacion"):
        ST.sin_animacion()
    if a.documents and not a.gui:
        res = revisar(a.documents, a.resources, a.cheque)
        print("\n".join(resumen(res)))
        if a.csv:
            print("CSV: %s" % exportar_csv(res, a.csv))
        return 1 if any(f["estado"] in ("RECHAZADO", "SIN RESPUESTA") or f["faltan"] for f in res["filas"]) else 0
    try:
        gui(a.documents)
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
    _acceso.exigir_clave_o_salir("Revisor de Simphony")
    sys.exit(main())
