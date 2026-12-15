#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
flip_rx.py - Extrae el RX (JSON) y el TX (XML) de FLIP desde los logs del
OFIS Adapter de Opera, buscando por BillNo, FolioNo o FiscalFolioId, y valida
buckets de impuestos y totales vs pagos.

    TX = bloque [OPERA Payload]    (XML que envia Opera)
    RX = bloque [Delivery Request] (JSON que sale del XSLT hacia el facturador)

Uso:
    python flip_rx.py LOG -b 86174            buscar por BillNo
    python flip_rx.py LOG -f 3820189          buscar por FolioNo
    python flip_rx.py LOG -i 2199751          buscar por FiscalFolioId
    python flip_rx.py LOG -b 86174 --tx       guarda tambien el TX (XML)
    python flip_rx.py LOG -b 86174 --todo     RX + TX + respuesta del facturador
    python flip_rx.py LOG --listar            lista todos los folios del log
    python flip_rx.py LOG --auditar           valida todos los folios del log
    python flip_rx.py RX.json --evaluar       evalua un RX suelto (o varios)
    python flip_rx.py LOG --config-trama Comprobante.xml --hotel BOGAT
                                              crea la config del hotel desde una trama autorizada
    python flip_rx.py LOG --config-trama CARPETA  valida en lote todas las tramas de la carpeta
    python flip_rx.py LOG --idexternos [ids.csv]  IdExterno de los aceptados (para bajar tramas)
    python flip_rx.py LOG -b 86261 --trama --doc 123 --tipodoc 13 --consecutivo 234100
                                              arma la trama Satcom (Requerimiento) desde el RX
    python flip_rx.py RXs/ --lote lista.txt --rx-corregido
                                              reproceso en lote: una trama por linea 'bill numero IdRequerimiento'
    python flip_rx.py                         abre la interfaz grafica
    python flip_rx.py LOG                     interfaz grafica con el log cargado
    python flip_rx.py --consola               modo interactivo por consola
    python flip_rx.py --modo tramas           ventana enfocada en tramas Satcom (la usa el dashboard)
    python flip_rx.py --modo auditoria        ventana que audita el log apenas lo carga

LOG puede ser uno o varios archivos, una carpeta o un patron (*.log.txt).
Tambien se puede pasar un RX suelto (.json, formateado o en una sola linea):
se lee como un folio mas y se le corren las mismas validaciones.

La linea de comandos solo usa la libreria estandar (Python 3.8+).
La interfaz grafica necesita, una sola vez:
    pip install PySide6-Essentials
"""
import argparse
import base64
import contextlib
import glob
import io
import json
import os
import re
import sys
import unicodedata
from collections import OrderedDict, defaultdict

VERSION = "1.27"                                         # 14/12/2026: 1.27 reproceso en lote: columnas opcionales cedula y tipo de documento, y "-" = numero lo asigna Satcom; 1.26 la busqueda por BillNo/FolioNo/FiscalFolioId es parcial (contiene, sin mayusculas ni tildes) en la tabla y en la linea de comandos (si no hay exacta); 11/12/2026: 1.25 «Crear config desde trama» separa los hoteles que comparten NIT (BHA/BIH): el hotel se pide por cada trama y se reconoce por el Punto de la trama; el folio se busca solo entre los del hotel elegido; 03/12/2026: 1.24 botón «JSON a pantalla completa» (visor_json, con búsqueda) para el RX del folio elegido; 02/12/2026: 1.23 el consecutivo de Colombia se limpia si se escribe con prefijo; 1.22 veredicto del folio al buscar en la BD; 1.21 cargar tramas ofuscadas (exporte de SSMS o trama pegada); 1.20 buscar en la BD (log_tramas_flip, solo lectura); 1.19 buscar por nombre (huésped, pagador, empresa); 1.18: un RX con estructura rara (FolioInfo lista, montos texto) ya no revienta
# cambio v1.17: modulo de trama de Ecuador (_trama_ec)

HDR = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[.,]\d+) \| (T\d+) \| (P\d+) \| (\w+)\s*\|: ?(.*)$")
# formato OFIS 22.x: "2026-08-28 12:07:32.125 - 000011 - DEBUG - mensaje"
HDR2 = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[.,]\d+) - (\d+) - (\w+)\s*- ?(.*)$")
TX2 = re.compile(r"^OperaPayload received:\s*(.*)$")
RX2 = re.compile(r"^Rq:\s*(.*)$")
RESP2 = re.compile(r"(?:(\w+)\s+)?API body response:\s*(.*?)\.?\s*$")   # cambio v1.16: con el partner (GENERIC1...)
BEGIN = re.compile(r"^\[(.+) begin\]\s*$")
ESTADO = re.compile(r"in_mesg_status = (\w+), in_mesg_text = (.*?), in_fiscal_bill_no = (.*?)(?:, in_fiscal_bill_generation_date|$)")

B_TX, B_RX, B_RESP = "OPERA Payload", "Delivery Request", "Delivery Response"


# --------------------------------------------------------------------------
# Lectura del log
# --------------------------------------------------------------------------
def leer_texto(ruta):
    data = open(ruta, "rb").read()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):          # InComprobante de Satcom viene en UTF-16
        return data.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def expandir(rutas):
    """Acepta archivos, carpetas y patrones. Devuelve archivos ordenados."""
    out = []
    for r in rutas:
        r = r.strip().strip('"')
        if os.path.isdir(r):
            hallados = [f for f in glob.glob(os.path.join(r, "*")) if os.path.isfile(f)
                        and re.search(r"\.(log|txt|json|csv|tsv)$", f, re.I)]
        elif os.path.isfile(r):
            hallados = [r]
        else:
            hallados = [f for f in glob.glob(r) if os.path.isfile(f)]
        if not hallados:
            print("AVISO: no se encontro ningun log en: %s" % r)
        out.extend(sorted(hallados))
    return list(OrderedDict.fromkeys(out))


def rx_de_texto(texto):
    """[(json_crudo, linea)] de cada RX completo del texto. Respeta el texto original (formato y orden de llaves).
    Si no se puede separar nada, devuelve el texto entero (se reporta como RX invalido)."""
    dec, out, fin = json.JSONDecoder(), [], -1
    for m in re.finditer(r'\{\s*"(?:DocumentInfo|DepositsInfo|AdditionalInfo|FolioInfo)"', texto):
        if m.start() < fin:
            continue
        try:
            obj, j = dec.raw_decode(texto, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and "DocumentInfo" in obj:
            out.append((texto[m.start():j].strip(), texto.count("\n", 0, m.start()) + 1))
            fin = j
    return out or [(texto.strip(), 1)]


def leer_logs(archivos):
    """Devuelve la lista de transacciones (una por payload) en orden de aparicion."""
    txs = []
    actual = {}  # pid -> transaccion abierta (los hilos se intercalan en el log)

    def nueva(pid, ts, archivo, linea):
        t = {"pid": pid, "ts": ts, "archivo": archivo, "linea": linea, "tx": None, "rx": None,
             "resp": None, "estado": None, "mensaje": None, "fiscal": None, "linea_rx": None, "origen": "log"}
        txs.append(t)
        actual[pid] = t
        return t

    for archivo in archivos:
        texto = leer_texto(archivo)
        if texto.lstrip()[:1] == "{" and ('"FolioInfo"' in texto or '"DocumentInfo"' in texto):
            # no es un log: es un RX suelto (el JSON solo). v1.15: si trae varios pegados, o uno cortado
            # con otro adentro (pasa al copiar de la BD), se separan y se lee cada uno completo
            for crudo, linea in rx_de_texto(texto):
                m = re.search(r'"BusinessDateTime"\s*:\s*"([^"]*)"', crudo)
                t = nueva("RX", m.group(1).replace("T", " ") if m else "", archivo, linea)
                t.update(rx=crudo, linea_rx=linea, origen="rx")
                del actual["RX"]
            continue
        if _RE_B64.search(texto) and not any(HDR.match(l) or HDR2.match(l) for l in texto.splitlines()[:300]):
            tr = tramas_de_texto(texto, archivo)                 # nuevo v1.21: exporte de SSMS o trama ofuscada
            if tr:
                txs.extend(tr)
                continue
        lineas = texto.splitlines()
        i, n = 0, len(lineas)
        es_hdr = lambda l: HDR.match(l) or HDR2.match(l)
        while i < n:
            m = HDR.match(lineas[i])
            m2 = None if m else HDR2.match(lineas[i])
            if m2:                      # formato OFIS 22.x
                ts, hilo, _nivel, msg = m2.groups()
                pid = "T" + hilo.lstrip("0")
                mt, mr, mp = TX2.match(msg), RX2.match(msg), RESP2.search(msg)
                if mt or mr:
                    j = i + 1
                    while j < n and not es_hdr(lineas[j]):
                        j += 1
                    cuerpo = "\n".join([(mt or mr).group(1)] + lineas[i + 1:j]).strip()
                    if mt:
                        t = nueva(pid, ts, archivo, i + 1)
                        t["tx"] = cuerpo
                    else:
                        t = actual.get(pid) or nueva(pid, ts, archivo, i + 1)
                        if t.get("rx") and t.get("resp"):        # v1.16: el mismo folio va a otro partner (GENERIC2...):
                            t["rx_otros"] = t.get("rx_otros", 0) + 1   # se queda el RX y la respuesta del primero
                        else:
                            t["rx"], t["linea_rx"] = cuerpo, i + 2
                    i = j
                    continue
                if mp and pid in actual:
                    t = actual[pid]
                    partner, cuerpo = (mp.group(1) or "").strip(), mp.group(2).strip()
                    if t.get("resp"):                            # v1.16: respuestas de otros partners, aparte
                        t.setdefault("resp_otros", []).append((partner, cuerpo))
                    else:
                        t["resp"], t["partner"] = cuerpo, partner
                me = ESTADO.search(msg)
                if me and pid in actual:
                    t = actual[pid]
                    t["estado"], t["mensaje"], t["fiscal"] = me.group(1), me.group(2).strip(), me.group(3).strip()
                i += 1
                continue
            if not m:
                i += 1
                continue
            ts, _hilo, pid, _nivel, msg = m.groups()
            mb = BEGIN.match(msg)
            if mb:
                nombre = mb.group(1)
                fin = "[%s end]" % nombre
                j = i + 1
                while j < n and lineas[j].strip() != fin and not HDR.match(lineas[j]):
                    j += 1
                cuerpo = "\n".join(lineas[i + 1:j]).strip()
                if nombre == B_TX:
                    t = nueva(pid, ts, archivo, i + 1)
                    t["tx"] = cuerpo
                else:
                    t = actual.get(pid) or nueva(pid, ts, archivo, i + 1)
                    if nombre == B_RX:
                        t["rx"], t["linea_rx"] = cuerpo, i + 2
                    elif nombre == B_RESP:
                        t["resp"] = cuerpo
                # si el bloque quedo truncado, la linea j es un encabezado y se reprocesa
                i = j + 1 if (j < n and lineas[j].strip() == fin) else j
                continue
            me = ESTADO.search(msg)
            if me and pid in actual:
                t = actual[pid]
                t["estado"], t["mensaje"], t["fiscal"] = me.group(1), me.group(2).strip(), me.group(3).strip()
            i += 1

    txs = [t for t in txs if t["tx"] or t["rx"]]
    for t in txs:
        if t.get("origen") != "bd":                              # v1.21: los de tramas ya vienen indexados
            indexar(t)
    return txs


def _rx(patron, texto):
    m = re.search(patron, texto or "")
    return m.group(1) if m else None


# nuevo v1.19: busqueda por nombre. Se juntan los valores de las llaves "...Name" del RX (JSON) y del TX (XML):
# FirstName/LastName del huesped y del pagador, CompanyName, AccountName... sin tildes y en mayusculas.
NOMBRE_NO = {"QUEUENAME", "COUNTRYNAME", "HOTELNAME", "CITYNAME", "STATENAME", "USERNAME", "MACHINENAME",
             "BUCKETNAME", "TAXNAME", "FILENAME"}
_RE_NOMBRE_JS = re.compile(r'"(\w*Name)"\s*:\s*"([^"]*)"')
_RE_NOMBRE_XML = re.compile(r'<(?:\w+:)?(\w*Name)>([^<]*)<')
_RE_NOMBRE_ATR = re.compile(r'\b(\w*Name)="([^"]*)"')


def normalizar(texto):
    """Sin tildes, mayusculas y un solo espacio: 'Fundación  MarViva' -> 'FUNDACION MARVIVA'."""
    t = unicodedata.normalize("NFKD", str(texto or ""))
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).upper().split())


def nombres_de(rx, tx, js=None):
    """Texto con todos los nombres del folio (para buscar) y el nombre principal (pagador o huesped).
    Del RX ya leido se arma "nombre apellido" por persona; del TX y de un RX roto, llave por llave."""
    vistos, partes, personas = set(), [], {}

    def poner(v):
        v = normalizar(v)
        if v and v not in vistos:
            vistos.add(v)
            partes.append(v)

    def recorrer(o, donde):
        if isinstance(o, dict):
            completo = " ".join(normalizar(o.get(k)) for k in ("FirstName", "MiddleName", "LastName")
                                if isinstance(o.get(k), str) and normalizar(o.get(k)))
            if completo:
                personas.setdefault(donde, completo)
                poner(completo)
            for k, v in o.items():
                if isinstance(v, str) and k.endswith("Name") and k.upper() not in NOMBRE_NO \
                        and k not in ("FirstName", "MiddleName", "LastName"):
                    poner(v)
                    if k == "CompanyName":
                        personas.setdefault(donde + "/empresa", normalizar(v))
                elif isinstance(v, (dict, list)):
                    recorrer(v, k)
        elif isinstance(o, list):
            for v in o:
                recorrer(v, donde)

    if isinstance(js, (dict, list)):
        recorrer(js, "")
    textos = ((_RE_NOMBRE_XML, tx), (_RE_NOMBRE_ATR, tx)) + (() if js is not None else ((_RE_NOMBRE_JS, rx),))
    for patron, texto in textos:
        for llave, valor in patron.findall(texto or ""):
            if llave.upper() not in NOMBRE_NO:
                poner(valor)
    principal = next((personas[k] for k in ("PayeeInfo", "PayeeInfo/empresa", "GuestInfo") if personas.get(k)),
                     next(iter(personas.values()), ""))
    return " | ".join(partes), principal


def id_externo(resp):
    """IdExterno de Satcom: el valor de 'Comprobante recibido correctamente' en la respuesta del facturador."""
    try:
        for o in lista(((json.loads(resp or "") or {}).get("FiscalOutputs") or {}).get("Output")):
            if "recibido" in str(o.get("Name", "")).lower():
                return str(o.get("Value") or "").strip()
    except (ValueError, AttributeError):
        m = re.search(r'recibido[^"]*"\s*,\s*"Value"\s*:\s*"([^"]*)"', resp or "", re.I)
        if m:
            return m.group(1)
    return ""


def titulo_visor(t):
    """Título del visor JSON para un folio (v1.24): «RX folio <FolioNo> / bill <BillNo>»."""
    partes = [x for x in ("folio %s" % t.get("folio") if t.get("folio") else "",
                          "bill %s" % t.get("bill") if t.get("bill") else "") if x]
    return "RX " + (" / ".join(partes) if partes else "folio")


def indexar(t):
    """Saca BillNo / FolioNo / FiscalFolioId del RX; si no hay RX, del TX."""
    t["idext"] = id_externo(t.get("resp"))
    t["json"] = None
    campos = {}
    if t["rx"]:
        try:
            t["json"] = json.loads(t["rx"])
            # cambio v1.18: JSON valido pero sin la forma de un RX (FolioInfo como lista, DocumentInfo null...):
            # se trata como RX invalido en vez de reventar con AttributeError
            if not (isinstance(t["json"], dict) and isinstance(t["json"].get("DocumentInfo"), dict)
                    and isinstance(t["json"].get("FolioInfo", {}), dict)
                    and isinstance(t["json"].get("FolioInfo", {}).get("FolioHeaderInfo", {}), dict)):
                t["json"] = None
                raise ValueError("RX con estructura inesperada")
            di = t["json"].get("DocumentInfo", {})
            fh = t["json"].get("FolioInfo", {}).get("FolioHeaderInfo", {})
            campos = {"hotel": di.get("HotelCode"), "bill": di.get("BillNo") or fh.get("BillNo"),
                      "tipo": di.get("FolioType"), "fiscalid": di.get("FiscalFolioId"),
                      "folio": fh.get("FolioNo")}
        except ValueError:
            r = t["rx"]
            campos = {k: _rx(r'"%s"\s*:\s*"([^"]*)"' % llave, r) for k, llave in (
                ("hotel", "HotelCode"), ("bill", "BillNo"), ("tipo", "FolioType"),
                ("fiscalid", "FiscalFolioId"), ("folio", "FolioNo"))}
    x = t["tx"] or ""
    resp = {"hotel": r"<HotelCode>([^<]*)<", "bill": r"<BillNo>([^<]*)<", "tipo": r"<FolioType>([^<]*)<",
            "fiscalid": r"<FiscalFolioId>([^<]*)<", "folio": r'\bFolioNo="([^"]*)"'}
    for k, pat in resp.items():
        v = campos.get(k)
        t[k] = str(v).strip() if v not in (None, "") else (_rx(pat, x) or "")
    t["nombres"], t["nombre"] = nombres_de(t["rx"], x, t["json"])   # nuevo v1.19


# --------------------------------------------------------------------------
# Formato del JSON (igual a JsonTools: tabs, CRLF, sin tocar valores)
# --------------------------------------------------------------------------
def formatear_json(raw, sangria="\t", nl="\r\n"):
    """Reindenta el JSON token a token: no reordena llaves ni altera numeros."""
    out, nivel, i, n = [], 0, 0, len(raw)
    while i < n:
        c = raw[i]
        if c == '"':
            j = i + 1
            while j < n and raw[j] != '"':
                j += 2 if raw[j] == "\\" else 1
            out.append(raw[i:j + 1])
            i = j + 1
            continue
        if c in "{[":
            j = i + 1
            while j < n and raw[j] in " \t\r\n":
                j += 1
            if j < n and raw[j] in "}]":
                out.append(c + raw[j])
                i = j + 1
                continue
            nivel += 1
            out.append(c + nl + sangria * nivel)
        elif c in "}]":
            nivel -= 1
            out.append(nl + sangria * nivel + c)
        elif c == ",":
            out.append("," + nl + sangria * nivel)
        elif c == ":":
            out.append(": ")
        elif c not in " \t\r\n":
            out.append(c)
        i += 1
    return "".join(out)


# --------------------------------------------------------------------------
# Validaciones
# --------------------------------------------------------------------------
def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def lista(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def plata(v):
    s = "{:,.2f}".format(v)
    return s[:-3] if s.endswith(".00") else s


def tasa(v):
    return "{:g}%".format(v)


def impuestos_de_bucket(js):
    """Por cada bucket FLIP_TAX_CODES: {TrxCode: (TaxCodeNo, {tasas}, descripcion)}."""
    fi = js.get("FolioInfo", {})
    trx = {str(t.get("Code")): t for t in lista(fi.get("TrxInfo"))}
    tasas_cod = defaultdict(set)
    for p in lista(fi.get("Postings")):
        for g in lista((p.get("Generates") or {}).get("Generate")):
            if g.get("TaxRate") is not None:
                tasas_cod[str(g.get("TrxCode"))].add(num(g.get("TaxRate")))
    tasas_no = defaultdict(set)
    for x in lista((fi.get("TotalInfo", {}).get("Taxes") or {}).get("Tax")):
        if x.get("Percent") not in (None, ""):
            tasas_no[str(x.get("Name"))].add(num(x.get("Percent")))
    res = []
    for b in lista(fi.get("RevenueBucketInfo")):
        if b.get("BucketType") != "FLIP_TAX_CODES":
            continue
        det = OrderedDict()
        for c in [str(c) for c in lista(b.get("TrxCode"))]:
            info = trx.get(c, {})
            no = info.get("TaxCodeNo")
            no = None if no is None else str(no)
            det[c] = (no, tasas_cod[c] | (tasas_no[no] if no else set()), info.get("Description", ""))
        res.append((b, det))
    return res


def validar(js, tol=0.01):
    """Devuelve lista de (seccion, nivel, texto). nivel: OK / ERROR / AVISO / INFO."""
    r = []
    fi = js.get("FolioInfo", {})
    posts = lista(fi.get("Postings"))
    buckets = lista(fi.get("RevenueBucketInfo"))
    trx = {str(t.get("Code")): t for t in lista(fi.get("TrxInfo"))}

    def es_imp(code):
        t = trx.get(str(code), {})
        return t.get("TaxCodeNo") is not None or t.get("TrxCodeType") == "X"

    # ---- 1. Buckets de impuestos -------------------------------------
    S = "BUCKETS DE IMPUESTOS"
    bimp = impuestos_de_bucket(js)
    no_en = defaultdict(set)
    for b, det in bimp:
        nombre = "%s (%s) %s" % (b.get("BucketCode"), b.get("BucketValue", ""), b.get("Description", ""))
        nos = sorted({no for no, _, _ in det.values() if no})
        tasas = sorted({x for _, ts, _ in det.values() for x in ts})
        for no in nos:
            no_en[no].add(b.get("BucketCode"))
        resumen = "%s: %s -> TaxCodeNo %s, tasa %s" % (
            nombre, ", ".join(det), "/".join(nos) or "?", "/".join(tasa(x) for x in tasas) or "?")
        if len(nos) > 1 or len(tasas) > 1:
            r.append((S, "ERROR", "MEZCLA DE IMPUESTOS en " + resumen))
            for c, (no, ts, desc) in det.items():
                r.append((S, "INFO", "   TrxCode %s  TaxCodeNo %s  %s  %s" % (
                    c, no or "?", "/".join(tasa(x) for x in sorted(ts)) or "?", desc)))
        else:
            r.append((S, "OK", resumen))
        for c in det:
            if not es_imp(c):
                r.append((S, "AVISO", "%s: TrxCode %s no es un codigo de impuesto" % (b.get("BucketCode"), c)))
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", b.get("Description") or "")
        if m and tasas and all(abs(x - num(m.group(1).replace(",", "."))) > 0.001 for x in tasas):
            r.append((S, "AVISO", "%s: la descripcion dice %s%% pero la tasa real es %s" % (
                b.get("BucketCode"), m.group(1), "/".join(tasa(x) for x in tasas))))
    cmd = str(js.get("DocumentInfo", {}).get("Command") or "").upper()
    if not bimp and cmd not in ("Z_REPORT", "CHECKOUT") and posts:   # v1.16: Z_REPORT / CHECKOUT sin cargos no son factura
        r.append((S, "AVISO", "El RX no trae buckets FLIP_TAX_CODES"))
    elif not bimp:
        r.append((S, "INFO", "Sin buckets de impuestos (%s: no es una factura)" % (cmd or "sin cargos")))
    for no, bs in sorted(no_en.items()):
        if len(bs) > 1:
            r.append((S, "AVISO", "TaxCodeNo %s repartido en varios buckets: %s" % (no, ", ".join(sorted(bs)))))
    en_bucket = {str(c) for _, det in bimp for c in det}
    # un codigo de impuesto puede viajar a proposito en otro bucket (p.ej. servicio 10% de Ecuador como grupo)
    otro_bucket = OrderedDict()
    for b in buckets:
        if b.get("BucketType") != "FLIP_TAX_CODES":
            for c in lista(b.get("TrxCode")):
                otro_bucket.setdefault(str(c), b)
    imp_otro = sorted({str(p.get("TrxCode")) for p in posts if es_imp(p.get("TrxCode"))} - en_bucket & set(otro_bucket))
    for b in OrderedDict((id(otro_bucket[c]), otro_bucket[c]) for c in imp_otro).values():
        cods = [c for c in imp_otro if otro_bucket[c] is b]
        r.append((S, "INFO", "%s viaja en el bucket %s (%s %s), no como impuesto" % (
            ", ".join("%s %s" % (c, trx.get(c, {}).get("Description", "")) for c in cods),
            b.get("BucketCode"), b.get("BucketType"), b.get("BucketValue", ""))))
    en_bucket |= set(otro_bucket)
    for c in sorted({str(p.get("TrxCode")) for p in posts if es_imp(p.get("TrxCode"))} - en_bucket):
        r.append((S, "ERROR", "TrxCode de impuesto %s (%s) no esta en ningun bucket de impuestos" % (
            c, trx.get(c, {}).get("Description", ""))))
    # impuestos que generan los cargos (Generates) y que no llegan a ningun bucket de impuestos
    gen_fuera = OrderedDict()
    for p in posts:
        for g in lista((p.get("Generates") or {}).get("Generate")):
            c = str(g.get("TrxCode"))
            if c not in en_bucket:
                x = gen_fuera.setdefault(c, [set(), set()])
                x[0].add(str(p.get("TrxCode")))
                if g.get("TaxRate") is not None:
                    x[1].add(num(g.get("TaxRate")))
    for c, (origen, ts) in gen_fuera.items():
        r.append((S, "ERROR" if any(ts) else "AVISO", "Generate %s (tasa %s) del TrxCode %s no esta en ningun bucket de impuestos%s" % (
            c, "/".join(tasa(x) for x in sorted(ts)) or "?", ", ".join(sorted(origen)),
            "" if c in trx else " ni en TrxInfo")))
    vistos = defaultdict(lambda: defaultdict(list))
    for b in buckets:
        for c in lista(b.get("TrxCode")):
            vistos[b.get("BucketType")][str(c)].append(str(b.get("BucketCode")))
    for tipo, cods in vistos.items():
        for c, bs in sorted(cods.items()):
            if len(bs) > 1:
                r.append((S, "ERROR", "TrxCode %s esta en varios buckets %s: %s" % (c, tipo, ", ".join(bs))))

    # ---- 2. Totales ---------------------------------------------------
    S = "TOTALES"
    ti = fi.get("TotalInfo", {})
    gross, net, exento = num(ti.get("GrossAmount")), num(ti.get("NetAmount")), num(ti.get("NonTaxableAmount"))
    taxes = lista((ti.get("Taxes") or {}).get("Tax"))
    imp = sum(num(x.get("Value")) for x in taxes)

    def saldo(p):
        return num(p.get("GuestAccountDebit")) - num(p.get("GuestAccountCredit"))

    pagos = -sum(saldo(p) for p in posts if p.get("TrxType") == "FC")
    cargos = sum(saldo(p) for p in posts if p.get("TrxType") != "FC")
    b_pago = sum(num(b.get("BucketCodeTotalGross")) for b in buckets if str(b.get("BucketType", "")).startswith("FLIP_PAY"))
    grp = [b for b in buckets if b.get("BucketType") == "FLIP_TRX_BY_GRP"]
    bimp_l = [b for b in buckets if b.get("BucketType") == "FLIP_TAX_CODES"]
    # Gross: el impuesto incluido queda dentro del grupo; el bucket de impuesto solo trae el impuesto agregado
    b_grp = sum(num(b.get("BucketCodeTotalGross")) for b in grp)
    b_imp = sum(num(b.get("BucketCodeTotalGross")) for b in bimp_l)
    # Net: no todas las propiedades lo envian; si viene, grupos sin impuesto y bucket de impuesto con todo el impuesto
    con_net = any("BucketCodeTotalNet" in b for b in grp + bimp_l)
    b_grp_net = sum(num(b.get("BucketCodeTotalNet")) for b in grp)
    b_imp_net = sum(num(b.get("BucketCodeTotalNet")) for b in bimp_l)

    def cmp(etq, valor, detalle="", ref=None):
        ref = gross if ref is None else ref
        ok = abs(valor - ref) <= tol
        txt = "%-27s %15s" % (etq, plata(valor))
        if not ok:
            txt += "   dif %s" % plata(valor - ref)
        if detalle:
            txt += "   (%s)" % detalle
        r.append((S, "OK" if ok else "ERROR", txt))

    r.append((S, "INFO", "%-27s %15s" % ("Gross (TotalInfo)", plata(gross))))
    if abs(net + imp - gross) <= tol or not exento:
        cmp("Net + impuestos", net + imp, "%s + %s" % (plata(net), plata(imp)))
    else:
        cmp("Net + impuestos + exento", net + imp + exento, "%s + %s + %s" % (plata(net), plata(imp), plata(exento)))
    cmp("Pagos (postings FC)", pagos)
    cmp("Buckets de pago", b_pago)
    cmp("Cargos (postings)", cargos)
    cmp("Buckets grupos + impuestos", b_grp + b_imp, "%s + %s" % (plata(b_grp), plata(b_imp)))
    if con_net:     # solo cuando los buckets traen BucketCodeTotalNet
        cmp("Buckets net grupos + imp.", b_grp_net + b_imp_net, "%s + %s" % (plata(b_grp_net), plata(b_imp_net)))
        cmp("Bucket impuestos (net)", b_imp_net, "TotalInfo %s" % plata(imp), ref=imp)

    # impuesto por TaxCodeNo: TotalInfo.Taxes vs postings de impuesto
    tot_no, pos_no, pct_no = defaultdict(float), defaultdict(float), {}
    for x in taxes:
        tot_no[str(x.get("Name"))] += num(x.get("Value"))
        pct_no[str(x.get("Name"))] = x.get("Percent", "")
    for p in posts:
        t = trx.get(str(p.get("TrxCode")), {})
        if t.get("TaxCodeNo") is not None:
            pos_no[str(t.get("TaxCodeNo"))] += num(p.get("NetAmount"))
    for no in sorted(set(tot_no) | set(pos_no)):
        ok = abs(tot_no[no] - pos_no[no]) <= tol
        r.append((S, "OK" if ok else "ERROR", "%-27s %15s   (postings %s)" % (
            "Impuesto %s (%s%%)" % (no, pct_no.get(no, "?")), plata(tot_no[no]), plata(pos_no[no]))))
    return r


def conteo(res):
    return sum(1 for _, n, _ in res if n == "ERROR"), sum(1 for _, n, _ in res if n == "AVISO")


def imprimir_validacion(res):
    seccion = None
    for s, nivel, txt in res:
        if s != seccion:
            print("\n" + s)
            seccion = s
        print("  %-8s%s" % ("" if nivel == "INFO" else "[%s]" % nivel, txt))
    e, a = conteo(res)
    print("\nResultado: %s" % ("OK" if not e and not a else "%d error(es), %d aviso(s)" % (e, a)))


# --------------------------------------------------------------------------
# Salidas
# --------------------------------------------------------------------------
def nombre_base(t):
    limpio = lambda s: re.sub(r"[^A-Za-z0-9_-]", "", s or "") or "NA"
    return "%s_%s_%s" % (limpio(t["hotel"]), limpio(t["bill"]), limpio(t["folio"]))


def escribir(ruta, texto):
    with open(ruta, "w", encoding="utf-8", newline="") as f:
        f.write(texto)


def cabecera(t):
    print("=" * 78)
    print("%s | %s %s | FolioNo %s | FiscalFolioId %s" % (t["hotel"], t["tipo"], t["bill"], t["folio"], t["fiscalid"]))
    if t.get("origen") == "rx":
        print("RX suelto: %s" % os.path.basename(t["archivo"]))
        return
    print("%s | %s | %s linea %s" % (t["ts"], t["pid"], os.path.basename(t["archivo"]), t["linea_rx"] or t["linea"]))
    est = t["estado"] or "SIN RESPUESTA EN EL LOG"
    if t["estado"] == "SUCCESS":
        print("Respuesta: %s | Numero fiscal: %s" % (est, t["fiscal"]))
    else:
        print("Respuesta: %s | %s" % (est, t["mensaje"] or ""))


def texto_resp(t):
    """Respuesta del facturador lista para mostrar/guardar: (texto, extension)."""
    r = t["resp"] or ""
    es_json = r.lstrip().startswith(("{", "["))
    return (formatear_json(r) if es_json else r), ("json" if es_json else "txt")


def guardar(t, salida, rx=True, tx=False, resp=False, sufijo=""):
    """Escribe los archivos pedidos y devuelve [(etiqueta, ruta)]."""
    base, hechos = nombre_base(t) + sufijo, []
    if rx and t["rx"]:
        ruta = os.path.join(salida, "RX_%s.json" % base)
        if os.path.abspath(ruta) == os.path.abspath(t["archivo"]):    # no pisar el RX que se abrio
            ruta = os.path.join(salida, "RX_%s_formateado.json" % base)
        escribir(ruta, formatear_json(t["rx"]))
        hechos.append(("RX", ruta))
    if tx and t["tx"]:
        ruta = os.path.join(salida, "TX_%s.xml" % base)
        escribir(ruta, t["tx"].replace("\n", "\r\n"))
        hechos.append(("TX", ruta))
    if resp and t["resp"]:
        texto, ext = texto_resp(t)
        ruta = os.path.join(salida, "RESP_%s.%s" % (base, ext))
        escribir(ruta, texto)
        hechos.append(("RESP", ruta))
    return hechos


def extraer(t, salida, guardar_tx=False, guardar_resp=False, validar_rx=True, sufijo="", tol=0.01):
    cabecera(t)
    for etq, ruta in guardar(t, salida, True, guardar_tx or not t["rx"], guardar_resp, sufijo):
        print("%-4s -> %s" % (etq, ruta))
    if not t["rx"]:
        print("AVISO: este folio no tiene RX en el log (no hubo [Delivery Request]).")
    elif t["json"] is None:
        print("AVISO: el RX no es un JSON valido; se guardo tal cual venia en el log.")
    if validar_rx and t["json"] is not None:
        imprimir_validacion(validar(t["json"], tol))
    print()


def tabla(txs, extra=None):
    print("%-19s %-5s %-9s %-9s %-9s %-10s %-8s %-10s %s" % (
        "Fecha/hora", "P", "Tipo", "BillNo", "FolioNo", "FiscalId", "Estado", "IdExterno",
        extra[0] if extra else "Numero fiscal / mensaje"))
    for t in txs:
        suelto = t.get("origen") == "rx"
        ult = extra[1](t) if extra else (os.path.basename(t["archivo"]) if suelto else
                                         t["fiscal"] if t["estado"] == "SUCCESS" else (t["mensaje"] or ""))
        print("%-19s %-5s %-9s %-9s %-9s %-10s %-8s %-10s %s" % (
            t["ts"][:19], t["pid"], t["tipo"][:9], t["bill"], t["folio"], t["fiscalid"],
            "RX" if suelto else (t["estado"] or "?")[:8], t.get("idext") or "-", ult))


def exportar_idexternos(txs, ruta):
    """CSV (;) con los folios aceptados y su IdExterno, para buscarlos en mySatcom."""
    filas = [t for t in txs if t.get("idext")]
    with open(ruta, "w", encoding="utf-8-sig", newline="") as f:
        f.write("Hotel;Tipo;BillNo;FolioNo;FiscalFolioId;NumeroFiscal;IdExterno;Fecha\r\n")
        for t in filas:
            f.write(";".join(str(x or "") for x in (t["hotel"], t["tipo"], t["bill"], t["folio"], t["fiscalid"],
                                                    t["fiscal"], t["idext"], t["ts"][:19])) + "\r\n")
    return len(filas)


# --------------------------------------------------------------------------
# nuevo v1.20: buscar folios en la BD (sat_logging.dbo.log_tramas_flip) con la conexion del mySatcom.config.
# Solo SELECT con NOLOCK; la clave queda en memoria. El RX sale de request_opera (JSON) o de trama
# (Base64 de largo + GZip, como el Reprocesador).
# --------------------------------------------------------------------------
BD_BASE, BD_TABLA = "sat_logging", "dbo.log_tramas_flip"
BD_ESTADOS = {"1": "SUCCESS", "2": "ERROR", "3": "ERROR"}


def config_por_defecto():
    """Ruta del mySatcom.config: la del perfil de sesion o la primera que se encuentre en el equipo."""
    try:
        import satcom_sesion as SS
        cfg = SS.perfil().get("config", "")
        if cfg and os.path.isfile(cfg):
            return cfg
        return next(iter(SS.candidatos_config(SS.servicios_satcom() if os.name == "nt" else None)), "")
    except Exception:
        return ""


def conexion_bd(config):
    """dict de conexion (clave solo en memoria) desde el mySatcom.config."""
    import reprocesador_tramas as RP
    if not config or not os.path.isfile(config):
        raise ValueError("No encuentro el mySatcom.config: %s" % (config or "(sin ruta)"))
    c = RP.leer_mysatcom_config(config)
    if c.get("encriptado"):
        raise ValueError("La cadena de conexion del mySatcom.config esta encriptada: no se puede usar.")
    if not c.get("conn"):
        raise ValueError("El mySatcom.config no trae cadena de conexion (Transaccional).")
    return c["conn"]


def _rx_de_trama(trama):
    import gzip
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", str(trama or "")) + "==")
    except (ValueError, TypeError):
        return None
    for datos in (raw[4:], raw):
        try:
            return gzip.decompress(datos).decode("utf-8", "replace")
        except (OSError, EOFError):
            continue
    return None


def _t_de_fila(d, archivo, linea=None):
    """Folio (como los de leer_logs) desde una fila de log_tramas_flip (dict columna -> valor). None si no hay RX."""
    rx = str(d.get("request_opera") or "").strip()
    if not rx.startswith("{"):
        rx = _rx_de_trama(d.get("trama")) or rx or None
    if not rx:
        return None
    e = "" if d.get("estado") is None else str(d.get("estado")).strip()
    t = {"pid": str(d.get("id") or ""), "ts": str(d.get("fecha_in") or "").strip().replace(" ", "T"),
         "archivo": archivo, "linea": linea, "tx": None, "rx": rx,
         "resp": None, "estado": BD_ESTADOS.get(e, e or None), "mensaje": str(d.get("detalle_proceso") or ""),
         "fiscal": str(d.get("numero_comprobante") or ""), "linea_rx": linea, "origen": "bd",
         "id_externo_bd": str(d.get("id_externo") or "")}
    indexar(t)
    return t


# columnas de log_tramas_flip en el orden de SSMS (para exportes sin encabezado)
COLS_TRAMAS = ("id", "id_apiclient", "id_comprobante", "id_externo", "numero_comprobante", "fecha_in",
               "estado", "trama", "detalle_proceso", "id_emisor")
_RE_B64 = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")


def tramas_de_texto(texto, archivo="trama pegada"):
    """nuevo v1.21: folios desde tramas ofuscadas (Base64 de 4 bytes de largo + GZip del JSON) sin conectarse a la BD.
    Acepta un exporte de SSMS de log_tramas_flip (txt/csv separado por tab, coma o punto y coma, con o sin
    encabezado) o una trama sola pegada. Devuelve [] si no encuentra ninguna trama que se pueda desofuscar."""
    import csv
    texto = (texto or "").lstrip("\ufeff")
    solo = re.sub(r"\s+", "", texto)
    if solo and _RE_B64.fullmatch(solo):                          # una trama sola (puede venir partida en lineas)
        t = _t_de_fila({"trama": solo}, archivo, 1)
        return [t] if t else []
    lineas = [l for l in texto.splitlines() if l.strip()]
    if not lineas:
        return []
    prim = lineas[0]
    sep = "\t" if "\t" in prim else (";" if prim.count(";") > prim.count(",") else ",")
    try:
        csv.field_size_limit(1 << 30)
    except OverflowError:
        csv.field_size_limit(2 ** 31 - 1)
    filas = list(csv.reader(io.StringIO("\n".join(lineas)), delimiter=sep))
    cab = [normalizar(c).lower().strip().strip("[]") for c in filas[0]]
    if "trama" in cab or "request_opera" in cab:
        nombres, filas, base = cab, filas[1:], 2
    else:
        nombres, base = None, 1
    txs, vistos = [], set()
    for k, fila in enumerate(filas):
        fila = [c.strip() for c in fila]
        if nombres:
            d = dict(zip(nombres, fila))
        elif len(fila) == len(COLS_TRAMAS):
            d = dict(zip(COLS_TRAMAS, fila))
        else:
            d = {}
        for n in ("estado", "fecha_in", "detalle_proceso", "numero_comprobante", "id_externo", "id"):
            if str(d.get(n, "")).upper() == "NULL":
                d[n] = ""
        t = _t_de_fila(d, archivo, base + k) if (d.get("trama") or d.get("request_opera")) else None
        if not t:                                                 # columnas corridas: la celda que sea Base64
            for c in sorted(fila, key=len, reverse=True):
                if _RE_B64.fullmatch(c):
                    t = _t_de_fila(dict(d, trama=c, request_opera=""), archivo, base + k)
                    if t:
                        break
        if t:
            txs.append(t)
            vistos.add(k)
    if not txs:                                                   # ultimo recurso: cualquier Base64 del texto
        for m in _RE_B64.finditer(texto):
            t = _t_de_fila({"trama": m.group(0)}, archivo, texto.count("\n", 0, m.start()) + 1)
            if t:
                txs.append(t)
    return txs


def leer_bd(conn, bill=None, folio=None, fiscalid=None, nombre=None, dias=30, top=1000, consultar=None, comprobante=None):
    """Folios de log_tramas_flip (los mas recientes primero) con el mismo formato que leer_logs.
    Filtra en SQL por request_opera LIKE cuando esa columna existe; el filtro exacto se hace aqui.
    comprobante: numero_comprobante (001-FE-01-6642, o su final) o id_externo; se filtra solo en SQL."""
    if consultar is None:
        import reprocesador_tramas as RP
        consultar = lambda sql, params=(): RP.consultar(conn, BD_BASE, sql, params)
    _, cols = consultar("SELECT name FROM sys.columns WHERE object_id = OBJECT_ID(?) ORDER BY column_id",
                        ("[dbo].[log_tramas_flip]",))
    low = {str(r[0]).lower(): str(r[0]) for r in cols}
    if "trama" not in low and "request_opera" not in low:
        raise ValueError("%s.%s no tiene las columnas trama ni request_opera" % (BD_BASE, BD_TABLA))
    q = lambda n: "[" + low[n].replace("]", "]]") + "]"
    quiero = [n for n in ("id", "fecha_in", "estado", "numero_comprobante", "id_externo", "detalle_proceso",
                          "request_opera", "trama") if n in low]
    donde, params = [], []
    if dias and int(dias) > 0 and "fecha_in" in low:
        donde.append("%s >= DATEADD(day, -%d, GETDATE())" % (q("fecha_in"), int(dias)))
    if comprobante and str(comprobante).strip():
        cmp_ = [x for x in ("numero_comprobante", "id_externo") if x in low]
        if not cmp_:
            raise ValueError("%s no tiene numero_comprobante ni id_externo" % BD_TABLA)
        v = str(comprobante).strip()
        donde.append("(" + " OR ".join("%s = ? OR %s LIKE ?" % (q(x), q(x)) for x in cmp_) + ")")
        for _ in cmp_:
            params += [v, "%" + v.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]")]
    sin_like, n_cmp = list(donde), len(params)
    if "request_opera" in low:
        for a, ai in ((bill, ""), (folio, ""), (fiscalid, ""), (nombre, " COLLATE Latin1_General_CI_AI")):
            if a and str(a).strip():
                v = normalizar(a) if ai else str(a).strip()      # el nombre, sin tildes ni mayusculas
                donde.append("%s%s LIKE ?" % (q("request_opera"), ai))
                params.append("%" + v.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]") + "%")

    def armar(w):
        return "SELECT TOP (%d) %s FROM [dbo].[log_tramas_flip] WITH (NOLOCK)%s%s" % (
            int(top), ", ".join(q(n) for n in quiero), " WHERE " + " AND ".join(w) if w else "",
            " ORDER BY %s DESC" % q("fecha_in") if "fecha_in" in low else "")
    try:
        _, filas = consultar(armar(donde), tuple(params))
    except Exception:
        if len(params) == n_cmp:
            raise
        _, filas = consultar(armar(sin_like), tuple(params[:n_cmp]))   # sin LIKE en request_opera: se filtra aqui
    txs = []
    for r in filas:
        d = dict(zip(quiero, r))
        t = _t_de_fila(d, "BD %s id %s" % (BD_TABLA, d.get("id", "?")))
        if t:
            txs.append(t)
    if any(x and str(x).strip() for x in (bill, folio, fiscalid, nombre)):   # comprobante ya filtro en SQL
        txs = buscar(txs, bill or None, folio or None, fiscalid or None, nombre=nombre or None)
    return txs


def veredicto_bd(txs):
    """v1.22: si todos los intentos encontrados son del MISMO folio (bill o id externo), la frase de cómo quedó y qué
    hacer (pendientes.veredicto_folio). '' si son varios folios o no se puede."""
    claves = {(t.get("hotel") or "", t.get("bill") or t.get("id_externo_bd") or "") for t in txs or []}
    if len(claves) != 1 or not list(claves)[0][1]:
        return ""
    try:
        import pendientes as PN
    except Exception:
        return ""
    intentos = []
    for t in txs:
        di = (t.get("json") or {}).get("DocumentInfo") or {}
        e = str(t.get("estado") or "")
        intentos.append(dict(estado="1" if e == "SUCCESS" else ("2" if e == "ERROR" else ""), mensaje=t.get("mensaje", ""),
                             fecha=str(t.get("ts") or "").replace("T", " "), numero=t.get("fiscal", ""),
                             pais=di.get("CountryCode", "")))
    try:
        return PN.veredicto_folio(intentos)
    except Exception:
        return ""


def busca_nombre(t, nombre):
    """v1.19: True si el texto (parcial, sin tildes ni mayusculas) esta en algun nombre del folio."""
    aguja = normalizar(nombre)
    return bool(aguja) and aguja in t.get("nombres", "")


def buscar(txs, bill=None, folio=None, fiscalid=None, cualquiera=None, nombre=None):
    def ok(t, parcial):
        # cambio 1.26: si no hay coincidencia exacta, busca "contiene" sin distinguir mayusculas
        def eq(a, b):
            if parcial:
                return normalizar(a) in normalizar(b)
            return a == b
        if cualquiera is not None:
            return any(eq(cualquiera, v) for v in (t["bill"], t["folio"], t["fiscalid"]))
        return ((bill is None or eq(bill, t["bill"])) and (folio is None or eq(folio, t["folio"]))
                and (fiscalid is None or eq(fiscalid, t["fiscalid"]))
                and (nombre is None or busca_nombre(t, nombre)))
    hallados = [t for t in txs if ok(t, False)]
    if not hallados and any(v for v in (bill, folio, fiscalid, cualquiera)):
        hallados = [t for t in txs if ok(t, True)]
    if not hallados and cualquiera is not None and len(normalizar(cualquiera)) >= 3:
        hallados = [t for t in txs if busca_nombre(t, cualquiera)]     # v1.19: si no es un numero, por nombre
    return hallados


def extraer_varios(hallados, salida, **kw):
    if len(hallados) > 1:
        print("Se encontraron %d envios que coinciden:\n" % len(hallados))
        tabla(hallados)
        print()
    usados = defaultdict(int)
    for t in hallados:
        base = nombre_base(t)
        usados[base] += 1
        extraer(t, salida, sufijo="" if usados[base] == 1 else "_%s" % t["pid"], **kw)


def evaluar(t, tol=0.01):
    """Corre las validaciones del folio y deja el resumen en t["_val"]."""
    if t["json"] is None:
        t["_res"], t["_val"] = [], "SIN RX"
    else:
        try:
            t["_res"] = validar(t["json"], tol)
        except Exception as ex:                          # cambio v1.18: valores raros en el RX no tumban la lectura
            t["_res"] = [("RX", "ERROR", "No se pudo validar el RX (%s: %s)" % (type(ex).__name__, ex))]
        e, a = conteo(t["_res"])
        t["_val"] = "OK" if not e and not a else "%dE %dA" % (e, a)
    return t["_res"]


def evaluar_todos(txs, tol=0.01):
    """Imprime la validacion completa de cada folio. Devuelve cuantos tienen diferencias."""
    con_dif = 0
    for t in txs:
        cabecera(t)
        res = evaluar(t, tol)
        if t["json"] is None:
            print("\n  [AVISO] %s\n" % ("El RX no es un JSON valido; no se puede evaluar." if t["rx"]
                                         else "Este folio no tiene RX."))
            con_dif += 1
            continue
        imprimir_validacion(res)
        con_dif += t["_val"] != "OK"
        print()
    if len(txs) > 1:
        print("%d de %d con diferencias o avisos." % (con_dif, len(txs)))
    return con_dif


def auditar(txs, tol=0.01):
    """Valida todos los folios del log y consolida los buckets de impuestos."""
    fallas, consol = [], OrderedDict()
    for t in txs:
        res = evaluar(t, tol)
        if t["json"] is None:
            continue
        if t["_val"] != "OK":
            fallas.append((t, res))
        for b, det in impuestos_de_bucket(t["json"]):
            k = "%s (%s) %s" % (b.get("BucketCode"), b.get("BucketValue", ""), b.get("Description", ""))
            d = consol.setdefault(k, OrderedDict())
            for c, (no, ts, desc) in det.items():
                x = d.setdefault(c, [no, set(), desc, 0])
                x[1] |= ts
                x[3] += 1
    tabla(txs, ("Validacion", lambda t: t.get("_val", "")))
    for t, res in fallas:
        print("\n--- %s %s (FolioNo %s, %s)" % (t["tipo"], t["bill"], t["folio"], t["pid"]))
        for _, nivel, txt in res:
            if nivel in ("ERROR", "AVISO"):
                print("  [%s] %s" % (nivel, txt))
    print("\nBUCKETS DE IMPUESTOS VISTOS EN TODO EL LOG")
    mezclas = 0
    for k, d in consol.items():
        nos = {x[0] for x in d.values() if x[0]}
        tasas = {r for x in d.values() for r in x[1]}
        mal = len(nos) > 1 or len(tasas) > 1
        mezclas += mal
        print("  [%s] %s" % ("ERROR" if mal else "OK", k))
        for c, (no, ts, desc, veces) in d.items():
            print("          TrxCode %-6s TaxCodeNo %-3s %-6s %-22s %d folio(s)" % (
                c, no or "?", "/".join(tasa(r) for r in sorted(ts)) or "?", desc[:22], veces))
    con_rx = sum(1 for t in txs if t["json"] is not None)
    print("\nResumen: %d folios, %d con RX valido, %d con errores/avisos, %d bucket(s) con mezcla, %d rechazados por el facturador" % (
        len(txs), con_rx, len(fallas), mezclas, sum(1 for t in txs if t["estado"] not in (None, "SUCCESS"))))


# --------------------------------------------------------------------------
# Trama Satcom (<Requerimiento>) a partir del RX - modulo Colombia
# --------------------------------------------------------------------------
# Lo que no viene en el RX va en la config de cada propiedad (HotelCode).
# Se puede ampliar o sobrescribir con un trama_config.json junto al script.
TRAMA_CONFIG = {
    "BOGAT": {
        "CodigoEmisor": "19",
        "RazonSocialEmisor": "CO GRUPO SLAM SAS(GRSS-1): Identificacion=9006941089",
        "Establecimiento": "001",
        "Resoluciones": {
            "FACTURA": {"Resolucion": "18764094004611", "FechaResolucion": "2025-06-04T00:00:00", "Prefijo": "AL",
                        "SecuenciaInicio": "180001.0", "SecuenciaFin": "300000.0",
                        "FechaInicio": "2025-06-04T00:00:00", "FechaFin": "2027-06-04T00:00:00"},
            "NCREDITO": {"Resolucion": "18764027365529", "FechaResolucion": "2022-04-04T00:00:00", "Prefijo": "AL",
                         "SecuenciaInicio": "1.0", "SecuenciaFin": "80000.0",
                         "FechaInicio": "2022-04-04T00:00:00", "FechaFin": "2028-10-18T00:00:00"},
        },
    },
}
# v1.15: Metrotel (HMR) sale de la FE118727 autorizada. Llaves nuevas de la config (todas opcionales):
#   RucEmisor       NIT con digito de verificacion (si no esta, se toma de RazonSocialEmisor o se calcula)
#   DocAmts         false = no poner el campo DOC-AMTS en ceros (las tramas de Metrotel no lo traen)
#   FormasPago      CodigoFormaPago -> FormaPagoColombia ("49": "Contado")
#   FormaPagoDefecto true = a los codigos sin mapeo se les pone Contado / Credito segun el bucket
#   GruposExtra     TrxCode -> [BucketCode, Descripcion] para cargos que Opera no puso en ningun grupo
TRAMA_CONFIG["CB008"] = {
    "CodigoEmisor": "49",
    "RazonSocialEmisor": "Pais=Colombia;Nemonico=HMR;Id=9;Identificacion=9012377788;HOTEL METROTEL SAS",
    "RucEmisor": "9012377788",
    "Establecimiento": "001",
    "DocAmts": False,
    "FormasPago": {"2": "Credito", "49": "Contado"},
    "FormaPagoDefecto": True,
    "GruposExtra": {"5130": ["GROUP_20", "Miscelaneos"], "5131": ["GROUP_20", "Miscelaneos"],
                    "5132": ["GROUP_20", "Miscelaneos"]},
    "Resoluciones": {
        "FACTURA": {"Resolucion": "18764101574098", "FechaResolucion": "2025-11-14T00:00:00", "Prefijo": "FE",
                    "SecuenciaInicio": "100001.0", "SecuenciaFin": "200000.0",
                    "FechaInicio": "2025-11-14T00:00:00", "FechaFin": "2027-11-14T00:00:00"},
    },
}
TRAMA_DOC = {"FACTURA": ("01", "Factura"), "NCREDITO": ("91", "NotaCredito"), "NDEBITO": ("92", "NotaDebito")}
TRAMA_FP_CO = {"48": "Tarjeta"}                       # FormaPagoColombia (solo lo visto en tramas reales)
TRAMA_DOC_AMTS = ("TE 0000000000.00EX 0000000000.00GIVA 0000000000.00VIVA 0000000000.00"
                  "GICO 0000000000.00VICO 0000000000.00")
TRAMA_NC_REF = {"CodigoReferencia": "3", "CodigoReferenciaCR": "CorrigeMonto",
                "Motivo": "01", "MotivoDescripcion": "Anula documento de referencia"}


def ruta_trama_config():
    return os.path.join(os.path.dirname(os.path.abspath(sys.argv[0] or __file__)), "trama_config.json")


def trama_config(hotel):
    cfg = dict(TRAMA_CONFIG.get(hotel, {}))
    ruta = ruta_trama_config()
    if os.path.isfile(ruta):
        try:
            cfg.update(json.load(open(ruta, encoding="utf-8-sig")).get(hotel, {}))
        except (ValueError, OSError, AttributeError):
            pass
    return cfg


def _dec(v, nd=2):
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal(str(v)).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP))


def _f2(v):
    return "%.2f" % _dec(v)


def _fn(v):
    """Numero sin ceros sobrantes: 667500.0 -> 667500, 106.40 -> 106.4"""
    s = "%.2f" % _dec(v)
    return s.rstrip("0").rstrip(".") if "." in s else s


def _esc(v):
    from xml.sax.saxutils import escape
    return escape("" if v is None else str(v))


def _enmascarado(v):
    return not v or set(str(v).strip()) <= {"X", "x", "*"}


def identificacion_rx(js):
    """(tipo, numero, enmascarado) del cliente segun el RX."""
    pi = js.get("FolioInfo", {}).get("PayeeInfo", {})
    tipo = num_id = None
    for x in lista((pi.get("IdentificationInfos") or {}).get("IdentificationInfo")):
        if x.get("Primary") or tipo is None:
            tipo, num_id = x.get("IdType"), x.get("IdNumber")
    for k in lista((pi.get("KeywordInfos") or {}).get("KeywordInfo")):
        if str(k.get("KeywordType", "")).endswith("_IDTP") and not tipo:
            tipo = k.get("KeyWord")
    for v in (num_id, pi.get("ArNumber"), pi.get("Tax1No"), pi.get("Passport")):
        if not _enmascarado(v):
            return tipo, str(v).strip(), False
    return tipo, "", bool(num_id or pi.get("Tax1No") or pi.get("Passport"))


def dv_nit(nit):
    """Digito de verificacion DIAN de un NIT (modulo 11)."""
    pesos = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)
    d = re.sub(r"\D", "", str(nit or ""))
    if not d:
        return ""
    r = sum(int(c) * pesos[i] for i, c in enumerate(reversed(d)) if i < len(pesos)) % 11
    return str(11 - r if r > 1 else r)


def ruc_emisor(di, cfg):
    """NIT del emisor como lo pone Satcom: con digito de verificacion."""
    ptn = re.sub(r"\D", "", str(di.get("PropertyTaxNumber") or ""))
    if cfg.get("RucEmisor"):
        return re.sub(r"\D", "", str(cfg["RucEmisor"]))
    m = re.search(r"Identificacion=(\d+)", str(cfg.get("RazonSocialEmisor") or ""))
    if m and ptn and m.group(1).startswith(ptn):
        return m.group(1)
    if len(ptn) == 9:                                    # NIT colombiano sin DV
        return ptn + dv_nit(ptn)
    return ptn


def _es_impuesto(code, trx, imp_de):
    t = trx.get(str(code), {})
    return str(code) in imp_de or t.get("TaxCodeNo") is not None or t.get("TrxCodeType") == "X"


def cargos_sin_grupo(js):
    """{TrxCode: descripcion} de los cargos que no estan en ningun bucket FLIP_TRX_BY_GRP."""
    fi = js.get("FolioInfo", {})
    trx = {str(t.get("Code")): t for t in lista(fi.get("TrxInfo"))}
    buckets = lista(fi.get("RevenueBucketInfo"))
    imp_de = {str(c) for b in buckets if b.get("BucketType") == "FLIP_TAX_CODES" for c in lista(b.get("TrxCode"))}
    en_grupo = {str(c) for b in buckets if b.get("BucketType") == "FLIP_TRX_BY_GRP" for c in lista(b.get("TrxCode"))}
    out = OrderedDict()
    for p in lista(fi.get("Postings")):
        c = str(p.get("TrxCode"))
        if p.get("TrxType") == "FC" or c in en_grupo or _es_impuesto(c, trx, imp_de):
            continue
        if num(p.get("GrossAmount")) or num(p.get("NetAmount")) or num(p.get("GuestAccountDebit")):
            out[c] = trx.get(c, {}).get("Description", "")
    return out


def corregir_rx(js, cfg=None):
    """Agrega a los buckets de grupo los cargos que Opera no agrupo, segun GruposExtra de la config del hotel.
    Devuelve (js_corregido, cambios, faltan). No toca el original."""
    import copy
    di = js.get("DocumentInfo", {})
    cfg = trama_config(di.get("HotelCode") or "") if cfg is None else cfg
    extra = {str(k): v for k, v in (cfg.get("GruposExtra") or {}).items()}
    faltan = cargos_sin_grupo(js)
    if not faltan:
        return js, [], {}
    js = copy.deepcopy(js)
    fi = js["FolioInfo"]
    buckets = fi.setdefault("RevenueBucketInfo", [])
    posts = lista(fi.get("Postings"))
    cambios, quedan = [], OrderedDict()
    for c, desc in faltan.items():
        if c not in extra:
            quedan[c] = desc
            continue
        cod, nombre = extra[c][0], (extra[c][1] if len(extra[c]) > 1 else "")
        b = next((x for x in buckets if x.get("BucketType") == "FLIP_TRX_BY_GRP" and x.get("BucketCode") == cod), None)
        if b is None:
            b = OrderedDict([("BucketCode", cod), ("BucketType", "FLIP_TRX_BY_GRP"), ("BucketValue", None),
                             ("Description", nombre), ("BucketCodeTotalGross", 0.0), ("TrxCode", []),
                             ("BucketCodeTotalNet", 0.0)])
            buckets.append(b)
        b["TrxCode"] = lista(b.get("TrxCode")) + [c]
        mios = [p for p in posts if str(p.get("TrxCode")) == c]
        b["BucketCodeTotalGross"] = round(num(b.get("BucketCodeTotalGross")) + sum(num(p.get("GrossAmount")) for p in mios), 2)
        b["BucketCodeTotalNet"] = round(num(b.get("BucketCodeTotalNet")) + sum(num(p.get("NetAmount")) for p in mios), 2)
        cambios.append("TrxCode %s (%s) agregado al bucket %s %s" % (c, desc, cod, nombre))
    fi["RevenueBucketInfo"] = sorted(buckets, key=lambda x: str(x.get("BucketCode")))
    return js, cambios, quedan


def limpiar_consecutivo_co(consecutivo, prefijo):
    """v1.23: el consecutivo va SIN prefijo (NumeroDocumento = prefijo + consecutivo). Si se escribió con el prefijo
    (SETT1234, SETT-1234, «SETT 1234») o con separadores, se quita y se avisa. Devuelve (consecutivo, aviso)."""
    v = str(consecutivo or "").strip()
    if not v:
        return "", ""
    pre = str(prefijo or "").strip()
    limpio = v
    if pre and limpio.upper().startswith(pre.upper()):
        limpio = limpio[len(pre):]
    limpio = re.sub(r"[\s\-_/.]+", "", limpio)
    if not limpio.isdigit():
        return v, "El consecutivo %s no es solo números: revisa que no lleve el prefijo ni letras" % v
    if limpio != v:
        return limpio, "El consecutivo se escribió como «%s»: se usa %s (sin prefijo%s)" % (
            v, limpio, " " + pre if pre else "")
    return limpio, ""


def _trama_co(js, numero_id=None, consecutivo=None, fecha=None, tipo_id=None, id_requerimiento=None):
    """Modulo Colombia: arma el <Requerimiento> de Satcom. Devuelve (xml, avisos)."""
    avisos = []
    di, fi = js.get("DocumentInfo", {}), js.get("FolioInfo", {})
    fh, pi, ti = fi.get("FolioHeaderInfo", {}), fi.get("PayeeInfo", {}), fi.get("TotalInfo", {})
    hi, ri = js.get("HotelInfo", {}), js.get("ReservationInfo") or {}
    hotel = di.get("HotelCode") or hi.get("HotelCode") or ""
    cfg = trama_config(hotel)
    if not cfg:
        avisos.append("No hay config de trama para %s: faltan emisor y resolucion (ver trama_config.json)" % hotel)
    tipo_doc = str(fh.get("FolioType") or di.get("FolioType") or "FACTURA").upper()
    if tipo_doc not in TRAMA_DOC and str(fh.get("QueueName") or "").upper() in TRAMA_DOC:
        tipo_doc = str(fh.get("QueueName")).upper()        # v1.15: Opera Cloud manda FolioType "1" y el tipo en QueueName
    codigo, desc_doc = TRAMA_DOC.get(tipo_doc, ("01", "Factura"))
    es_nc = tipo_doc == "NCREDITO"
    res = (cfg.get("Resoluciones") or {}).get(tipo_doc) or {}
    prefijo = res.get("Prefijo") or (js.get("FiscalTerminalInfo") or {}).get("TerminalID") or ""
    signo = -1 if es_nc else 1

    js, cambios, sin_grupo = corregir_rx(js, cfg)       # v1.15: cargos que Opera no puso en ningun grupo
    fi = js.get("FolioInfo", {})
    avisos += ["Corregido en el RX: " + c for c in cambios]
    for c, d in sin_grupo.items():
        avisos.append("El cargo TrxCode %s (%s) no esta en ningun bucket de grupo (FLIP_TRX_BY_GRP): queda fuera del "
                      "detalle. Hay que agregarlo en Opera o en GruposExtra de la config de %s" % (c, d, hotel))
    trx = OrderedDict((str(t.get("Code")), t) for t in lista(fi.get("TrxInfo")))
    posts = lista(fi.get("Postings"))
    buckets = lista(fi.get("RevenueBucketInfo"))
    imp_de = {}                                          # TrxCode de impuesto -> (codigo, porcentaje)
    for b in buckets:
        if b.get("BucketType") == "FLIP_TAX_CODES":
            cod, _, pct = str(b.get("BucketValue") or "01|").partition("|")
            for c in lista(b.get("TrxCode")):
                imp_de[str(c)] = (cod, pct)

    # ---- detalle: una linea por bucket de grupo, con el neto de sus cargos
    lineas = []
    for b in buckets:
        if b.get("BucketType") != "FLIP_TRX_BY_GRP":
            continue
        cods = {str(c) for c in lista(b.get("TrxCode"))}
        neto, tasas, imp_opera, con_monto = 0.0, OrderedDict(), 0.0, False
        for p in posts:
            if str(p.get("TrxCode")) in cods:
                neto += num(p.get("NetAmount"))
                for g in lista((p.get("Generates") or {}).get("Generate")):
                    k = imp_de.get(str(g.get("TrxCode")))
                    if k:
                        tasas[k] = num(g.get("TaxRate"))
                        if g.get("NetAmount") not in (None, ""):      # v1.15: el impuesto que calculo Opera
                            imp_opera += num(g.get("NetAmount"))
                            con_monto = True
        if not tasas:
            avisos.append("%s (%s) no tiene impuesto en ningun bucket FLIP_TAX_CODES" % (b.get("BucketCode"), b.get("Description")))
            tasas[("01", "00")] = 0.0
        if len(tasas) > 1:
            avisos.append("%s tiene mas de un impuesto %s; se usa el primero" % (b.get("BucketCode"), list(tasas)))
        (cod, pct), tasa_ = next(iter(tasas.items()))
        base = _dec(neto * signo)
        valor = _dec(base * tasa_ / 100)
        if con_monto and len(tasas) == 1 and abs(_dec(imp_opera * signo) - valor) <= 0.05:
            valor = _dec(imp_opera * signo)              # el de Opera: asi base + IVA = total = pagos
        lineas.append(dict(codigo=b.get("BucketCode"), desc=b.get("Description", ""), base=base,
                           cod=cod, pct=pct, tasa=tasa_, valor=valor))

    # ---- resumen de impuestos (Identidad = ultima linea con ese impuesto)
    resumen = OrderedDict()
    for i, l in enumerate(lineas, 1):
        r = resumen.setdefault((l["cod"], l["pct"]), dict(tasa=l["tasa"], base=0.0, valor=0.0, ident=i))
        r["base"] += l["base"]
        r["valor"] += l["valor"]
        r["ident"] = i

    neto, bruto = abs(num(ti.get("NetAmount"))), abs(num(ti.get("GrossAmount")))
    if not bruto and not lineas:
        avisos.append("Folio en $0 sin consumos (solo movimientos de anticipo o pagos): revisa con el hotel si de "
                      "verdad se debe facturar")
    if lineas and abs(sum(l["valor"] for l in lineas) - (bruto - neto)) > 0.011:
        avisos.append("El IVA de las lineas (%s) no da el del folio (%s)" % (
            plata(sum(l["valor"] for l in lineas)), plata(bruto - neto)))
    if abs(sum(l["base"] for l in lineas) - neto) > 0.01:
        avisos.append("La suma del detalle (%s) no da el NetAmount (%s)" % (plata(sum(l["base"] for l in lineas)), plata(neto)))

    # ---- pagos
    pagos, credito = [], False
    for b in buckets:
        if not str(b.get("BucketType", "")).startswith("FLIP_PAY"):
            continue
        cod, _, cond = str(b.get("BucketValue") or "").partition("|")
        cod = "ZZ" if cod == "ZZZ" else cod
        credito |= cond.strip() == "2"
        pagos.append((cod, num(b.get("BucketCodeTotalGross"))))      # cambio v1.16: con signo (antes abs)
    signo = -1 if sum(t for _, t in pagos) < 0 else 1              # nuevo v1.16: NC con todo en negativo -> positivo
    pagos = [(c, t * signo) for c, t in pagos]
    contra = [(c, t) for c, t in pagos if t < 0]                     # un pago en contra (ajuste, devolucion de -11)
    if contra and any(t > 0 for _, t in pagos):                      # se descuenta del pago mayor: con abs() los pagos
        pagos = [(c, t) for c, t in pagos if t >= 0]                 # sumaban de mas y mySatcom rechazaba por tolerancia
        i = max(range(len(pagos)), key=lambda k: pagos[k][1])
        pagos[i] = (pagos[i][0], round(pagos[i][1] + sum(t for _, t in contra), 2))
        avisos.append("Pago(s) en negativo (%s) descontados del pago %s para que los pagos den el total" % (
            ", ".join("%s %s" % (c, plata(t)) for c, t in contra), pagos[i][0]))
    fp_campos = []
    for i, (c, t) in enumerate(trx.items(), 1):
        monto = sum(num(p.get("GuestAccountCredit")) for p in posts if str(p.get("TrxCode")) == c and p.get("TrxType") == "FC")
        if any(str(p.get("TrxCode")) == c and p.get("TrxType") == "FC" for p in posts):
            fp_campos.append((i, "FP" + t.get("Description", ""), _f2(monto)))

    # ---- cliente
    tipo_rx, num_id, masc = identificacion_rx(js)
    tipo_id = tipo_id or tipo_rx
    if numero_id:
        num_id = numero_id
    elif not num_id:
        avisos.append("El RX trae el documento del cliente %s: hay que digitarlo" % ("enmascarado" if masc else "vacio"))
    if not tipo_id:
        avisos.append("El RX no trae el tipo de documento del cliente")
    addr = pi.get("Address") or {}
    gi = ri.get("GuestInfo") or {}

    # ---- fecha de emision (la del reloj de la propiedad, o la que se pase)
    f = fecha or hi.get("PropertyDateTime") or fh.get("LocalBillGenerationDate") or di.get("BusinessDateTime") or ""
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d:\d\d:\d\d)", f)
    f_iso = "%s-%s-%sT%s" % m.groups() if m else f
    f_dmy = "%s/%s/%s %s" % (m.group(3), m.group(2), m.group(1), m.group(4)) if m else f
    consecutivo, aviso_cons = limpiar_consecutivo_co(consecutivo, prefijo)   # nuevo v1.23: se escribió con prefijo
    if aviso_cons:
        avisos.append(aviso_cons)
    if not consecutivo:
        avisos.append("Sin consecutivo: NumeroDocumento queda solo con el prefijo %s" % prefijo)

    X = []
    w = X.append

    def campo(i, d, v):
        w('    <Campo id="%s">\n      <Descripcion>%s</Descripcion>\n      <Valor>%s</Valor>\n    </Campo>' % (i, _esc(d), _esc(v)))

    def bloque_imp(ident, cod, pct, tasa_, base, valor, sangria):
        s = " " * sangria
        return "\n".join(s + x for x in (
            "<Impuesto>", "  <Identidad>%s</Identidad>" % ident, "  <CodigoImpuesto>%s</CodigoImpuesto>" % cod,
            "  <Impuesto />", "  <CodigoPorcentaje>%s</CodigoPorcentaje>" % pct, "  <Porcentaje>%.2f</Porcentaje>" % tasa_,
            "  <BaseImponible>%s</BaseImponible>" % _f2(base), "  <Valor>%s</Valor>" % _f2(valor),
            '  <UnidadMedida xsi:nil="true" />', '  <FechaPago xsi:nil="true" />', '  <ValorImpuestoRenta xsi:nil="true" />',
            '  <AnioEjercicioFiscal xsi:nil="true" />', "  <Exonerado>false</Exonerado>", "</Impuesto>"))

    w('<?xml version="1.0" encoding="utf-8"?>')
    w('<Requerimiento xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">')
    w("  <InformacionAdicional>")
    info = [("BILL NO", fh.get("FolioNo")), ("CAJERO", fh.get("CashierNumber"))]
    if cfg.get("DocAmts", True):                         # v1.15: Metrotel no lo lleva
        info.append(("DOC-AMTS", TRAMA_DOC_AMTS))
    info.append(("EMAIL", pi.get("Email")))
    info.append(("FOLIO", fh.get("BillNo") or di.get("BillNo")))
    if ri:
        info += [("HUESPED", ("%s %s" % (gi.get("FirstName") or "", gi.get("LastName") or "")).strip()),
                 ("LLEGADA", ri.get("ArrivalDate")), ("RESERVA", ri.get("ConfirmationNo")), ("ROOM", ri.get("RoomNumber")),
                 ("SALIDA", ri.get("DepartureDate")), ("TARIFA", _fn(num(ri.get("RoomRate"))))]
    for d, v in info:
        if v not in (None, ""):
            campo(1, d, v)
    for i, d, v in fp_campos:
        campo(i, d, v)
    w("  </InformacionAdicional>")
    w("  <Codigo>%s</Codigo>" % codigo)
    w("  <CodigoControl>%s</CodigoControl>" % _esc(di.get("FiscalFolioId")))
    w("  <Descripcion>%s</Descripcion>" % desc_doc)
    w("  <NumeroDocumento>%s%s</NumeroDocumento>" % (_esc(prefijo), _esc(consecutivo or "")))
    w("  <FechaEmision>%s</FechaEmision>" % f_dmy)
    w("  <FechaEmisionPais>01/01/0001 00:00:00</FechaEmisionPais>")
    w("  <FechaEmisionFormatoPais>%s</FechaEmisionFormatoPais>" % f_iso)
    w("  <TasaCambioPrincipal>1</TasaCambioPrincipal>\n  <TasaCambioAlternativa>0</TasaCambioAlternativa>")
    w("  <ValorMinimoPrincipal>0</ValorMinimoPrincipal>\n  <ValorMinimoAlternativo>0</ValorMinimoAlternativo>")
    w("  <CondicionVenta>%s</CondicionVenta>\n  <CondicionVentaCR>%s</CondicionVentaCR>" % (
        ("2", "Credito") if credito else ("1", "Contado")))
    w("  <CodigoReferencia />")
    w("  <TotalSinImpuestos>%s</TotalSinImpuestos>\n  <TotalConImpuestos>%s</TotalConImpuestos>" % (_f2(neto), _f2(bruto)))
    w("  <ResumenComprobante>\n    <MontoTotalSujetoIva xsi:nil=\"true\" />")
    w("    <CodigoMoneda>%s</CodigoMoneda>\n    <TipoCambio>1</TipoCambio>\n    <TotalDescuentos>0</TotalDescuentos>" % _esc(
        fh.get("InvoiceCurrencyCode") or hi.get("LocalCurrency") or "COP"))
    w("    <TotalImpuesto>%s</TotalImpuesto>\n    <TotalImpAsumEmisorFabrica xsi:nil=\"true\" />" % _f2(bruto - neto))
    w("    <TotalComprobante>%s</TotalComprobante>\n    <TotalMercNoSujeta xsi:nil=\"true\" />" % _f2(bruto))
    w("    <TotalServNoSujeto xsi:nil=\"true\" />\n  </ResumenComprobante>")
    w("  <Retencion />\n  <DetallesProceso />")
    w('  <CodigoPagoLocalizacionExtranjera xsi:nil="true" />\n  <CodigoTipoRegimenFiscalExterior xsi:nil="true" />')
    w('  <CodigoPaisEfectuaPago xsi:nil="true" />\n  <AplicaConvenioDobleTributacion>false</AplicaConvenioDobleTributacion>')
    w("  <EsPagoExteriorSujetoRetencionNormaLegal>false</EsPagoExteriorSujetoRetencionNormaLegal>")
    w("  <Impuestos>")
    for (cod, pct), r in resumen.items():
        w(bloque_imp(r["ident"], cod, pct, r["tasa"], r["base"], r["valor"], 4))
    w("  </Impuestos>")
    w("  <ValidarFP>true</ValidarFP>")
    w("  <Pagos>")
    fp_cfg = dict(TRAMA_FP_CO, **{str(k): v for k, v in (cfg.get("FormasPago") or {}).items()})
    for cod, total in pagos:
        w("    <Pago>")
        fp = fp_cfg.get(cod) or (("Credito" if credito else "Contado") if cfg.get("FormaPagoDefecto") else "")
        if fp:
            w("      <FormaPagoColombia>%s</FormaPagoColombia>" % fp)
        w("      <CodigoFormaPago>%s</CodigoFormaPago>\n      <Total>%s</Total>" % (_esc(cod), _fn(total)))
        w("      <Plazo>0</Plazo>\n      <UnidadTiempo>Dias</UnidadTiempo>\n      <InformacionAdicional />\n    </Pago>")
    w("  </Pagos>")
    w("  <NoProcesable>false</NoProcesable>\n  <ImprimeComprobante>false</ImprimeComprobante>")
    w("  <Propina>0</Propina>\n  <Pais>%s</Pais>" % _esc(di.get("CountryName") or "Colombia"))
    if id_requerimiento:                                 # v1.15: reproceso del comprobante que ya existe
        w("  <IdRequerimiento>%s</IdRequerimiento>" % _esc(id_requerimiento))
    w("  <ReprocesoManual>false</ReprocesoManual>")
    w("  <CodigoEmisor>%s</CodigoEmisor>" % _esc(cfg.get("CodigoEmisor", "")))
    w("  <RucEmisor>%s</RucEmisor>" % ruc_emisor(di, cfg))
    w("  <RazonSocialEmisor>%s</RazonSocialEmisor>" % _esc(cfg.get("RazonSocialEmisor", hi.get("LegalOwner", ""))))
    w("  <Establecimiento>%s</Establecimiento>\n  <Punto>%s</Punto>" % (_esc(cfg.get("Establecimiento", "001")), _esc(prefijo)))
    w("  <Moneda>%s</Moneda>\n  <Version>Version21</Version>\n  <TotalTributos>0</TotalTributos>" % _esc(
        fh.get("InvoiceCurrencyCode") or "COP"))
    w('  <Cliente id="%s">' % _esc(pi.get("NameId")))
    w("    <RazonSocial>%s</RazonSocial>" % _esc("%s %s" % (pi.get("FirstName") or "", pi.get("LastName") or "")))
    w("    <Direccion>%s</Direccion>" % _esc(addr.get("Address1")))
    w("    <TipoIdentificacion>%s</TipoIdentificacion>" % _esc(tipo_id))
    w("    <NumeroIdentificacion>%s</NumeroIdentificacion>" % _esc(num_id))
    w("    <TipoCliente>%s</TipoCliente>" % _esc(pi.get("NameType")))
    w("    <CodigoPais>%s</CodigoPais>\n    <Ubicacion />" % _esc(addr.get("IsoCode") or addr.get("Country")))
    w("    <email>%s</email>" % _esc(pi.get("Email")))
    w('    <NombreComercial xsi:nil="true" />\n    <NumeroContribuyenteEspecial xsi:nil="true" />')
    w('    <ContabilidadObligada xsi:nil="true" />\n    <CodigoTipoSujetoRetenido xsi:nil="true" />')
    w("    <EsParteRelacionalConEmisor>false</EsParteRelacionalConEmisor>\n  </Cliente>")
    w("  <Transporte />\n  <TipoEnvio />")
    if es_nc:
        asoc = fh.get("AssociatedBillFiscalBillNo")
        if not asoc:
            avisos.append("La nota credito no trae la factura asociada (AssociatedBillFiscalBillNo)")
        a_cod = TRAMA_DOC.get(str(fh.get("AssociatedBillFolioType") or "FACTURA").upper(), ("01",))[0]
        ref = dict(TRAMA_NC_REF, **(cfg.get("ReferenciaNC") or {}))
        w('  <DocumentosAsociados>\n    <Documento id="1">')
        w("      <Codigo>%s</Codigo>\n      <NumeroDocumento>%s</NumeroDocumento>" % (a_cod, _esc(asoc)))
        w("      <FechaEmision>%s %s</FechaEmision>" % (_esc(fh.get("AssociatedBillFiscalBillGenerationDate")),
                                                       _esc(fh.get("AssociatedBillFiscalBillGenerationTime"))))
        w("      <TasaCambioPrincipal>0</TasaCambioPrincipal>\n      <TasaCambioAlternativa>0</TasaCambioAlternativa>")
        w("      <ValorMinimoPrincipal>0</ValorMinimoPrincipal>\n      <ValorMinimoAlternativo>0</ValorMinimoAlternativo>")
        w("      <CondicionVenta />\n      <CodigoReferencia>%s</CodigoReferencia>" % ref["CodigoReferencia"])
        w("      <CodigoReferenciaCR>%s</CodigoReferenciaCR>" % ref["CodigoReferenciaCR"])
        w("      <TotalSinImpuestos>0</TotalSinImpuestos>\n      <TotalConImpuestos>0</TotalConImpuestos>")
        w("      <DetallesProceso />")
        w('      <CodigoPagoLocalizacionExtranjera xsi:nil="true" />\n      <CodigoTipoRegimenFiscalExterior xsi:nil="true" />')
        w('      <CodigoPaisEfectuaPago xsi:nil="true" />\n      <AplicaConvenioDobleTributacion>false</AplicaConvenioDobleTributacion>')
        w("      <EsPagoExteriorSujetoRetencionNormaLegal>false</EsPagoExteriorSujetoRetencionNormaLegal>")
        w("      <ValidarFP>true</ValidarFP>\n      <Motivos>\n        <Motivo id=\"1\">")
        w("          <Descripcion>%s</Descripcion>\n          <Valor>%s</Valor>" % (_esc(ref["MotivoDescripcion"]), _esc(ref["Motivo"])))
        w("        </Motivo>\n      </Motivos>\n    </Documento>\n  </DocumentosAsociados>")
    w("  <Detalles>")
    for i, l in enumerate(lineas, 1):
        w('    <Detalle id="%d">\n      <Cantidad>1</Cantidad>\n      <Descuento>0.00</Descuento>' % i)
        w("      <SubTotal>%s</SubTotal>\n      <Total>%s</Total>" % (_f2(l["base"]), _f2(l["base"])))
        w("      <Tipo>Servicio</Tipo>\n      <Exonerar>false</Exonerar>")
        w('      <Producto id="%d">\n        <TipoProducto />\n        <Codigo>%s</Codigo>' % (i, _esc(l["codigo"])))
        w("        <Descripcion>%s</Descripcion>\n        <UnidadMedida>Os</UnidadMedida>" % _esc(l["desc"]))
        w("        <ValorUnitario>%s</ValorUnitario>\n        <CineCenter>false</CineCenter>\n      </Producto>" % _f2(l["base"]))
        w("      <Descripcion>%s</Descripcion>\n      <Impuestos>" % _esc(l["desc"]))
        w(bloque_imp(i, l["cod"], l["pct"], l["tasa"], l["base"], l["valor"], 8))
        w("      </Impuestos>\n    </Detalle>")
    w("  </Detalles>")
    w("  <DetalleExportacion />\n  <Canal>EnvioTramaOffApiCliente</Canal>")
    w("  <TotalIsc>0</TotalIsc>\n  <TotalIgv>0</TotalIgv>\n  <Gravadas>0</Gravadas>\n  <TotalDetraccion>0</TotalDetraccion>")
    w("  <Procesar>true</Procesar>\n  <Actividad />")
    if res:
        w("  <ResolucionFiscal>")
        for k in ("Resolucion", "FechaResolucion", "Prefijo", "SecuenciaInicio", "SecuenciaFin", "FechaInicio", "FechaFin"):
            w("    <%s>%s</%s>" % (k, _esc(res.get(k, "")), k))
        w("  </ResolucionFiscal>")
    else:
        avisos.append("No hay resolucion configurada para %s en %s" % (tipo_doc, hotel))
    w("</Requerimiento>")
    return "\n".join(X) + "\n", avisos


# ---- registro de paises ------------------------------------------------------
# Para agregar un pais:
#   1. escribir _trama_xx(js, numero_id, consecutivo, fecha, tipo_id) -> (xml, avisos),
#      reutilizando _dec/_f2/_fn/_esc/identificacion_rx y la config por hotel (trama_config);
#   2. registrarlo aqui con el CountryCode del RX y el nombre que Satcom pone en <Pais>;
#   3. validar con "Crear config desde trama" sobre una carpeta de tramas + el log de esos folios.
# nuevo v1.17: modulo Ecuador. Sacado del InComprobante de HILLARY (bill 57009, factura 002-001-000183188) contra su RX.
# Solo hay UNA muestra: lo marcado "SUPUESTO" se valida con mas tramas y la config del hotel lo puede corregir.
TRAMA_DOC_EC = {"FACTURA": ("01", "Factura"), "NCREDITO": ("04", "NotaCredito"), "NDEBITO": ("05", "NotaDebito")}
# CodigoFormaPago SRI -> (FormaPagoEcuador, otros paises que Satcom llena en el mismo Pago)
TRAMA_FP_EC = OrderedDict([
    ("01", ("SIN_UTILIZACION_DEL_SISTEMA_FINANCIERO_01", OrderedDict([
        ("FormaPagoCostaRica", "Efectivo"), ("FormaPagoPeru", "Efectivo"),
        ("FormaPagoColombia", "Contado"), ("FormaPagoArgentina", "Contado")]))),
    ("20", ("OTROS_CON_UTILIZACION_DEL_SISTEMA_FINANCIERO_20", OrderedDict([("FormaPagoColombia", "Cheque")]))),
])
TRAMA_FP_EC_SUPUESTO = {                                 # SUPUESTO: nombres armados con la tabla 24 del SRI
    "15": "COMPENSACION_DE_DEUDAS_15", "16": "TARJETA_DE_DEBITO_16", "17": "DINERO_ELECTRONICO_17",
    "18": "TARJETA_PREPAGO_18", "19": "TARJETA_DE_CREDITO_19", "21": "ENDOSO_DE_TITULOS_21",
}


def _udf(js, nombre):
    for g in (js.get("UserDefinedFields") or {}).values():
        for x in lista(g):
            for u in lista((x or {}).get("UDF")):
                if u.get("Name") == nombre and u.get("Value") not in (None, ""):
                    return str(u["Value"])
    return ""


def _es_servicio(b, trx):
    """Bucket del 10% de servicio (va a <Propina>, no al detalle): BucketValue 9|9 o solo cargos tipo S."""
    if str(b.get("BucketValue") or "").startswith("9|"):
        return True
    cods = [str(c) for c in lista(b.get("TrxCode"))]
    return bool(cods) and all(trx.get(c, {}).get("FiscalTrxCodeType") == "S" for c in cods)


def _trama_ec(js, numero_id=None, consecutivo=None, fecha=None, tipo_id=None, id_requerimiento=None):
    """Modulo Ecuador: arma el <Requerimiento> (InComprobante) de Satcom. Devuelve (xml, avisos)."""
    avisos = []
    di, fi = js.get("DocumentInfo", {}), js.get("FolioInfo", {})
    fh, pi, ti = fi.get("FolioHeaderInfo", {}), fi.get("PayeeInfo", {}), fi.get("TotalInfo", {})
    hi, ri = js.get("HotelInfo", {}), js.get("ReservationInfo") or {}
    hotel = di.get("HotelCode") or hi.get("HotelCode") or ""
    cfg = trama_config(hotel)
    tipo_doc = str(fh.get("FolioType") or di.get("FolioType") or "FACTURA").upper()
    if tipo_doc not in TRAMA_DOC_EC and str(fh.get("QueueName") or "").upper() in TRAMA_DOC_EC:
        tipo_doc = str(fh.get("QueueName")).upper()
    codigo, desc_doc = TRAMA_DOC_EC.get(tipo_doc, ("01", "Factura"))
    es_nc = tipo_doc == "NCREDITO"
    if tipo_doc != "FACTURA":
        avisos.append("%s de Ecuador: armada por analogia, sin trama real para comparar (pide una al hotel)" % desc_doc)
    signo = -1 if es_nc else 1
    moneda = fh.get("InvoiceCurrencyCode") or hi.get("LocalCurrency") or "USD"

    js, cambios, sin_grupo = corregir_rx(js, cfg)
    fi = js.get("FolioInfo", {})
    avisos += ["Corregido en el RX: " + c for c in cambios]
    for c, d in sin_grupo.items():
        avisos.append("El cargo TrxCode %s (%s) no esta en ningun bucket de grupo (FLIP_TRX_BY_GRP): queda fuera del "
                      "detalle. Hay que agregarlo en Opera o en GruposExtra de la config de %s" % (c, d, hotel))
    trx = OrderedDict((str(t.get("Code")), t) for t in lista(fi.get("TrxInfo")))
    posts = lista(fi.get("Postings"))
    buckets = lista(fi.get("RevenueBucketInfo"))
    imp_de, imp_total = {}, OrderedDict()                # TrxCode de IVA -> (codigo, porcentaje); total por bucket
    for b in buckets:
        if b.get("BucketType") == "FLIP_TAX_CODES":
            cod, _, pct = str(b.get("BucketValue") or "2|0").partition("|")
            imp_total[(cod, pct)] = imp_total.get((cod, pct), 0.0) + num(b.get("BucketCodeTotalGross"))
            for c in lista(b.get("TrxCode")):
                imp_de[str(c)] = (cod, pct)

    # ---- detalle: una linea por bucket de grupo; el 10% de servicio va a <Propina>
    lineas, propina = [], 0.0
    for b in buckets:
        if b.get("BucketType") != "FLIP_TRX_BY_GRP":
            continue
        if _es_servicio(b, trx):
            propina += num(b.get("BucketCodeTotalGross"))
            continue
        cods = {str(c) for c in lista(b.get("TrxCode"))}
        neto, tasas = 0.0, OrderedDict()
        for p in posts:
            if str(p.get("TrxCode")) in cods:
                neto += num(p.get("NetAmount"))
                for g in lista((p.get("Generates") or {}).get("Generate")):
                    k = imp_de.get(str(g.get("TrxCode")))
                    if k:
                        tasas[k] = num(g.get("TaxRate"))
        if not neto:                                     # SUPUESTO: un grupo en 0 no va al detalle
            avisos.append("%s (%s) suma 0: no se pone en el detalle" % (b.get("BucketCode"), b.get("Description")))
            continue
        if not tasas:
            avisos.append("%s (%s) no tiene IVA en ningun bucket FLIP_TAX_CODES: va con IVA 0%% (2|0)" % (
                b.get("BucketCode"), b.get("Description")))
            tasas[("2", "0")] = 0.0
        if len(tasas) > 1:
            avisos.append("%s tiene mas de un IVA %s; se usa el primero" % (b.get("BucketCode"), list(tasas)))
        (cod, pct), tasa_ = next(iter(tasas.items()))
        base = _dec(neto * signo)
        lineas.append(dict(codigo=b.get("BucketCode"), desc=b.get("Description", ""), base=base,
                           cod=cod, pct=pct, tasa=tasa_, valor=_dec(base * tasa_ / 100)))
    propina = _dec(abs(propina))

    resumen = OrderedDict()
    for l in lineas:
        r = resumen.setdefault((l["cod"], l["pct"]), dict(tasa=l["tasa"], base=0.0, valor=0.0))
        r["base"] += l["base"]
        r["valor"] += l["valor"]
    for k, r in resumen.items():                         # el IVA de la cabecera es el del bucket de Opera
        if k in imp_total and abs(abs(imp_total[k]) - r["valor"]) <= 0.05:
            r["valor"] = abs(imp_total[k])

    neto, bruto = abs(num(ti.get("NetAmount"))), abs(num(ti.get("GrossAmount")))
    base_total = sum(l["base"] for l in lineas)
    iva = sum(r["valor"] for r in resumen.values())
    if abs(base_total - neto) > 0.01:
        avisos.append("La suma del detalle (%s) no da el NetAmount (%s)" % (plata(base_total), plata(neto)))
    if abs(base_total + iva + propina - bruto) > 0.011:
        avisos.append("Detalle + IVA + servicio (%s) no da el total del folio (%s)" % (
            plata(base_total + iva + propina), plata(bruto)))
    if not bruto and not lineas:
        avisos.append("Folio en $0 sin consumos: revisa con el hotel si de verdad se debe facturar")

    # ---- pagos (en el orden de los buckets del RX)
    pagos = []
    for b in buckets:
        if str(b.get("BucketType", "")).startswith("FLIP_PAY"):
            cod = str(b.get("BucketValue") or "").partition("|")[0].strip()
            pagos.append((cod, num(b.get("BucketCodeTotalGross"))))
    sg = -1 if sum(t for _, t in pagos) < 0 else 1
    pagos = [(c, t * sg) for c, t in pagos]
    contra = [(c, t) for c, t in pagos if t < 0]
    if contra and any(t > 0 for _, t in pagos):
        pagos = [(c, t) for c, t in pagos if t >= 0]
        i = max(range(len(pagos)), key=lambda k: pagos[k][1])
        pagos[i] = (pagos[i][0], round(pagos[i][1] + sum(t for _, t in contra), 2))
        avisos.append("Pago(s) en negativo (%s) descontados del pago %s" % (
            ", ".join("%s %s" % (c, plata(t)) for c, t in contra), pagos[i][0]))
    if pagos and abs(sum(t for _, t in pagos) - bruto) > 0.011:
        avisos.append("Los pagos (%s) no dan el total (%s)" % (plata(sum(t for _, t in pagos)), plata(bruto)))
    fp_cfg = OrderedDict(TRAMA_FP_EC)
    for k, v in (cfg.get("FormasPagoEC") or {}).items():     # la config del hotel manda: {"19": "TARJETA_..."}
        fp_cfg[str(k)] = (v, OrderedDict()) if isinstance(v, str) else (v[0], OrderedDict(v[1]))
    fp_campos = []                                       # Campo id = posicion del TrxCode en TrxInfo (visto: 7 y 8)
    for i, (c, t) in enumerate(trx.items(), 1):
        fc = [p for p in posts if str(p.get("TrxCode")) == c and p.get("TrxType") == "FC"]
        if fc:
            fp_campos.append((i, "FP" + t.get("Description", ""), _fn(sum(num(p.get("GuestAccountCredit")) for p in fc))))

    # ---- cliente
    tipo_rx, num_id, masc = identificacion_rx(js)
    tipo_id = tipo_id or tipo_rx
    if numero_id:
        num_id = numero_id
    elif not num_id:
        avisos.append("El RX trae el documento del cliente %s: hay que digitarlo" % ("enmascarado" if masc else "vacio"))
    if not tipo_id:
        avisos.append("El RX no trae el tipo de identificacion SRI del cliente (04 RUC, 05 cedula, 06 pasaporte, 07 final)")
    addr = pi.get("Address") or {}
    gi = ri.get("GuestInfo") or {}

    # ---- emisor
    estab = cfg.get("Establecimiento") or _udf(js, "FLIP_PROPERTY_ID")
    punto = (js.get("FiscalTerminalInfo") or {}).get("TerminalID") or di.get("TerminalId") or ""
    if not estab:
        avisos.append("Sin establecimiento: ni la config ni el UDF FLIP_PROPERTY_ID lo traen")
    ruc = re.sub(r"\D", "", str(cfg.get("RucEmisor") or di.get("PropertyTaxNumber") or ""))
    if len(ruc) != 13:
        avisos.append("El RUC del emisor (%s) no tiene 13 digitos" % (ruc or "vacio"))
    razon = cfg.get("RazonSocialEmisor")
    if not razon:
        razon = hi.get("LegalOwner", "")
        avisos.append("Sin config de %s: RazonSocialEmisor queda '%s' y en mySatcom es como 'Pais=Ecuador;Nemonico=...;"
                      "Id=...;Identificacion=%s;Razon social'. Carga la config desde una trama autorizada" % (hotel, razon, ruc))

    f = fecha or hi.get("PropertyDateTime") or fh.get("LocalBillGenerationDate") or di.get("BusinessDateTime") or ""
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d:\d\d:\d\d)", f)
    f_dmy = "%s/%s/%s %s" % (m.group(3), m.group(2), m.group(1), m.group(4)) if m else f
    m = re.fullmatch(r"\s*(\d{3})-?(\d{3})-?(\d{1,9})\s*", str(consecutivo or ""))
    if m and len(re.sub(r"\D", "", str(consecutivo))) > 9:      # nuevo v1.17: se pego el numero completo 002-001-000183188
        if (m.group(1), m.group(2)) != (str(estab).zfill(3), str(punto).zfill(3)):
            avisos.append("El numero %s es del establecimiento %s punto %s y el RX es %s-%s: revisa que sea de este folio"
                          % (consecutivo, m.group(1), m.group(2), estab or "?", punto or "?"))
        consecutivo = m.group(3)
    if not consecutivo:
        avisos.append("Sin secuencial: NumeroDocumento queda vacio")
    elif not str(consecutivo).isdigit() or len(str(consecutivo)) > 9:
        avisos.append("El secuencial %s no es un numero de hasta 9 digitos (SRI)" % consecutivo)

    X = []
    w = X.append

    def campo(i, d, v):
        w('    <Campo id="%s">\n      <Descripcion>%s</Descripcion>\n      <Valor>%s</Valor>\n    </Campo>' % (i, _esc(d), _esc(v)))

    def nils(s):
        return "\n".join(s + '<%s xsi:nil="true" />' % t for t in ("UnidadMedida", "FechaPago", "ValorImpuestoRenta",
                                                                   "AnioEjercicioFiscal"))

    w('<?xml version="1.0" encoding="utf-8"?>')
    w('<Requerimiento xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
      'xmlns:xsd="http://www.w3.org/2001/XMLSchema" id="1">')
    w("  <InformacionAdicional>")
    info = [("BILL NO", fh.get("BillNo") or di.get("BillNo")),
            ("CAJERO", (js.get("FiscalFolioUserInfo") or {}).get("AppUser") or fh.get("CashierNumber")),
            ("EMAIL", pi.get("Email")), ("FOLIO", fh.get("FolioNo")),
            ("HUESPED", ("%s %s" % (gi.get("FirstName") or pi.get("FirstName") or "",
                                    gi.get("LastName") or pi.get("LastName") or "")).strip()),
            ("IMPRESION", cfg.get("Impresion", "False"))]          # SUPUESTO: fijo en la muestra
    if ri:
        info += [("LLEGADA", ri.get("ArrivalDate")), ("RESERVA", ri.get("ConfirmationNo")), ("ROOM", ri.get("RoomNumber")),
                 ("SALIDA", ri.get("DepartureDate")), ("TARIFA", _fn(num(ri.get("RoomRate"))))]
    for d, v in sorted(info):
        if v not in (None, ""):
            campo(1, d, v)
    for i, d, v in fp_campos:
        campo(i, d, v)
    w("  </InformacionAdicional>")
    w("  <Codigo>%s</Codigo>" % codigo)
    w("  <CodigoControl>%s</CodigoControl>" % _esc(di.get("FiscalFolioId")))
    w("  <Descripcion>%s</Descripcion>" % desc_doc)
    w("  <NumeroDocumento>%s</NumeroDocumento>" % _esc(str(consecutivo or "").lstrip("0")))
    w("  <FechaEmision>%s</FechaEmision>" % f_dmy)
    w("  <TasaCambioPrincipal>1</TasaCambioPrincipal>\n  <TasaCambioAlternativa>0</TasaCambioAlternativa>")
    w("  <ValorMinimoPrincipal>0</ValorMinimoPrincipal>\n  <ValorMinimoAlternativo>0</ValorMinimoAlternativo>")
    w("  <CondicionVenta>0</CondicionVenta>\n  <CodigoReferencia />")
    w("  <TotalSinImpuestos>%s</TotalSinImpuestos>\n  <TotalConImpuestos>%s</TotalConImpuestos>" % (_fn(base_total), _fn(bruto)))
    w('  <ResumenComprobante>\n    <MontoTotalSujetoIva xsi:nil="true" />')
    w("    <CodigoMoneda>%s</CodigoMoneda>\n    <TipoCambio>1</TipoCambio>\n    <TotalDescuentos>0</TotalDescuentos>" % _esc(moneda))
    w('    <TotalImpuesto>%s</TotalImpuesto>\n    <TotalImpAsumEmisorFabrica xsi:nil="true" />' % _f2(iva + propina))
    w('    <TotalComprobante>%s</TotalComprobante>\n    <TotalMercNoSujeta xsi:nil="true" />' % _fn(bruto))
    w('    <TotalServNoSujeto xsi:nil="true" />\n  </ResumenComprobante>')
    w("  <Retencion />\n  <DetallesProceso />")
    w('  <CodigoPagoLocalizacionExtranjera xsi:nil="true" />\n  <CodigoTipoRegimenFiscalExterior xsi:nil="true" />')
    w('  <CodigoPaisEfectuaPago xsi:nil="true" />\n  <AplicaConvenioDobleTributacion>false</AplicaConvenioDobleTributacion>')
    w("  <EsPagoExteriorSujetoRetencionNormaLegal>false</EsPagoExteriorSujetoRetencionNormaLegal>")
    w("  <Impuestos>")
    for (cod, pct), r in resumen.items():
        w("    <Impuesto>\n      <CodigoImpuesto>%s</CodigoImpuesto>\n      <CodigoPorcentaje>%s</CodigoPorcentaje>" % (cod, pct))
        w("      <Porcentaje>%.2f</Porcentaje>\n      <BaseImponible>%s</BaseImponible>\n      <Valor>%s</Valor>" % (
            r["tasa"], _f2(r["base"]), _f2(r["valor"])))
        w(nils("      ") + "\n      <Exonerado>false</Exonerado>\n    </Impuesto>")
    w("  </Impuestos>")
    w("  <ValidarFP>true</ValidarFP>\n  <Pagos>")
    for cod, total in pagos:
        fp, otros = fp_cfg.get(cod, (None, {}))
        if not fp:
            fp = TRAMA_FP_EC_SUPUESTO.get(cod)
            avisos.append("Forma de pago SRI %s: %s. Revisa con una trama real o ponla en FormasPagoEC de la config" % (
                cod, "nombre supuesto %s" % fp if fp else "sin equivalencia, queda sin FormaPagoEcuador"))
        w("    <Pago>")
        if fp:
            w("      <FormaPagoEcuador>%s</FormaPagoEcuador>" % _esc(fp))
        for k, v in otros.items():
            w("      <%s>%s</%s>" % (k, _esc(v), k))
        w("      <CodigoFormaPago>%s</CodigoFormaPago>\n      <Total>%s</Total>" % (_esc(cod), _f2(total)))
        w("      <Plazo>0</Plazo>\n      <UnidadTiempo>Dias</UnidadTiempo>\n    </Pago>")
    w("  </Pagos>")
    w("  <NoProcesable>false</NoProcesable>\n  <ImprimeComprobante>false</ImprimeComprobante>")
    w("  <Propina>%s</Propina>\n  <Pais>%s</Pais>" % (_fn(propina), _esc(di.get("CountryName") or "Ecuador")))
    w("  <IdRequerimiento>%s</IdRequerimiento>\n  <IdReqAsociado>0</IdReqAsociado>" % _esc(id_requerimiento or 0))
    w("  <ReprocesoManual>false</ReprocesoManual>\n  <CodigoEmisor>0</CodigoEmisor>")
    w("  <RucEmisor>%s</RucEmisor>\n  <RazonSocialEmisor>%s</RazonSocialEmisor>" % (ruc, _esc(razon)))
    w("  <Establecimiento>%s</Establecimiento>\n  <Punto>%s</Punto>" % (_esc(estab), _esc(punto)))
    w("  <Moneda>%s</Moneda>\n  <Version />\n  <TotalTributos>0</TotalTributos>" % _esc(moneda))
    w('  <Cliente id="%s">' % _esc(pi.get("NameId")))
    w("    <RazonSocial>%s</RazonSocial>" % _esc(("%s %s" % (pi.get("FirstName") or "", pi.get("LastName") or "")).strip()))
    w("    <Direccion>%s</Direccion>" % _esc(addr.get("Address1") or "   "))     # SUPUESTO: 3 espacios sin direccion
    w("    <TipoIdentificacion>%s</TipoIdentificacion>" % _esc(tipo_id))
    w("    <NumeroIdentificacion>%s</NumeroIdentificacion>" % _esc(num_id))
    w("    <TipoCliente>%s</TipoCliente>" % _esc(pi.get("NameType")))
    w("    <CodigoPais>%s</CodigoPais>\n    <Ubicacion />" % _esc(addr.get("IsoCode") or addr.get("Country")))
    w("    <email>%s</email>" % _esc(pi.get("Email")))
    w('    <NombreComercial xsi:nil="true" />\n    <NumeroContribuyenteEspecial xsi:nil="true" />')
    w('    <ContabilidadObligada xsi:nil="true" />\n    <CodigoTipoSujetoRetenido xsi:nil="true" />')
    w("    <EsParteRelacionalConEmisor>false</EsParteRelacionalConEmisor>\n  </Cliente>")
    w("  <Transporte />\n  <TipoEnvio />")
    if es_nc:                                            # SUPUESTO: sin muestra de NC de Ecuador
        asoc = fh.get("AssociatedBillFiscalBillNo")
        if not asoc:
            avisos.append("La nota de credito no trae la factura que modifica (AssociatedBillFiscalBillNo)")
        w('  <DocumentosAsociados>\n    <Documento id="1">\n      <Codigo>01</Codigo>')
        w("      <NumeroDocumento>%s</NumeroDocumento>" % _esc(asoc))
        w("      <FechaEmision>%s</FechaEmision>\n    </Documento>\n  </DocumentosAsociados>" % _esc(
            fh.get("AssociatedBillFiscalBillGenerationDate")))
    w("  <Detalles>")
    for i, l in enumerate(lineas, 1):
        w('    <Detalle id="%d">\n      <Cantidad>1</Cantidad>\n      <Descuento>0.00</Descuento>' % i)
        w("      <SubTotal>%s</SubTotal>\n      <Total>%s</Total>" % (_f2(l["base"]), _f2(l["base"])))
        w("      <Tipo>Servicio</Tipo>\n      <Exonerar>false</Exonerar>")
        w('      <Producto id="%d">\n        <TipoProducto />\n        <Codigo>%s</Codigo>' % (i, _esc(l["codigo"])))
        w("        <Descripcion>%s</Descripcion>\n        <UnidadMedida>Os</UnidadMedida>" % _esc(l["desc"]))
        w("        <ValorUnitario>%s</ValorUnitario>\n        <CineCenter>false</CineCenter>\n      </Producto>" % _f2(l["base"]))
        w("      <Descripcion>%s</Descripcion>\n      <Impuestos>\n        <Impuesto>" % _esc(l["desc"]))
        w("          <Identidad>%d</Identidad>\n          <CodigoImpuesto>%s</CodigoImpuesto>\n          <Impuesto />" % (i, l["cod"]))
        w("          <CodigoPorcentaje>%s</CodigoPorcentaje>\n          <Porcentaje>%.2f</Porcentaje>" % (l["pct"], l["tasa"]))
        w("          <BaseImponible>%s</BaseImponible>\n          <Valor>%s</Valor>" % (_fn(l["base"]), _f2(l["valor"])))
        w(nils("          ") + "\n          <Exonerado>false</Exonerado>\n        </Impuesto>\n      </Impuestos>\n    </Detalle>")
    w("  </Detalles>")
    w('  <DetalleExportacion />\n  <Canal xsi:nil="true" />')
    w("  <TotalIsc>0</TotalIsc>\n  <TotalIgv>0</TotalIgv>\n  <Gravadas>0</Gravadas>\n  <TotalDetraccion>0</TotalDetraccion>")
    w('  <Procesar>true</Procesar>\n  <Actividad />\n  <ResolucionFiscal xsi:nil="true" />\n</Requerimiento>')
    return "\n".join(X) + "\n", avisos


TRAMA_MODULOS = OrderedDict([
    ("CO", ("Colombia", _trama_co)),
    ("EC", ("Ecuador", _trama_ec)),                     # nuevo v1.17
])


def trama_satcom(js, numero_id=None, consecutivo=None, fecha=None, tipo_id=None, id_requerimiento=None):
    """Arma la trama Satcom con el modulo del pais del RX. Devuelve (xml, avisos)."""
    di = js.get("DocumentInfo", {})
    cc = str(di.get("CountryCode") or "CO").upper()
    nombre, fn = TRAMA_MODULOS.get(cc, (None, _trama_co))
    kw = dict(numero_id=numero_id, consecutivo=consecutivo, fecha=fecha, tipo_id=tipo_id)
    if id_requerimiento:
        kw["id_requerimiento"] = id_requerimiento
    xml, avisos = fn(js, **kw)
    if nombre is None:
        avisos.insert(0, "No hay modulo de trama para %s: se armo con el de Colombia y no va a cuadrar"
                      % (di.get("CountryName") or cc))
    return xml, avisos


# ---- config de un hotel a partir de una trama autorizada --------------------
TRAMA_SATCOM_SALIDA = {"Cufe", "EstadoComprobante", "ClaveAcceso", "InformacionCUFE", "NumeroAutorizacion",
                       "FechaAutorizacion", "FechaIN", "IdRequerimiento", "IdReqAsociado", "IdExterno",
                       "ValorFirmaElectronica", "IdCliente"}
TRAMA_TIPO_DE_CODIGO = {v[0]: k for k, v in TRAMA_DOC.items()}
TIPOS_ID_PAIS = {"CO": "13 CC, 22 CE, 31 NIT, 41 Pasaporte:",                       # nuevo v1.17
                 "EC": "04 RUC, 05 Cedula, 06 Pasaporte, 07 Consumidor final, 08 Id del exterior:"}
TRAMA_TIPO_DE_CODIGO.update({v[0]: k for k, v in TRAMA_DOC_EC.items() if v[0] not in TRAMA_TIPO_DE_CODIGO})  # nuevo v1.17


def leer_trama(ruta):
    """Lee un Comprobante/InComprobante de Satcom. Devuelve (texto, raiz ElementTree)."""
    import xml.etree.ElementTree as ET
    texto = leer_texto(ruta)
    try:
        raiz = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", texto.lstrip("\ufeff")))
    except ET.ParseError as ex:
        raise ValueError("%s no es una trama XML valida (%s)" % (os.path.basename(ruta), ex))
    if raiz.tag != "Requerimiento":
        raise ValueError("%s no es una trama de Satcom: la raiz es <%s>, no <Requerimiento>" % (
            os.path.basename(ruta), raiz.tag))
    return texto, raiz


def _pais(v):
    return re.sub(r"[^a-z]", "", str(v or "").lower())


def paises_trama():
    """Nombres de los paises con modulo de trama (como los escribe Satcom en <Pais>)."""
    return [n for n, _ in TRAMA_MODULOS.values()]


def origen_trama_valido(raiz):
    """La config solo sale de tramas de Opera/FLIP de un pais con modulo. Si no, ValueError con el motivo."""
    canal = (raiz.findtext("Canal") or "").strip()
    pais = (raiz.findtext("Pais") or "").strip()
    pos = {(c.findtext("Descripcion") or "").strip().upper() for c in raiz.findall("InformacionAdicional/Campo")}
    if canal == "Servicios" or {"CHECKNUMBER", "RVC"} & pos:
        raise ValueError("Esta trama viene de Simphony (POS: canal %s, CHECKNUMBER/RVC), no de Opera/FLIP. "
                         "No sirve para configurar el convertidor del RX." % (canal or "?"))
    if pais and _pais(pais) not in {_pais(n) for n in paises_trama()}:
        raise ValueError("Trama de %s: por ahora el convertidor solo esta validado para %s. "
                         "Para agregar %s se necesitan 2 o 3 tramas de Opera con el log que tenga sus RX."
                         % (pais, ", ".join(paises_trama()), pais))


def config_desde_trama(raiz):
    """(tipo_doc, bloque de config, folio) sacados de la trama."""
    g = lambda tag: (raiz.findtext(tag) or "").strip()
    tipo = TRAMA_TIPO_DE_CODIGO.get(g("Codigo"), "FACTURA")
    cfg = {k: g(k) for k in ("CodigoEmisor", "RazonSocialEmisor", "Establecimiento", "RucEmisor") if g(k)}
    if g("Punto"):
        cfg["Punto"] = g("Punto")                        # v1.25: distingue puntos/hoteles con el mismo NIT (BHA = BGF, BIH = CMF)
    cfg["DocAmts"] = any((c.findtext("Descripcion") or "").strip().upper() == "DOC-AMTS"
                         for c in raiz.findall("InformacionAdicional/Campo"))
    fps = {(p.findtext("CodigoFormaPago") or "").strip(): (p.findtext("FormaPagoColombia") or "").strip()
           for p in raiz.findall("Pagos/Pago")}
    fps = {k: v for k, v in fps.items() if k and v}
    if fps:
        cfg["FormasPago"] = fps
    rf = raiz.find("ResolucionFiscal")
    if rf is not None:
        cfg["Resoluciones"] = {tipo: OrderedDict((h.tag, (h.text or "").strip()) for h in rf)}
    if tipo == "NCREDITO":
        d = raiz.find("DocumentosAsociados/Documento")
        if d is not None:
            ref = {"CodigoReferencia": (d.findtext("CodigoReferencia") or "").strip(),
                   "CodigoReferenciaCR": (d.findtext("CodigoReferenciaCR") or "").strip(),
                   "Motivo": (d.findtext("Motivos/Motivo/Valor") or "").strip(),
                   "MotivoDescripcion": (d.findtext("Motivos/Motivo/Descripcion") or "").strip()}
            cfg["ReferenciaNC"] = {k: v for k, v in ref.items() if v}
    folio = ""
    for c in raiz.findall("InformacionAdicional/Campo"):
        if (c.findtext("Descripcion") or "").strip().upper() == "FOLIO":
            folio = (c.findtext("Valor") or "").strip()
    return tipo, cfg, folio


def guardar_config_hotel(hotel, bloque):
    """Mezcla el bloque en trama_config.json (las resoluciones se suman por tipo). Devuelve la ruta."""
    ruta = ruta_trama_config()
    todo = OrderedDict()
    if os.path.isfile(ruta):
        try:
            todo = json.load(open(ruta, encoding="utf-8-sig"), object_pairs_hook=OrderedDict)
            if not isinstance(todo, dict):
                raise ValueError("no es un objeto JSON")
        except ValueError:                              # config danada: se aparta y se empieza de nuevo
            os.replace(ruta, ruta + ".danado")
            todo = OrderedDict()
    actual = todo.setdefault(hotel, OrderedDict())
    for k, v in bloque.items():
        if k in ("Resoluciones", "FormasPago", "GruposExtra"):     # se suman, no se pisan
            actual.setdefault(k, OrderedDict()).update(v)
        else:
            actual[k] = v
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(todo, f, ensure_ascii=False, indent=2)
    return ruta


def _lineas_trama(texto):
    out = []
    for l in texto.replace("\r", "").split("\n"):
        m = re.match(r"\s*<(\w+)[ >/]", l)
        if not l.strip() or l.lstrip().startswith("<?xml") or (m and m.group(1) in TRAMA_SATCOM_SALIDA):
            continue
        out.append(re.sub(r"(<FechaEmision(?:FormatoPais)?>)[^<]*", r"\1(hora)", l.rstrip()))
    return out


def comparar_con_trama(js, texto_real, raiz_real):
    """Genera la trama desde el RX con los datos de la real y devuelve las diferencias (lista de lineas)."""
    import difflib
    g = lambda tag: (raiz_real.findtext(tag) or "").strip()
    num_doc, prefijo = g("NumeroDocumento"), (raiz_real.findtext("ResolucionFiscal/Prefijo") or g("Punto") or "").strip()
    cons = num_doc[len(prefijo):] if prefijo and num_doc.startswith(prefijo) else num_doc
    gen, _ = trama_satcom(js, numero_id=g("Cliente/NumeroIdentificacion"), tipo_id=g("Cliente/TipoIdentificacion"),
                          consecutivo=cons)
    if _pais(g("Pais")) == "ecuador" and (g("ClaveAcceso") or g("EstadoComprobante")):
        texto_real, gen = _salida_ec(texto_real), _salida_ec(gen)     # nuevo v1.17: Comprobante ya procesado
    return [x for x in difflib.unified_diff(_lineas_trama(texto_real), _lineas_trama(gen), "real", "generada", n=0, lineterm="")
            if not x.startswith(("---", "+++", "@@"))]


# nuevo v1.17: lo que mySatcom agrega o reformatea al procesar un comprobante de Ecuador (Comprobante_*.xml vs
# InComprobante_*.txt). Se quita de los dos lados para comparar solo lo que sale del RX.
_EC_SALIDA = ("FechaEmisionPais", "FechaEmisionFormatoPais", "CodigoEmisor", "Ambiente", "Version", "Canal", "Direccion")


def _salida_ec(texto):
    texto = re.sub(r"\s*<Campo>\s*<Descripcion>RUC Proveedor</Descripcion>\s*<Valor>[^<]*</Valor>\s*</Campo>", "", texto)
    texto = re.sub(r'(<Requerimiento [^>]*?) id="\d+"', r"\1", texto)
    texto = re.sub(r"(<NumeroDocumento>)0+(\d)", r"\1\2", texto)
    texto = re.sub(r"(<(TotalSinImpuestos|TotalConImpuestos|TotalComprobante)>)([\d.]+)",
                   lambda m: m.group(1) + _fn(m.group(3)), texto)
    out = []
    for l in texto.replace("\r", "").split("\n"):
        m = re.match(r"\s*<(\w+)[ >/]", l)
        if (m and m.group(1) in _EC_SALIDA) or l.strip() == "<InformacionAdicional />":
            continue
        out.append(l)
    return "\n".join(out)


def hotel_por_punto(raiz):
    """v1.25: el hotel de la trama segun el Punto con que se guardo su config (dos hoteles pueden compartir NIT).
    Devuelve el HotelCode o '' si el Punto no es de ningun hotel (o es de mas de uno)."""
    punto = (raiz.findtext("Punto") or "").strip().upper()
    if not punto:
        return ""
    todos = dict(TRAMA_CONFIG)
    ruta = ruta_trama_config()
    if os.path.isfile(ruta):
        try:
            todos.update(json.load(open(ruta, encoding="utf-8-sig")))
        except (ValueError, OSError, AttributeError):
            pass
    hallados = [h for h, c in todos.items() if isinstance(c, dict) and str(c.get("Punto") or "").strip().upper() == punto]
    return hallados[0] if len(hallados) == 1 else ""


def buscar_tx_de_trama(raiz, txs, hotel=None):
    """El folio del log que corresponde a la trama: por CodigoControl (FiscalFolioId) y si no, por FOLIO/BILLNO.
    v1.25: con hotel, solo entre los folios de ese hotel (BillNo y FolioNo se repiten entre hoteles)."""
    ctrl = (raiz.findtext("CodigoControl") or "").strip()
    nums = {(c.findtext("Valor") or "").strip() for c in raiz.findall("InformacionAdicional/Campo")
            if re.sub(r"\W", "", (c.findtext("Descripcion") or "").upper()) in ("FOLIO", "BILLNO")} - {""}
    con_rx = [x for x in (txs or []) if x["json"] is not None and (not hotel or x["hotel"] == hotel)]
    return (next((x for x in con_rx if ctrl and x["fiscalid"] == ctrl), None)
            or next((x for x in con_rx if x["bill"] in nums or x["folio"] in nums), None))


def procesar_trama(ruta_trama, hotel=None, txs=None):
    """Guarda la config del hotel desde la trama y la valida si su folio esta en txs.
    Devuelve dict(hotel, tipo, folio, ruta, estado, difs, inf). estado: IGUAL / DIFERENTE / SIN_LOG / OTRO_HOTEL."""
    texto, raiz = leer_trama(ruta_trama)
    origen_trama_valido(raiz)
    tipo, bloque, folio = config_desde_trama(raiz)
    hotel = hotel or hotel_por_punto(raiz)               # v1.25: por el Punto de la trama si no lo dieron
    t = buscar_tx_de_trama(raiz, txs, hotel)
    folio = t["bill"] if t else (folio or (raiz.findtext("CodigoControl") or "?").strip())
    hotel = hotel or (t["hotel"] if t else "")
    if not hotel:
        raise ValueError("No se sabe de que hotel es la trama (su folio no esta en el log): indique el HotelCode de Opera.")
    ruta = guardar_config_hotel(hotel, bloque)
    r = dict(hotel=hotel, tipo=tipo, folio=folio, ruta=ruta, difs=[],
             inf=["%s: config de %s guardada (%s) en %s" % (hotel, tipo, ", ".join(bloque), ruta)])
    if t is None:
        r["estado"] = "SIN_LOG"
        r["inf"].append("El folio %s de la trama no esta en el log cargado: no se pudo validar." % folio)
    elif t["hotel"] != hotel:
        r["estado"] = "OTRO_HOTEL"
        r["inf"].append("OJO: el folio %s del log es del hotel %s, no de %s: no se valido." % (folio, t["hotel"], hotel))
    else:
        r["difs"] = comparar_con_trama(t["json"], texto, raiz)
        r["estado"] = "DIFERENTE" if r["difs"] else "IGUAL"
        if r["difs"]:
            r["inf"].append("Validacion contra el folio %s: %d linea(s) distinta(s):" % (folio, len(r["difs"])))
            r["inf"] += ["  " + x for x in r["difs"][:40]]
        else:
            r["inf"].append("Validacion contra el folio %s: la trama generada es igual a la real "
                            "(sin contar hora de emision ni datos de autorizacion)." % folio)
    return r


def crear_config_desde_trama(ruta_trama, hotel=None, txs=None):
    """Una sola trama. Devuelve (hotel, ruta, informe)."""
    r = procesar_trama(ruta_trama, hotel, txs)
    return r["hotel"], r["ruta"], r["inf"]


def archivos_de_tramas(rutas):
    out = []
    for r in rutas:
        r = r.strip().strip('"')
        if os.path.isdir(r):
            out += sorted(f for f in glob.glob(os.path.join(r, "*")) if re.search(r"\.(xml|txt)$", f, re.I))
        elif os.path.isfile(r):
            out.append(r)
        else:
            out += sorted(glob.glob(r))
    return list(OrderedDict.fromkeys(out))


def validar_tramas(rutas, hotel=None, txs=None):
    """Varias tramas o carpetas: config + validacion de cada una y resumen. Devuelve lineas de informe."""
    from collections import Counter
    archivos = archivos_de_tramas(rutas)
    if not archivos:
        return ["No se encontraron tramas (.xml / .txt) en: %s" % ", ".join(rutas)]
    filas, inf, por_tag = [], [], Counter()
    for f in archivos:
        nombre = os.path.basename(f)
        try:
            r = procesar_trama(f, hotel.get(f) if isinstance(hotel, dict) else hotel, txs)   # v1.25: hotel por trama
        except Exception as ex:                               # una trama mala no frena el lote
            filas.append((nombre, "?", "?", "RECHAZADA", str(ex)))
            continue
        nota = {"IGUAL": "igual a la real", "DIFERENTE": "%d linea(s) distinta(s)" % len(r["difs"]),
                "SIN_LOG": "folio no esta en el log", "OTRO_HOTEL": "el folio es de otro hotel"}[r["estado"]]
        filas.append((nombre, r["folio"], r["tipo"], r["estado"], nota))
        if r["difs"]:
            inf.append("--- %s (folio %s)" % (nombre, r["folio"]))
            inf += ["  " + x for x in r["difs"][:40]]
        for tag in {re.sub(r"^[-+]\s*<(\w+).*$", r"\1", x) for x in r["difs"]}:
            por_tag[tag] += 1
    resumen = ["TRAMAS: %d  |  iguales %d  |  con diferencias %d  |  sin validar %d  |  rechazadas %d" % (
        len(filas), sum(f[3] == "IGUAL" for f in filas), sum(f[3] == "DIFERENTE" for f in filas),
        sum(f[3] in ("SIN_LOG", "OTRO_HOTEL") for f in filas), sum(f[3] == "RECHAZADA" for f in filas)), ""]
    resumen += ["%-44s %-10s %-9s %s" % ("Trama", "Folio", "Tipo", "Resultado")]
    resumen += ["%-44s %-10s %-9s %s" % (n[:44], fo, ti, ("[OK] " if e == "IGUAL" else "[ERROR] " if e in ("DIFERENTE", "RECHAZADA")
                                                         else "[AVISO] ") + no) for n, fo, ti, e, no in filas]
    if por_tag:
        resumen += ["", "CAMPOS QUE MAS SE REPITEN EN LAS DIFERENCIAS (tramas afectadas)"]
        resumen += ["  %-36s %d" % (tag, n) for tag, n in por_tag.most_common(20)]
    if inf:
        resumen += ["", "DETALLE"] + inf
    return resumen


# ---- reproceso por lote (comprobantes que ya existen en mySatcom) -----------
def leer_plan(texto):
    """Lineas 'bill  numero  IdRequerimiento' (tab, coma, punto y coma, | o espacios; el IdRequerimiento es opcional).
    El bill puede ser BillNo, FiscalFolioId o FolioNo. El numero puede venir con prefijo (FE116984, 001-FE-01-116984).
    Devuelve (filas, errores). fila = dict(clave, consecutivo, id_req, linea)."""
    filas, errores = [], []
    for n, l in enumerate((texto or "").replace("\r", "").split("\n"), 1):
        l = l.strip()
        if not l or l.startswith("#"):
            continue
        partes = [p for p in re.split(r"[\t;,|]+|\s{1,}", l) if p]
        if re.search(r"[a-z]", partes[0], re.I) and not re.search(r"\d", partes[0]):
            continue                                     # encabezado (bill, numero, ...)
        id_req = next((p for p in partes[1:] if re.fullmatch(r"\d{15,19}", p)), "")   # cambio v1.17: 20 digitos = consecutivo CR
        resto = [p for p in partes[1:] if p != id_req]
        if len(partes) < 2 or not resto:
            errores.append("Linea %d: falta el numero de factura (%s)" % (n, l))
            continue
        # cambio 1.27: columnas opcionales despues del numero: cedula y tipo de documento; "-" en el numero = lo asigna Satcom
        if resto[0] in ("-", "--"):
            nums = [""]
        else:
            nums = re.findall(r"\d+", resto[0])
        if not nums:
            errores.append("Linea %d: el numero '%s' no tiene digitos" % (n, resto[0]))
            continue
        cons = (nums[-1].lstrip("0") or "0") if nums[-1] else ""
        ced = resto[1].strip() if len(resto) > 1 and resto[1] not in ("-", "--") else ""
        tipo, resto_n = "", resto[2:]
        if resto_n and (len(resto_n[0]) <= 2 or resto_n[0] in ("-", "--")):    # tipo de documento: codigo corto
            tipo = "" if resto_n[0] in ("-", "--") else resto_n[0].strip()
            resto_n = resto_n[1:]
        nombre = " ".join(resto_n).strip()                                     # el resto de la linea = nombre del cliente
        filas.append(dict(clave=partes[0].strip(), consecutivo=cons, id_req=id_req, linea=n, cedula=ced, tipo_id=tipo,
                          nombre=nombre))
    return filas, errores


def revisar_trama(xml):
    """Cuadre rapido de la trama generada: [(nivel, texto)]."""
    import xml.etree.ElementTree as ET
    r = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", xml))
    f = lambda p: num(r.findtext(p))
    base = sum(num(d.findtext("SubTotal")) for d in r.findall("Detalles/Detalle"))
    imp = sum(num(i.findtext("Valor")) for i in r.findall("Impuestos/Impuesto"))
    imp += f("Propina")                                  # nuevo v1.17: Ecuador lleva el 10% de servicio en <Propina>
    total, pagos = f("TotalConImpuestos"), sum(num(p.findtext("Total")) for p in r.findall("Pagos/Pago"))
    out = []
    if not r.findall("Detalles/Detalle"):
        out.append(("ERROR", "sin lineas de detalle"))
    if abs(base + imp - total) > 0.011:
        out.append(("ERROR", "base %s + impuestos %s = %s y el total es %s" % (plata(base), plata(imp), plata(base + imp), plata(total))))
    if abs(pagos - total) > 0.011:
        out.append(("ERROR" if abs(pagos - total) > 5 else "AVISO", "pagos %s y total %s" % (plata(pagos), plata(total))))
    if r.find("ResolucionFiscal") is None:
        out.append(("AVISO", "sin ResolucionFiscal"))
    return out


def generar_lote(txs, plan_texto, salida, guardar_rx=False):
    """Una trama por cada linea del plan, con su numero y su IdRequerimiento. Devuelve (lineas_informe, resultados)."""
    filas, errores = leer_plan(plan_texto)
    os.makedirs(salida, exist_ok=True)
    con_rx = [t for t in txs if t["json"] is not None]
    inf, res, usados = [], [], set()
    vistos = defaultdict(int)
    for fl in filas:
        vistos[fl["clave"]] += 1
    for fl in filas:
        k = fl["clave"]
        t = next((x for x in con_rx if k in (x["bill"], x["fiscalid"], x["folio"])), None)
        r = dict(fl, estado="", archivo="", avisos=[], bill="")
        if vistos[k] > 1:
            r.update(estado="ERROR", avisos=["el folio %s esta %d veces en la lista" % (k, vistos[k])])
        elif t is None:
            r.update(estado="ERROR", avisos=["no hay RX cargado para %s" % k])
        else:
            usados.add(id(t))
            xml, avisos = trama_satcom(t["json"], consecutivo=fl["consecutivo"] or None, id_requerimiento=fl["id_req"] or None,
                                       numero_id=fl.get("cedula") or None, tipo_id=fl.get("tipo_id") or None)   # cambio 1.27
            avisos = [a for a in avisos if not a.startswith("Sin consecutivo")]
            if fl.get("nombre"):                                                # cambio 1.27: nombre del cliente
                xml, n_cambios = re.subn(r"(<Cliente>.*?<RazonSocial>)[^<]*(</RazonSocial>)",
                                         lambda m: m.group(1) + _esc(fl["nombre"]) + m.group(2), xml, count=1, flags=re.S)
                if not n_cambios:
                    avisos.append("No se pudo poner el nombre del cliente (la trama no trae RazonSocial)")
            chequeo = revisar_trama(xml)
            malo = any(n_ == "ERROR" for n_, _ in chequeo)
            nombre = "%sTRAMA_%s_bill%s.xml" % ("REVISAR_" if malo else "", fl["consecutivo"] or "sinnumero", t["bill"])
            ruta = os.path.join(salida, nombre)
            with open(ruta, "w", encoding="utf-8", newline="\r\n") as fh:
                fh.write(xml)
            if guardar_rx:
                js2, cambios, _ = corregir_rx(t["json"])
                if cambios:
                    with open(os.path.join(salida, "RX_bill%s_corregido.json" % t["bill"]), "w", encoding="utf-8") as fh:
                        json.dump(js2, fh, ensure_ascii=False, indent=2)
            malos = [x for n_, x in chequeo if n_ == "ERROR"]
            r.update(estado="ERROR" if malos else ("AVISO" if avisos or chequeo else "OK"), archivo=nombre,
                     bill=t["bill"], avisos=["%s: %s" % c for c in chequeo] + avisos)
        res.append(r)
    sobran = [t for t in con_rx if id(t) not in usados]
    inf.append("REPROCESO EN LOTE: %d trama(s) | OK %d | con avisos %d | con error %d" % (
        len(res), sum(r["estado"] == "OK" for r in res), sum(r["estado"] == "AVISO" for r in res),
        sum(r["estado"] == "ERROR" for r in res)))
    inf.append("Carpeta: %s" % salida)
    inf.append("")
    inf.append("%-10s %-12s %-20s %s" % ("Folio", "Numero", "IdRequerimiento", "Resultado"))
    for r in res:
        inf.append("%-10s %-12s %-20s [%s] %s" % (r["clave"], r["consecutivo"], r["id_req"] or "-", r["estado"],
                                                 r["archivo"] or ""))
        inf += ["      - %s" % a for a in r["avisos"]]
    if errores:
        inf += ["", "LINEAS DE LA LISTA QUE NO SE ENTENDIERON"] + ["  " + e for e in errores]
    if filas and sobran:
        inf += ["", "RX CARGADOS QUE NO ESTAN EN LA LISTA (no se generaron)"]
        inf += ["  bill %s  folio fiscal %s" % (t["bill"], t["fiscalid"]) for t in sobran]
    return inf, res


def guardar_trama(t, salida, **kw):
    xml, avisos = trama_satcom(t["json"], **kw)
    ruta = os.path.join(salida, "TRAMA_%s.xml" % nombre_base(t))
    with open(ruta, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(xml)
    return ruta, avisos


# --------------------------------------------------------------------------
# Interfaz grafica (PySide6) - negro y dorado
# --------------------------------------------------------------------------
CAMPOS = OrderedDict([("Todos", ("bill", "folio", "fiscalid", "nombres")), ("BillNo", ("bill",)),
                      ("FolioNo", ("folio",)), ("FiscalFolioId", ("fiscalid",)), ("Nombre", ("nombres",))])  # v1.19

# v1.13: modo de inicio de la ventana (lo usa el dashboard de SatcomLa). Solo cambia el titulo,
# el texto de bienvenida y que boton queda de primero; las funciones son las mismas en los tres.
AUDITAR_SOLO_HASTA = 400                                 # v1.16: logs más grandes se auditan con el botón

MODOS = OrderedDict([
    ("rx", dict(titulo="Extractor de RX de FLIP", principal="guardar",
                sub="Saca el RX y el TX de un folio y revisa buckets de impuestos y totales.",
                vacio=("Abre un log del OFIS Adapter o un RX",
                       "Elige el archivo o arrástralo a esta ventana. En un log, busca el folio por BillNo, "
                       "FolioNo o FiscalFolioId. Un RX suelto se evalúa apenas lo abres."))),
    ("tramas", dict(titulo="Tramas Satcom", principal="trama",
                    sub="Arma la trama Satcom desde el RX y valida tramas autorizadas contra el log.",
                    vacio=("Abre el log del OFIS Adapter del hotel",
                           "Con el log cargado, elige un folio y pulsa Generar trama Satcom para armar el "
                           "Requerimiento desde su RX, o usa Crear config desde trama para cargar la config "
                           "del hotel y validar tramas autorizadas de mySatcom."))),
    ("auditoria", dict(titulo="Auditoría de logs", principal="auditar",
                       sub="Valida todos los folios del log de una vez y consolida los buckets de impuestos.",
                       vacio=("Abre uno o varios logs del OFIS Adapter",
                              "Apenas se cargan se validan todos los folios de una vez: buckets con mezcla "
                              "de impuestos, totales contra pagos y rechazos del facturador."))),
])

TEMA = dict(
    canvas="#000000", surface="#0D0C09", surface2="#17150F", line="#2F2A1A",
    ink="#F3ECD8", muted="#A39A82", accent="#D4AF37", accent_hover="#EBCB62",
    accent_soft="#2A220B", on_accent="#000000", dato="#E6D7A8",
    ok="#86C79A", ok_soft="#12241A", warn="#E8924A", warn_soft="#2E1B0C",
    bad="#EC6A61", bad_soft="#321412")

F_DISPLAY = ["Bahnschrift", "DIN Alternate", "Inter Display", "Inter", "Segoe UI"]
F_TEXTO = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Arial"]
F_MONO = ["Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Menlo"]

QSS = """
QWidget { color: @ink; font-family: @f_texto; font-size: 13px; }
QMainWindow, #raiz { background: @canvas; }
#panel, #panelInterior { background: @surface; }
#raya { background: @line; }
#titulo { font-family: @f_display; font-size: 23px; font-weight: 600; color: @accent; }
#seccion { font-family: @f_display; font-size: 15px; font-weight: 600; }
#suave { color: @muted; }
#bien { color: @ok; }
#mal { color: @bad; }
#alerta { color: @warn; }
#firma { color: @muted; font-size: 11px; }
#vacioTitulo { font-family: @f_display; font-size: 20px; font-weight: 600; }
#dato { font-family: @f_mono; font-size: 12px; color: @muted; }
QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 8px; padding: 7px 10px;
            selection-background-color: @accent; selection-color: @on_accent; }
QLineEdit:focus { border: 1px solid @accent; }
QLineEdit#buscar { font-family: @f_mono; font-size: 14px; padding: 8px 12px; }
QPushButton { border-radius: 8px; padding: 8px 14px; font-weight: 600; }
QPushButton#primario { background: @accent; color: @on_accent; border: 2px solid @accent;
                       padding: 10px 16px; font-size: 14px; }
QPushButton#primario:hover { background: @accent_hover; border-color: @accent_hover; }
QPushButton#primario:focus { border-color: @ink; }
QPushButton#primario:disabled { background: @surface2; border-color: @surface2; color: @muted; }
QPushButton#secundario { background: transparent; border: 1px solid @line; }
QPushButton#secundario:hover, QPushButton#secundario:focus { border-color: @accent; color: @accent; }
QPushButton#secundario:disabled { color: @muted; }
QPushButton#plano { background: transparent; border: 1px solid transparent; color: @accent; padding: 4px 6px; }
QPushButton#plano:hover { background: @accent_soft; }
QPushButton#plano:focus { border-color: @accent; }
QPushButton#plano:disabled { color: @muted; }
QPushButton#opcion { background: transparent; border: 1px solid @line; color: @muted; padding: 8px 12px;
                     font-weight: 500; }
QPushButton#opcion:hover, QPushButton#opcion:focus { border-color: @accent; }
QPushButton#opcion:checked { background: @accent_soft; border-color: @accent; color: @accent; font-weight: 600; }
QPushButton#vista { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
                    color: @muted; padding: 6px 2px; margin-right: 14px; font-weight: 500; }
QPushButton#vista:hover, QPushButton#vista:focus { color: @ink; }
QPushButton#vista:checked { color: @accent; border-bottom: 2px solid @accent; font-weight: 600; }
QTableWidget { background: @surface; border: 1px solid @line; border-radius: 10px;
               gridline-color: transparent; outline: none; }
QTableWidget::item { padding: 0 10px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @accent_soft; color: @ink; }
QHeaderView { background: transparent; }
QHeaderView::section { background: @surface; color: @muted; border: none;
                       border-bottom: 1px solid @line; padding: 9px 10px; font-weight: 600; }
QTableCornerButton::section { background: @surface; border: none; }
QTextBrowser, QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px;
                               selection-background-color: @accent; selection-color: @on_accent; }
QPlainTextEdit { font-family: @f_mono; font-size: 12px; color: @muted; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 3px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 3px; }
QScrollBar::handle { background: @line; border-radius: 3px; min-height: 30px; min-width: 30px; }
QScrollBar::handle:hover { background: @accent; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { height: 0; width: 0; background: transparent; }
QAbstractScrollArea::corner { background: transparent; }
QSplitter::handle { background: transparent; }
QToolTip { background: @accent; color: @on_accent; border: none; padding: 5px 8px; }
QMenu { background: @surface2; border: 1px solid @line; padding: 5px; }
QMenu::item { padding: 6px 22px 6px 12px; border-radius: 5px; }
QMenu::item:selected { background: @accent_soft; color: @accent; }
QMenu::separator { height: 1px; background: @line; margin: 4px 6px; }
QMessageBox { background: @surface; }
"""

# Tema compartido Midnight Gold: si satcom_theme.py esta junto a este archivo, manda sobre lo de arriba
try:                                                     # nuevo: tema compartido
    import satcom_theme as ST
    TEMA, F_DISPLAY, F_TEXTO, F_MONO = ST.TEMA, ST.F_DISPLAY, ST.F_TEXTO, ST.F_MONO
except ImportError:                                      # sin el tema: queda el negro y dorado de arriba
    ST = None


def capturar(fn, *a, **kw):
    """Ejecuta fn y devuelve como texto lo que imprimiria en consola."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*a, **kw)
    return buf.getvalue()


def gui(iniciales=None, tol=0.01, ejecutar=True, modo="rx"):
    """Abre la ventana. Con ejecutar=False devuelve (app, ventana) sin entrar al bucle.
    modo: rx, tramas o auditoria (ver MODOS)."""
    import html
    from PySide6.QtCore import QRectF, QRegularExpression, QSettings, QSize, Qt, QTimer, QUrl
    from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QFontMetricsF, QKeySequence, QPainter, QPainterPath,
                               QPen, QShortcut, QSyntaxHighlighter, QTextCharFormat)
    from PySide6.QtWidgets import (
        QAbstractButton, QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QFileDialog, QFrame,
        QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
        QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate,
        QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

    T = TEMA
    IZQ = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    CENTRO = Qt.AlignmentFlag.AlignCenter
    ROL_FILA, ROL_PASTILLA = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1
    A = ST if (ST and hasattr(ST, "animar")) else None          # v1.14: animación compartida (satcom_theme 1.1)

    def anim(dueno, clave, desde, hasta, ms, paso, rebote=False):
        """Anima si hay tema con animación; si no, salta directo al valor final."""
        if A:
            from PySide6.QtCore import QEasingCurve
            return A.animar(dueno, clave, desde, hasta, ms, paso,
                            QEasingCurve.Type.OutBack if rebote else QEasingCurve.Type.OutCubic)
        paso(float(hasta))

    def mezcla(a, b, f):
        f = min(max(f, 0.0), 1.0)
        a, b = QColor(a), QColor(b)
        return QColor.fromRgbF(*(a.getRgbF()[i] + (b.getRgbF()[i] - a.getRgbF()[i]) * f for i in range(4)))

    def fuente(familias, px, peso=QFont.Weight.Normal, espaciado=0.0):
        f = QFont()
        f.setFamilies(familias)
        f.setPixelSize(px)
        f.setWeight(peso)
        if espaciado:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, espaciado)
        return f

    def plural(n, uno, varios):
        return "%d %s" % (n, uno if n == 1 else varios)

    def respuesta(t):
        """(texto, color) de la respuesta del facturador."""
        if t.get("origen") == "rx":
            return "RX suelto", "accent"
        if t["estado"] == "SUCCESS":
            return "Aceptado", "ok"
        return ("Rechazado", "bad") if t["estado"] else ("Sin respuesta", "warn")

    def rechazado(t):
        return t.get("origen") != "rx" and t["estado"] != "SUCCESS"

    def validacion(t):
        if t["json"] is None:
            return "Sin RX", "warn"
        e, a = conteo(t["_res"])
        if e:
            return plural(e, "error", "errores"), "bad"
        return (plural(a, "aviso", "avisos"), "warn") if a else ("Correcta", "ok")

    class Ficha(QWidget):
        """El folio elegido, dibujado como un sello dorado."""

        def __init__(self):
            super().__init__()
            self.t = None
            self.golpe = 1.0
            self.setFixedHeight(116)

        def poner(self, t):
            otro = t is not None and t is not self.t
            self.t = t
            self.setAccessibleName("Folio seleccionado: %s" % (t["bill"] if t else "ninguno"))
            if otro:                                        # v1.14: el sello 'golpea' con el folio nuevo
                anim(self, "golpe", 0.0, 1.0, 420, self._golpe, rebote=True)
            self.update()

        def _golpe(self, v):
            self.golpe = v
            self.update()

        def paintEvent(self, _):
            t = self.t
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            tinta = QColor(T["accent"] if t else T["line"])
            p.translate(self.width() / 2, self.height() / 2)
            g = self.golpe
            if g < 1.0:
                p.scale(1.0 + 0.25 * (1.0 - g), 1.0 + 0.25 * (1.0 - g))
                p.setOpacity(max(0.0, min(1.0, 0.2 + g)))
            p.rotate(-2.5 - 6.0 * (1.0 - min(g, 1.0)))
            ancho = min(self.width() - 26, 268)
            caja = QRectF(-ancho / 2, -46, ancho, 92)
            p.setBrush(QColor(T["accent_soft"]) if t else Qt.BrushStyle.NoBrush)
            p.setPen(QPen(tinta, 2.4))
            p.drawRoundedRect(caja, 7, 7)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(tinta, 1))
            p.drawRoundedRect(caja.adjusted(5, 5, -5, -5), 4, 4)
            p.setPen(tinta if t else QColor(T["muted"]))
            p.setFont(fuente(F_DISPLAY, 11, QFont.Weight.DemiBold, 2.2))
            p.drawText(QRectF(caja.left(), caja.top() + 11, ancho, 16), CENTRO,
                       (t["tipo"] or "FOLIO") if t else "SIN FOLIO")
            p.setFont(fuente(F_DISPLAY, 33, QFont.Weight.Bold, 1.5))
            p.drawText(QRectF(caja.left(), caja.top() + 25, ancho, 42), CENTRO, (t["bill"] or "?") if t else "–")
            p.setFont(fuente(F_MONO, 11))
            p.drawText(QRectF(caja.left(), caja.bottom() - 27, ancho, 16), CENTRO,
                       ("FolioNo %s" % t["folio"]) if t else "Elige uno de la tabla")

    class Casilla(QCheckBox):
        """Casilla dibujada a mano para que siga la paleta."""

        def __init__(self, texto):
            super().__init__(texto)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setMinimumHeight(26)
            self.brillo = 0.0
            self.toggled.connect(lambda v: anim(self, "b", self.brillo, 1.0 if v else 0.0, 180, self._brillo))

        def _brillo(self, v):
            self.brillo = v
            self.update()

        def hitButton(self, pos):
            return self.rect().contains(pos)

        def sizeHint(self):
            return QSize(super().sizeHint().width() + 16, 26)

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            caja = QRectF(1, (self.height() - 18) / 2, 18, 18)
            b = self.brillo                                  # v1.14: 0 apagada, 1 marcada (animado)
            encima = self.hasFocus() or self.underMouse()
            p.setPen(QPen(mezcla(T["accent"] if encima else T["muted"], T["accent"], b), 1.5))
            p.setBrush(mezcla(T["surface"], T["accent"], b))
            p.drawRoundedRect(caja, 5, 5)
            if b > 0.01:
                p.save()
                p.translate(caja.center())
                p.scale(0.4 + 0.6 * b, 0.4 + 0.6 * b)
                p.translate(-caja.center())
                c = QColor(T["on_accent"])
                c.setAlphaF(min(1.0, b))
                p.setPen(QPen(c, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                palomita = QPainterPath()
                palomita.moveTo(caja.left() + 4.5, caja.center().y() + 0.5)
                palomita.lineTo(caja.left() + 7.8, caja.bottom() - 5)
                palomita.lineTo(caja.right() - 4.2, caja.top() + 5.5)
                p.drawPath(palomita)
                p.restore()
            p.setPen(QColor(T["ink"]))
            p.setFont(fuente(F_TEXTO, 13))
            p.drawText(self.rect().adjusted(28, 0, 0, 0), IZQ, self.text())

    class Filtro(QAbstractButton):
        """Conteo de un grupo de folios que a la vez filtra la tabla."""

        def __init__(self, etiqueta, color=None):
            super().__init__()
            self.etiqueta, self.color, self.numero = etiqueta, color, 0
            self.mostrado, self.realce = 0.0, 0.0
            self.setCheckable(True)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFixedHeight(66)
            self.setMinimumWidth(132)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.toggled.connect(lambda v: anim(self, "realce", self.realce, 1.0 if v else 0.0, 220, self._realce))

        def _realce(self, v):
            self.realce = v
            self.update()

        def _mostrar(self, v):
            self.mostrado = v
            self.update()

        def poner(self, n):
            self.numero = n
            self.setAccessibleName("%s: %d" % (self.etiqueta, n))
            anim(self, "n", self.mostrado, n, 700, self._mostrar)     # v1.14: el número sube contando

        def paintEvent(self, _):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            activo = self.isChecked()
            k = self.realce
            p.setBrush(mezcla(T["surface"], T["surface2"], k))
            resalta = self.hasFocus() or self.underMouse()
            p.setPen(QPen(mezcla(T["accent"] if resalta else T["line"], T["accent"], k), 1 + 0.6 * k))
            p.drawRoundedRect(r, 10, 10)
            if k > 0.01:                                     # raya dorada abajo cuando filtra
                p.setPen(Qt.PenStyle.NoPen)
                c = QColor(T["accent"])
                c.setAlphaF(k)
                p.setBrush(c)
                p.drawRoundedRect(QRectF(r.left() + 15, r.bottom() - 4, (r.width() - 30) * k, 2), 1, 1)
            tono = QColor(T[self.color]) if self.color else QColor(T["ink"])
            p.setPen(tono if self.numero else QColor(T["muted"]))
            p.setFont(fuente(F_DISPLAY, 27, QFont.Weight.DemiBold))
            p.drawText(r.adjusted(15, 6, 0, -22), IZQ, str(int(round(self.mostrado))))
            p.setPen(QColor(T["ink"] if activo else T["muted"]))
            p.setFont(fuente(F_TEXTO, 12, QFont.Weight.DemiBold if activo else QFont.Weight.Normal))
            p.drawText(r.adjusted(15, 40, -8, -6), IZQ, self.etiqueta)

        def enterEvent(self, e):
            self.update()

        def leaveEvent(self, e):
            self.update()

    class Pastilla(QStyledItemDelegate):
        """Dibuja la celda como una pastilla de color: el dato viene como 'texto|color'."""

        def paint(self, p, opcion, indice):
            o = QStyleOptionViewItem(opcion)
            self.initStyleOption(o, indice)
            o.text = ""
            o.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, o, p, o.widget)
            dato = indice.data(ROL_PASTILLA)
            if not dato:
                return
            texto, color = dato.split("|")
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setFont(fuente(F_TEXTO, 12, QFont.Weight.DemiBold))
            ancho = p.fontMetrics().horizontalAdvance(texto) + 22
            caja = QRectF(opcion.rect.left() + 10, opcion.rect.center().y() - 10.5, ancho, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(T[color + "_soft"]))
            p.drawRoundedRect(caja, 11, 11)
            p.setPen(QColor(T[color]))
            p.drawText(caja, CENTRO, texto)
            p.restore()

    class Resaltador(QSyntaxHighlighter):
        """Color para JSON y XML: las llaves y etiquetas van en dorado."""

        def __init__(self, documento, modo):
            super().__init__(documento)

            def tono(color):
                f = QTextCharFormat()
                f.setForeground(QColor(T[color]))
                return f

            if modo == "json":
                reglas = ((r"(?<=: )-?\d[\d.eE+-]*", "dato"), (r"\b(?:true|false|null)\b", "warn"),
                          (r'"(?:[^"\\]|\\.)*"', "ink"), (r'"(?:[^"\\]|\\.)*"(?=\s*:)', "accent"))
            else:
                reglas = ((r">[^<]+", "ink"), (r"</?[\w:.\-]+", "accent"), (r"[\w:.\-]+(?==\")", "dato"),
                          (r'"[^"]*"', "ink"), (r"/?>", "accent"))
            self.reglas = [(QRegularExpression(patron), tono(color)) for patron, color in reglas]

        def highlightBlock(self, texto):
            for patron, formato in self.reglas:
                it = patron.globalMatch(texto)
                while it.hasNext():
                    m = it.next()
                    ini, largo = m.capturedStart(), m.capturedLength()
                    if m.captured().startswith(">") and largo > 1:   # texto entre etiquetas
                        ini, largo = ini + 1, largo - 1
                    self.setFormat(ini, largo, formato)

    class Ventana(QMainWindow):
        COLUMNAS = ["Respuesta", "Validación", "Tipo", "BillNo", "FolioNo", "FiscalFolioId", "Fecha y hora",
                    "Número fiscal o motivo"]
        VISTAS = (("val", "Validación"), ("rx", "RX (JSON)"), ("tx", "TX (XML)"),
                  ("resp", "Respuesta"), ("aud", "Auditoría del log"))

        def __init__(self, modo="rx"):
            super().__init__()
            self.modo = modo if modo in MODOS else "rx"      # v1.13: modo de inicio
            self.m = MODOS[self.modo]
            self.cfg = ST.ajustes("SatcomLa", "FlipRX") if ST and hasattr(ST, "ajustes") else QSettings("SatcomLa", "FlipRX")   # cambio: modo portable
            self.txs, self.archivos, self.sel = [], [], None
            self.filtro_activo, self.campo = "todos", "Todos"
            self.textos = {}                      # texto plano de cada vista, para copiar

            self.setWindowTitle(("" if self.modo == "rx" else self.m["titulo"] + "  ·  ")      # v1.13
                                + "Extractor de RX de FLIP  v%s" % VERSION)
            self.resize(1280, 860)
            self.setMinimumSize(940, 600)                 # cabe en pantallas de 1024
            self.setAcceptDrops(True)

            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            fila = QHBoxLayout(raiz)
            fila.setContentsMargins(0, 0, 0, 0)
            fila.setSpacing(0)
            fila.addWidget(self._panel())
            raya = QFrame(objectName="raya")
            raya.setFixedWidth(1)
            fila.addWidget(raya)
            fila.addWidget(self._area(), 1)
            self.aviso = A.aviso(raiz, T) if A else None      # v1.14: avisos flotantes
            self._clave_det = None

            QShortcut(QKeySequence("Ctrl+O"), self, self.elegir_archivos)
            QShortcut(QKeySequence("Ctrl+F"), self, lambda: (self.buscar.setFocus(), self.buscar.selectAll()))
            QShortcut(QKeySequence("Ctrl+S"), self, self.guardar_folio)
            QShortcut(QKeySequence("F5"), self, self.recargar)

            self._vacio(*self.m["vacio"])                      # v1.13: texto segun el modo
            self.mostrar(None)

        # ── construcción ─────────────────────────────────────────────────

        def _panel(self):
            panel = QFrame(objectName="panel")
            panel.setFixedWidth(336)
            fuera = QVBoxLayout(panel)
            fuera.setContentsMargins(0, 0, 0, 0)
            fuera.setSpacing(0)

            dentro = QWidget(objectName="panelInterior")
            col = QVBoxLayout(dentro)
            col.setContentsMargins(22, 22, 22, 12)
            col.setSpacing(5)

            col.addWidget(QLabel("Log del OFIS Adapter o RX", objectName="seccion"))
            self.ed_log = QLineEdit(placeholderText="Pega la ruta del archivo o de la carpeta")
            self.ed_log.returnPressed.connect(lambda: self.cargar([self.ed_log.text()]))
            col.addWidget(self.ed_log)
            f = QHBoxLayout()
            f.setSpacing(6)
            b = QPushButton("Elegir archivo", objectName="secundario")
            b.setToolTip("Ctrl+O. Un log o un RX (.json); puedes elegir varios")
            b.clicked.connect(self.elegir_archivos)
            f.addWidget(b, 1)
            b = QPushButton("Elegir carpeta", objectName="secundario")
            b.setToolTip("Lee todos los logs y RX de la carpeta")
            b.clicked.connect(self.elegir_carpeta)
            f.addWidget(b, 1)
            col.addLayout(f)
            b = QPushButton("Buscar en la BD...", objectName="secundario")      # nuevo v1.20
            b.setToolTip("Busca el folio en sat_logging.log_tramas_flip con el mySatcom.config (solo lectura)")
            b.clicked.connect(self.buscar_en_bd)
            col.addWidget(b)
            b = QPushButton("Cargar tramas ofuscadas...", objectName="secundario")   # nuevo v1.21
            b.setToolTip("Un txt/csv exportado de SSMS de log_tramas_flip, o una trama Base64 pegada. "
                         "Se desofusca aquí, sin conectarse a la BD")
            b.clicked.connect(self.cargar_tramas)
            col.addWidget(b)
            b = QPushButton("Consulta SQL de tramas...", objectName="secundario")   # nuevo v1.28
            b.setToolTip("Pega una lista de comprobantes y arma el SQL (solo lectura) que trae las tramas desofuscadas")
            b.clicked.connect(self.consulta_sql_tramas)
            col.addWidget(b)

            col.addSpacing(16)
            col.addWidget(QLabel("Folio seleccionado", objectName="seccion"))
            self.ficha = Ficha()
            col.addWidget(self.ficha)
            self.nota_folio = QLabel("", objectName="suave", alignment=CENTRO)
            self.nota_folio.setWordWrap(True)
            col.addWidget(self.nota_folio)

            col.addSpacing(12)
            col.addWidget(QLabel("Qué se guarda", objectName="seccion"))
            self.c_rx = Casilla("RX, el JSON que recibe el facturador")
            self.c_tx = Casilla("TX, el XML que envía Opera")
            self.c_resp = Casilla("Respuesta del facturador")
            for clave, c, defecto in (("rx", self.c_rx, True), ("tx", self.c_tx, False), ("resp", self.c_resp, False)):
                c.setChecked(str(self.cfg.value("guardar_" + clave, defecto)).lower() in ("true", "1"))
                c.toggled.connect(lambda v, k=clave: (self.cfg.setValue("guardar_" + k, v), self._boton_guardar()))
                col.addWidget(c)

            col.addSpacing(16)
            col.addWidget(QLabel("Carpeta de salida", objectName="seccion"))
            self.ed_salida = QLineEdit(placeholderText="La misma carpeta del archivo")
            self.ed_salida.setToolTip("Si la dejas vacía, los archivos quedan junto al log o al RX que abriste")
            col.addWidget(self.ed_salida)
            f = QHBoxLayout()
            f.setSpacing(6)
            b = QPushButton("Cambiar carpeta", objectName="plano")
            b.clicked.connect(self.elegir_salida)
            f.addWidget(b)
            b = QPushButton("Abrirla", objectName="plano")
            b.clicked.connect(self.abrir_salida)
            f.addWidget(b)
            f.addStretch(1)
            col.addLayout(f)
            col.addStretch(1)

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(dentro)
            fuera.addWidget(scroll, 1)

            pie = QVBoxLayout()
            pie.setContentsMargins(22, 12, 22, 16)
            pie.setSpacing(8)
            self.b_guardar = QPushButton("Guardar", objectName="primario")
            self.b_guardar.setToolTip("Ctrl+S")
            self.b_guardar.clicked.connect(self.guardar_folio)
            self.b_trama = QPushButton("Generar trama Satcom", objectName="secundario")
            self.b_trama.setToolTip("Arma el <Requerimiento> de Satcom desde el RX del folio elegido")
            self.b_trama.clicked.connect(self.generar_trama)
            self.b_lote = QPushButton("Reproceso en lote...", objectName="secundario")
            self.b_lote.setToolTip("Comprobantes que ya existen en mySatcom: pega 'bill número IdRequerimiento' y "
                                   "sale una trama por folio, con su número y lista para reprocesar")
            self.b_lote.clicked.connect(self.reproceso_lote)
            self.b_config = QPushButton("Crear config desde trama", objectName="secundario")
            self.b_config.setToolTip("Elige una o varias tramas autorizadas de Satcom: llena trama_config.json y valida cada folio")
            self.b_config.clicked.connect(self.config_desde_trama)
            self.b_auditar = QPushButton("Auditar todo el log", objectName="secundario")
            self.b_auditar.setToolTip("Valida todos los folios y revisa los buckets de impuestos entre todos")
            self.b_auditar.clicked.connect(self.auditar)
            # v1.13: el boton principal del modo va de primero y en dorado
            orden = {"guardar": (self.b_guardar, self.b_trama, self.b_lote, self.b_config, self.b_auditar),
                     "trama": (self.b_trama, self.b_lote, self.b_config, self.b_guardar, self.b_auditar),
                     "auditar": (self.b_auditar, self.b_guardar, self.b_trama, self.b_lote, self.b_config)}[self.m["principal"]]
            orden[0].setObjectName("primario")
            for b in orden[1:]:
                b.setObjectName("secundario")
            for b in orden:
                pie.addWidget(b)
            pie.addSpacing(4)
            if A:                                            # v1.14: animación sí/no (vale para todos los módulos)
                pie.addWidget(A.boton_animacion(), 0, CENTRO)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma", alignment=CENTRO))
            fuera.addLayout(pie)
            return panel

        def _area(self):
            area = QWidget()
            col = QVBoxLayout(area)
            col.setContentsMargins(26, 20, 26, 14)
            col.setSpacing(14)

            titulos = QVBoxLayout()
            titulos.setSpacing(2)
            titulos.addWidget(QLabel(self.m["titulo"], objectName="titulo"))      # v1.13
            self.subtitulo = QLabel("", objectName="suave")
            titulos.addWidget(self.subtitulo)
            col.addLayout(titulos)

            self.pila = QStackedWidget()
            col.addWidget(self.pila, 1)

            # página 0: sin log
            vacio = QWidget()
            v = QVBoxLayout(vacio)
            v.addStretch(2)
            self.vacio_titulo = QLabel("", objectName="vacioTitulo", alignment=CENTRO)
            self.vacio_texto = QLabel("", objectName="suave", alignment=CENTRO)
            self.vacio_texto.setWordWrap(True)
            b = QPushButton("Elegir archivo", objectName="primario")
            b.clicked.connect(self.elegir_archivos)
            v.addWidget(self.vacio_titulo)
            v.addSpacing(4)
            v.addWidget(self.vacio_texto)
            v.addSpacing(14)
            v.addWidget(b, 0, CENTRO)
            v.addStretch(3)
            self.pila.addWidget(vacio)

            # página 1: log cargado
            lote = QWidget()
            l = QVBoxLayout(lote)
            l.setContentsMargins(0, 0, 0, 0)
            l.setSpacing(12)

            ff = QHBoxLayout()
            ff.setSpacing(10)
            self.filtros = OrderedDict()
            grupo = QButtonGroup(self)
            for clave, etiqueta, color in (("todos", "Folios cargados", None), ("ok", "Aceptados", "ok"),
                                           ("rech", "Rechazados o sin respuesta", "bad"),
                                           ("alerta", "Con alertas de validación", "warn")):
                fb = Filtro(etiqueta, color)
                fb.clicked.connect(lambda _=False, c=clave: self.filtrar(c))
                grupo.addButton(fb)
                self.filtros[clave] = fb
                ff.addWidget(fb)
            self.filtros["todos"].setChecked(True)
            l.addLayout(ff)

            hh = QHBoxLayout()
            hh.setSpacing(6)
            self.buscar = QLineEdit(objectName="buscar", placeholderText="Número o nombre a buscar")
            self.buscar.setClearButtonEnabled(True)
            self.buscar.textChanged.connect(lambda _: self.refrescar_filas())
            self.buscar.returnPressed.connect(lambda: self.tabla.setFocus())
            hh.addWidget(self.buscar, 1)
            hh.addSpacing(4)
            hh.addWidget(QLabel("Buscar en", objectName="suave"))
            self.g_campo = QButtonGroup(self)
            for nombre in CAMPOS:
                b = QPushButton(nombre, objectName="opcion")
                b.setCheckable(True)
                b.setChecked(nombre == self.campo)
                b.clicked.connect(lambda _=False, n=nombre: self.poner_campo(n))
                self.g_campo.addButton(b)
                hh.addWidget(b)
            l.addLayout(hh)

            self.tabla = QTableWidget(0, len(self.COLUMNAS))
            self.tabla.setHorizontalHeaderLabels(self.COLUMNAS)
            self.tabla.verticalHeader().setVisible(False)
            self.tabla.verticalHeader().setDefaultSectionSize(38)
            self.tabla.setShowGrid(False)
            self.tabla.setWordWrap(False)
            self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.tabla.setSortingEnabled(True)
            pastilla = Pastilla(self)
            self.tabla.setItemDelegateForColumn(0, pastilla)
            self.tabla.setItemDelegateForColumn(1, pastilla)
            self.tabla.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.tabla.customContextMenuRequested.connect(self.menu_fila)
            self.tabla.itemSelectionChanged.connect(self.al_seleccionar)
            self.tabla.itemDoubleClicked.connect(lambda _: self.guardar_folio())
            h = self.tabla.horizontalHeader()
            h.setDefaultAlignment(IZQ)
            h.setHighlightSections(False)
            for i, w in enumerate((122, 108, 92, 76, 86, 108, 128)):
                self.tabla.setColumnWidth(i, w)
            h.setStretchLastSection(True)
            h.setSortIndicator(6, Qt.SortOrder.AscendingOrder)      # como viene en el log
            self.tabla.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

            det = QWidget()
            d = QVBoxLayout(det)
            d.setContentsMargins(0, 0, 0, 0)
            d.setSpacing(6)
            dh = QHBoxLayout()
            dh.setSpacing(0)
            self.g_vista = QButtonGroup(self)
            self.b_vista = {}
            for i, (clave, nombre) in enumerate(self.VISTAS):
                b = QPushButton(nombre, objectName="vista")
                b.setCheckable(True)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, n=i: self.ver(n))
                self.g_vista.addButton(b)
                self.b_vista[clave] = b
                dh.addWidget(b)
            dh.addStretch(1)
            self.det_dato = QLabel("", objectName="dato")
            dh.addWidget(self.det_dato)
            dh.addSpacing(10)
            self.b_copiar = QPushButton("Copiar", objectName="plano")
            self.b_copiar.setToolTip("Copia al portapapeles lo que muestra esta pestaña")
            self.b_copiar.clicked.connect(self.copiar)
            dh.addWidget(self.b_copiar)
            # v1.24 (n33): el RX del folio en el visor JSON a pantalla completa, con búsqueda
            self.b_json_full = QPushButton("JSON a pantalla completa", objectName="plano")
            self.b_json_full.setToolTip("Abre el RX (JSON) del folio elegido a pantalla completa, con búsqueda (Ctrl+F)")
            self.b_json_full.clicked.connect(self.json_pantalla_completa)
            self.b_json_full.setEnabled(False)
            dh.addWidget(self.b_json_full)
            d.addLayout(dh)

            self.vistas = QStackedWidget()
            self.w = {}
            for clave, _ in self.VISTAS:
                if clave in ("val", "aud"):
                    w = QTextBrowser()
                    w.setOpenLinks(False)
                else:
                    w = QPlainTextEdit()
                    w.setReadOnly(True)
                    w.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
                    w.setFont(fuente(F_MONO, 12))
                    w.setTabStopDistance(4 * QFontMetricsF(w.font()).horizontalAdvance(" "))
                    Resaltador(w.document(), "xml" if clave == "tx" else "json")
                self.w[clave] = w
                self.vistas.addWidget(w)
            d.addWidget(self.vistas)
            self.b_vista["val"].setChecked(True)

            partidor = QSplitter(Qt.Orientation.Vertical)
            partidor.setHandleWidth(12)
            partidor.addWidget(self.tabla)
            partidor.addWidget(det)
            partidor.setStretchFactor(0, 2)
            partidor.setStretchFactor(1, 3)
            partidor.setSizes([300, 350])
            partidor.setChildrenCollapsible(False)
            l.addWidget(partidor, 1)
            self.pila.addWidget(lote)

            self.mensaje = QLabel("", objectName="suave")
            col.addWidget(self.mensaje)
            return area

        # ── carga del log ────────────────────────────────────────────────

        def elegir_archivos(self):
            inicio = str(self.cfg.value("carpeta_log", "") or "")
            rutas, _ = QFileDialog.getOpenFileNames(self, "Log del OFIS Adapter o RX", inicio,
                                                    "Logs, RX y tramas (*.log *.txt *.json *.csv *.tsv);;Todos los archivos (*)")
            if rutas:
                self.cargar(rutas)

        def elegir_carpeta(self):
            inicio = str(self.cfg.value("carpeta_log", "") or "")
            ruta = QFileDialog.getExistingDirectory(self, "Carpeta con logs o RX", inicio)
            if ruta:
                self.cargar([ruta])

        def dragEnterEvent(self, e):
            if e.mimeData().hasUrls():
                e.acceptProposedAction()

        def dropEvent(self, e):
            self.cargar([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])

        def recargar(self):
            if self.archivos:
                self.cargar(list(self.archivos))

        def buscar_en_bd(self):                              # nuevo v1.20
            from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QSpinBox
            d = QDialog(self)
            d.setWindowTitle("Buscar en la BD (solo lectura)")
            fl = QFormLayout(d)
            e_cfg = QLineEdit(str(self.cfg.value("config_bd", "") or "") or config_por_defecto())
            e_txt = QLineEdit(placeholderText="Número de comprobante, id externo, BillNo, FolioNo o parte del nombre")
            e_dias = QSpinBox()
            e_dias.setRange(0, 3650)
            e_dias.setValue(int(self.cfg.value("dias_bd", 30) or 30))
            e_dias.setSpecialValueText("Todo")
            fl.addRow("mySatcom.config", e_cfg)
            fl.addRow("Buscar", e_txt)
            fl.addRow("Días hacia atrás", e_dias)
            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            bb.button(QDialogButtonBox.StandardButton.Ok).setText("Buscar")
            bb.accepted.connect(d.accept)
            bb.rejected.connect(d.reject)
            fl.addRow(bb)
            e_txt.setFocus()
            if d.exec() != QDialog.DialogCode.Accepted or not e_txt.text().strip():
                return
            cfg, txt, dias = e_cfg.text().strip().strip('"'), e_txt.text().strip(), e_dias.value()
            self.cfg.setValue("config_bd", cfg)
            self.cfg.setValue("dias_bd", dias)
            self.decir("Buscando en la BD…", 0)
            QApplication.processEvents()
            try:
                conn = conexion_bd(cfg)
                numero = re.fullmatch(r"[\w\-]+", txt) and any(ch.isdigit() for ch in txt)
                txs = []
                if numero:
                    for campo in ("comprobante", "bill", "folio", "fiscalid"):
                        txs = leer_bd(conn, dias=dias, **{campo: txt})
                        if txs:
                            break
                if not txs:
                    txs = leer_bd(conn, nombre=txt, dias=dias)
                for t in txs:
                    evaluar(t, tol)
            except Exception as ex:
                self.decir("")
                QMessageBox.warning(self, "No se pudo leer la BD", str(ex))
                return
            self.decir("")
            if not txs:
                return QMessageBox.information(self, "Buscar en la BD",
                                               "No hay folios con «%s» en los últimos %s días." % (txt, dias or "todos los"))
            self.ed_log.setText("BD: %s" % txt)
            self._mostrar(txs, [], "BD (%s)" % txt)
            v = veredicto_bd(txs)                            # v1.22: cómo quedó el folio y qué hacer
            if v:
                self.subtitulo.setWordWrap(True)
                self.subtitulo.setText(self.subtitulo.text() + "\n" + v)

        def cargar_tramas(self):                             # nuevo v1.21
            from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout
            d = QDialog(self)
            d.setWindowTitle("Cargar tramas ofuscadas")
            d.resize(640, 360)
            v = QVBoxLayout(d)
            nota = QLabel("Pega una trama Base64 (columna trama de log_tramas_flip) o las filas copiadas de SSMS. "
                          "También puedes elegir un txt/csv exportado. No se conecta a ninguna BD.")
            nota.setWordWrap(True)
            v.addWidget(nota)
            caja = QPlainTextEdit()
            caja.setPlaceholderText("H4sIAAAAAAAA… o las filas con encabezado id, id_externo, numero_comprobante, fecha_in, estado, trama…")
            v.addWidget(caja, 1)
            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            bb.button(QDialogButtonBox.StandardButton.Ok).setText("Desofuscar")
            b_arch = bb.addButton("Elegir archivo txt/csv...", QDialogButtonBox.ButtonRole.ActionRole)
            elegido = []

            def elegir():
                inicio = str(self.cfg.value("carpeta_log", "") or "")
                ruta, _ = QFileDialog.getOpenFileName(d, "Exporte de log_tramas_flip", inicio,
                                                      "Texto o CSV (*.txt *.csv *.tsv);;Todos los archivos (*)")
                if ruta:
                    elegido.append(ruta)
                    d.accept()
            b_arch.clicked.connect(elegir)
            bb.accepted.connect(d.accept)
            bb.rejected.connect(d.reject)
            v.addWidget(bb)
            caja.setFocus()
            if d.exec() != QDialog.DialogCode.Accepted:
                return
            if elegido:
                return self.cargar(elegido)
            texto = caja.toPlainText().strip()
            if not texto:
                return
            try:
                txs = tramas_de_texto(texto, "trama pegada")
                for t in txs:
                    evaluar(t, tol)
            except Exception as ex:
                QMessageBox.warning(self, "No se pudo desofuscar", str(ex))
                return
            if not txs:
                return QMessageBox.information(self, "Cargar tramas ofuscadas",
                                               "No encontré ninguna trama que se pueda desofuscar "
                                               "(Base64 con GZip del JSON del RX).")
            self.ed_log.setText("Trama pegada")
            self._mostrar(txs, [], "Trama pegada" if len(txs) == 1 else "Tramas pegadas")

        def consulta_sql_tramas(self):                       # nuevo: generador de consulta de tramas
            import consulta_tramas
            from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout
            d = QDialog(self)
            d.setWindowTitle("Consulta SQL de tramas desofuscadas")
            d.resize(760, 560)
            v = QVBoxLayout(d)
            nota = QLabel("Pega los números de comprobante (con o sin prefijo; separados por salto de línea, coma o punto y coma). "
                          "Se arma un SQL de solo lectura para SSMS. No se conecta a ninguna BD.")
            nota.setWordWrap(True)
            v.addWidget(nota)
            entrada = QPlainTextEdit()
            entrada.setPlaceholderText("JWH174025\nJWH174030\n...")
            v.addWidget(entrada, 1)
            fila = QHBoxLayout()
            modo = QComboBox()
            modo.addItem("Flexible (por el final del número)", "flexible")
            modo.addItem("Exacto", "exacto")
            ultimo = QCheckBox("Solo el último intento de cada uno")
            fila.addWidget(modo)
            fila.addWidget(ultimo)
            fila.addStretch(1)
            v.addLayout(fila)
            estado = QLabel("", objectName="suave")
            v.addWidget(estado)
            salida = QPlainTextEdit()
            salida.setReadOnly(True)
            v.addWidget(salida, 2)
            fila2 = QHBoxLayout()
            b_arm = QPushButton("Armar consulta")
            b_cop = QPushButton("Copiar", objectName="secundario")
            b_cer = QPushButton("Cerrar", objectName="secundario")
            for x in (b_arm, b_cop, b_cer):
                fila2.addWidget(x)
            v.addLayout(fila2)

            def armar():
                nums = consulta_tramas.leer_lista(entrada.toPlainText())
                if not nums:
                    estado.setText("Pega al menos un número.")
                    salida.setPlainText("")
                    return
                salida.setPlainText(consulta_tramas.armar_consulta(
                    nums, modo=modo.currentData(), ultimo_intento=ultimo.isChecked()))
                cortos = [n for n in nums if modo.currentData() == "flexible"
                          and len(consulta_tramas.nucleo(n)) <= consulta_tramas.CORTO_MAX]
                estado.setText("%d número(s)." % len(nums)
                               + ("  Aviso: %d muy corto(s), pueden coincidir con muchas filas." % len(cortos) if cortos else ""))

            def copiar():
                if not salida.toPlainText():
                    armar()
                QApplication.clipboard().setText(salida.toPlainText())
                estado.setText("Copiado. Pégalo en SSMS (SQL Server 2016 o superior).")
            b_arm.clicked.connect(armar)
            b_cop.clicked.connect(copiar)
            b_cer.clicked.connect(d.accept)
            entrada.setFocus()
            d.exec()

        def cargar(self, rutas):
            rutas = [r.strip().strip('"') for r in rutas if r and r.strip()]
            if not rutas:
                return
            self.decir("Leyendo el log…", 0)
            QApplication.processEvents()
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    archivos = expandir(rutas)
                txs = leer_logs(archivos)
                for t in txs:
                    evaluar(t, tol)
            except Exception as ex:
                self.decir("")
                QMessageBox.warning(self, "No se pudo leer el log", str(ex))
                return
            self.decir("")
            self.ed_log.setText(rutas[0] if len(rutas) == 1 else "%d archivos" % len(archivos))
            if not archivos:
                return self._sin_folios("No encuentro ese archivo", "Revisa la ruta: %s" % rutas[0])
            if not txs:
                return self._sin_folios("Este archivo no tiene folios",
                                        "No es un log del OFIS Adapter (sin bloques [OPERA Payload] ni "
                                        "[Delivery Request]), ni un RX en JSON, ni un exporte con tramas ofuscadas.")
            self.cfg.setValue("carpeta_log", os.path.dirname(os.path.abspath(archivos[0])))
            nombre = os.path.basename(archivos[0]) if len(archivos) == 1 else "%d archivos" % len(archivos)
            self._mostrar(txs, archivos, nombre)

        def _mostrar(self, txs, archivos, nombre):          # v1.20: comun a logs y BD
            self.archivos, self.txs, self.sel = archivos, txs, None
            self.subtitulo.setText("%s, con %s" % (nombre, plural(len(txs), "folio", "folios")))
            self.textos.pop("aud", None)
            self.w["aud"].setHtml(self._nota("Pulsa Auditar todo el log para validar todos los folios de una vez."))
            primera = self.pila.currentIndex() != 1
            self.pila.setCurrentIndex(1)
            if primera and A:                                # v1.14: la página entra con fundido
                A.fundir(self.pila.widget(1), 380)
            self.poblar()
            self.ver(0)
            self.buscar.setFocus()
            if self.modo == "auditoria":                       # v1.13: audita apenas carga el log
                self.auditar()
            elif any(t.get("origen") == "log" for t in txs) and len(txs) <= AUDITAR_SOLO_HASTA:
                self.auditar(cambiar_vista=False)              # v1.16: la Auditoría de logs vive aquí (pestaña Auditoría)

        def _sin_folios(self, titulo, texto):
            self.archivos, self.txs = [], []
            self.tabla.setRowCount(0)
            self._vacio(titulo, texto)
            self.mostrar(None)

        def _vacio(self, titulo, texto):
            self.vacio_titulo.setText(titulo)
            self.vacio_texto.setText(texto)
            self.subtitulo.setText(self.m["sub"])              # v1.13
            self.pila.setCurrentIndex(0)

        # ── tabla ────────────────────────────────────────────────────────

        def poblar(self):
            t = self.tabla
            t.setSortingEnabled(False)
            t.blockSignals(True)
            t.clearSelection()
            t.setRowCount(len(self.txs))
            mono = fuente(F_MONO, 12)
            suave, malo = QColor(T["muted"]), QColor(T["bad"])
            for fila, x in enumerate(self.txs):
                suelto = x.get("origen") == "rx"
                detalle = (os.path.basename(x["archivo"]) if suelto else
                           x["fiscal"] if x["estado"] == "SUCCESS" else (x["mensaje"] or ""))
                celdas = [respuesta(x)[0], validacion(x)[0], x["tipo"], x["bill"], x["folio"], x["fiscalid"],
                          x["ts"][5:19], detalle]
                for c, texto in enumerate(celdas):
                    it = QTableWidgetItem(texto or "")
                    it.setData(ROL_FILA, fila)
                    if c == 0:
                        it.setData(ROL_PASTILLA, "|".join(respuesta(x)))
                    elif c == 1:
                        it.setData(ROL_PASTILLA, "|".join(validacion(x)))
                    elif c in (3, 4, 5, 6):
                        it.setFont(mono)
                    if c in (2, 6):
                        it.setForeground(suave)
                    if c == 6:
                        it.setToolTip(x["ts"])
                    if c == 3 and x.get("nombre"):                   # v1.19: a nombre de quien va el folio
                        it.setToolTip(x["nombre"])
                    if c == 7:
                        it.setForeground(malo if rechazado(x) else suave)
                        it.setToolTip(detalle)
                    t.setItem(fila, c, it)
            t.blockSignals(False)
            t.setSortingEnabled(True)
            self.filtros["todos"].poner(len(self.txs))
            self.filtros["ok"].poner(sum(1 for x in self.txs if x["estado"] == "SUCCESS"))
            self.filtros["rech"].poner(sum(1 for x in self.txs if rechazado(x)))
            self.filtros["alerta"].poner(sum(1 for x in self.txs if x["_val"] != "OK"))
            self.refrescar_filas()

        def _tx_de_fila(self, fila):
            return self.txs[self.tabla.item(fila, 0).data(ROL_FILA)]

        def filtrar(self, clave):
            self.filtro_activo = clave
            self.refrescar_filas()

        def poner_campo(self, nombre):
            self.campo = nombre
            self.refrescar_filas()

        def refrescar_filas(self):
            aguja = self.buscar.text().strip()
            norm_aguja = normalizar(aguja)
            campos = CAMPOS[self.campo]
            visibles, exacta = [], None
            for f in range(self.tabla.rowCount()):
                x = self._tx_de_fila(f)
                ok = (self.filtro_activo == "todos"
                      or (self.filtro_activo == "ok" and x["estado"] == "SUCCESS")
                      or (self.filtro_activo == "rech" and rechazado(x))
                      or (self.filtro_activo == "alerta" and x["_val"] != "OK"))
                if ok and aguja:
                    # cambio 1.26: "contiene" sin mayusculas ni tildes en todos los campos
                    ok = any((busca_nombre(x, aguja) if c == "nombres" else norm_aguja in normalizar(x[c])) for c in campos)
                    if ok and exacta is None and any(norm_aguja == normalizar(x[c]) for c in campos if c != "nombres"):
                        exacta = f
                self.tabla.setRowHidden(f, not ok)
                if ok:
                    visibles.append(f)
            elegir = exacta if exacta is not None else (visibles[0] if len(visibles) == 1 else None)
            actual = self.tabla.currentRow() if self.tabla.selectionModel().hasSelection() else -1
            if elegir is not None and elegir != actual:
                self.tabla.selectRow(elegir)
                self.tabla.scrollToItem(self.tabla.item(elegir, 0))
            elif elegir is None and actual >= 0 and self.tabla.isRowHidden(actual):
                self.tabla.clearSelection()
            if not self.txs:
                return
            if not visibles:
                self.decir("Ningún folio coincide con la búsqueda o el filtro.", 0)
            elif aguja or self.filtro_activo != "todos":
                self.decir("%s de %d." % (plural(len(visibles), "folio", "folios"), len(self.txs)), 0)
            else:
                self.decir("")

        def al_seleccionar(self):
            filas = self.tabla.selectionModel().selectedRows()
            self.mostrar(self._tx_de_fila(filas[0].row()) if filas else None)

        # ── detalle ──────────────────────────────────────────────────────

        def _nota(self, texto, color="muted"):
            return '<p style="color:%s; margin:10px">%s</p>' % (T[color], html.escape(texto))

        def ver(self, n):
            cambia = n != self.vistas.currentIndex()
            self.vistas.setCurrentIndex(n)
            if cambia and A:                                 # v1.14: la pestaña entra con fundido
                A.fundir(self.vistas.currentWidget(), 200)
            self.b_vista[self.VISTAS[n][0]].setChecked(True)
            self.b_copiar.setEnabled(bool(self.textos.get(self.VISTAS[n][0])))

        def mostrar(self, t):
            self.sel = t
            clave = id(t) if t is not None else None
            if A and clave != self._clave_det and t is not None:     # v1.14: el detalle cambia con fundido
                A.fundir(self.vistas.currentWidget(), 200)
            self._clave_det = clave
            self.ficha.poner(t)
            self._boton_guardar()
            self.b_json_full.setEnabled(bool(t is not None and t.get("rx")))   # v1.24
            if t is None:
                self.nota_folio.setText("")
                self.det_dato.setText("")
                for clave in ("val", "rx", "tx", "resp"):
                    self.textos.pop(clave, None)
                self.w["val"].setHtml(self._nota("Elige un folio de la tabla para ver su validación, su RX y su TX."))
                for clave in ("rx", "tx", "resp"):
                    self.w[clave].setPlainText("")
                self.b_copiar.setEnabled(bool(self.textos.get(self.VISTAS[self.vistas.currentIndex()][0])))
                return
            texto, color = respuesta(t)
            suelto = t.get("origen") == "rx"
            detalle = (os.path.basename(t["archivo"]) if suelto else
                       t["fiscal"] if t["estado"] == "SUCCESS" else (t["mensaje"] or ""))
            self.nota_folio.setText("%s%s" % (texto, (": " + detalle) if detalle else ""))
            self.nota_folio.setObjectName({"ok": "bien", "bad": "mal", "warn": "alerta", "accent": "suave"}[color])
            self.nota_folio.style().unpolish(self.nota_folio)
            self.nota_folio.style().polish(self.nota_folio)
            self.det_dato.setText(os.path.basename(t["archivo"]) if suelto else
                                  "%s, línea %s%s" % (t["pid"], t["linea_rx"] or t["linea"],
                                                      ("  ·  IdExterno %s" % t["idext"]) if t.get("idext") else ""))
            self.det_dato.setToolTip(t["archivo"])

            self.textos["val"] = capturar(cabecera, t) + (
                capturar(imprimir_validacion, t["_res"]) if t["json"] is not None else "")
            self.w["val"].setHtml(self.html_validacion(t))
            self.textos["rx"] = formatear_json(t["rx"], nl="\n") if t["rx"] else ""
            self.textos["tx"] = t["tx"] or ""
            self.textos["resp"] = texto_resp(t)[0].replace("\r\n", "\n") if t["resp"] else ""
            for clave, falta in (
                    ("rx", "Este folio no tiene RX en el log."),
                    ("tx", "Un RX suelto no trae el TX." if suelto else "Este folio no tiene TX en el log."),
                    ("resp", "Un RX suelto no trae la respuesta del facturador." if suelto
                     else "El log no trae la respuesta del facturador para este folio.")):
                self.w[clave].setPlainText(self.textos[clave] or falta)
            self.b_copiar.setEnabled(bool(self.textos.get(self.VISTAS[self.vistas.currentIndex()][0])))

        def html_validacion(self, t):
            mono = ", ".join("'%s'" % f for f in F_MONO)
            partes = []
            if t["json"] is None:
                partes.append(self._nota(
                    "El RX no es un JSON válido (está cortado o incompleto), así que no se puede validar."
                    if t["rx"] else "Este folio no tiene RX en el log: no hubo [Delivery Request].", "warn"))
                return "".join(partes)
            e, a = conteo(t["_res"])
            if e or a:
                partes.append('<p style="color:%s; margin:6px 8px 2px"><b>%s</b></p>' % (
                    T["bad" if e else "warn"], html.escape(" y ".join(
                        x for x in (plural(e, "error", "errores") if e else "", plural(a, "aviso", "avisos") if a else "") if x))))
            else:
                partes.append('<p style="color:%s; margin:6px 8px 2px"><b>Sin diferencias.</b> '
                              'Los buckets de impuestos y los totales cuadran.</p>' % T["ok"])
            seccion, filas = None, []

            def cerrar():
                if filas:
                    partes.append('<table width="100%%" cellspacing="3" style="font-family:%s; font-size:12px">%s</table>'
                                  % (mono, "".join(filas)))
                    del filas[:]

            nombres = {"BUCKETS DE IMPUESTOS": "Buckets de impuestos", "TOTALES": "Totales contra pagos"}
            marcas = {"OK": ("OK", "ok"), "ERROR": ("Error", "bad"), "AVISO": ("Aviso", "warn")}
            for s, nivel, texto in t["_res"]:
                if s != seccion:
                    cerrar()
                    seccion = s
                    partes.append('<p style="color:%s; font-size:14px; margin:12px 8px 4px"><b>%s</b></p>'
                                  % (T["accent"], nombres.get(s, s)))
                if nivel in marcas:
                    etq, color = marcas[nivel]
                    celda = '<td width="58" align="center" bgcolor="%s" style="color:%s; padding:3px 6px"><b>%s</b></td>' % (
                        T[color + "_soft"], T[color], etq)
                    tono = T["ink"] if nivel == "OK" else T[color]
                else:
                    celda, tono = '<td width="58"></td>', T["muted"]
                filas.append('<tr>%s<td style="color:%s; padding:3px 10px; white-space:pre">%s</td></tr>'
                             % (celda, tono, html.escape(texto)))
            cerrar()
            return "".join(partes)

        def auditar(self, cambiar_vista=True):             # cambio v1.16: puede correr sin saltar a la pestaña
            if not self.txs:
                return self.decir("Primero abre un log.")
            texto = capturar(auditar, self.txs, tol)
            self.textos["aud"] = texto
            lineas = []
            for linea in texto.split("\n"):
                color = next((c for n, c in (("[ERROR]", "bad"), ("[AVISO]", "warn"), ("[OK]", "ok")) if n in linea), None)
                if color is None and (" ERROR " in linea or "E " in linea[-12:] and "A" in linea[-4:]):
                    color = "bad"
                if linea.startswith(("BUCKETS", "Resumen", "Fecha/hora", "---")):
                    color = "accent"
                lineas.append('<span style="color:%s">%s</span>' % (T[color or "muted"], html.escape(linea)))
            self.w["aud"].setHtml('<pre style="font-family:%s; font-size:12px; margin:6px">%s</pre>' % (
                ", ".join("'%s'" % f for f in F_MONO), "\n".join(lineas)))
            if cambiar_vista:
                self.ver(len(self.VISTAS) - 1)
            resumen = next((l for l in texto.splitlines() if l.startswith("Resumen:")), "")   # v1.16: se ve sin cambiar de pestaña
            self.decir("Auditoría lista (pestaña Auditoría). %s" % (resumen or plural(
                len(self.txs), "folio revisado", "folios revisados")), aviso=True)

        # ── acciones ─────────────────────────────────────────────────────

        def decir(self, texto, ms=7000, aviso=False, tono="bien"):
            if texto and aviso and self.aviso:           # v1.14: además, tarjeta flotante
                self.aviso.mostrar(texto, tono)
            self.mensaje.setText(texto)
            if texto and ms:
                QTimer.singleShot(ms, lambda t=texto: self.mensaje.text() == t and self.mensaje.setText(""))

        def _partes(self):
            return [n for n, c in (("RX", self.c_rx), ("TX", self.c_tx), ("respuesta", self.c_resp)) if c.isChecked()]

        def _boton_guardar(self):
            partes = self._partes()
            self.b_guardar.setEnabled(self.sel is not None and bool(partes))
            if self.sel is None:
                self.b_guardar.setText("Guardar")
            elif not partes:
                self.b_guardar.setText("Marca qué guardar")
            else:
                self.b_guardar.setText("Guardar %s del %s" % (
                    partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " y " + partes[-1], self.sel["bill"]))

        def salida(self):
            d = self.ed_salida.text().strip().strip('"')
            if d:
                return d
            sel = self.sel or {}
            if sel.get("origen") == "bd" and not os.path.isfile(sel.get("archivo") or ""):   # v1.20: lo de la BD
                # (o una trama pegada, v1.21) va a la carpeta de datos; un exporte cargado, junto al archivo
                try:
                    import satcom_sesion as SS
                    base = SS.carpeta_datos()
                except Exception:
                    base = os.getcwd()
                return os.path.join(base, "RX_desde_BD")
            return os.path.dirname(os.path.abspath((self.sel or {}).get("archivo") or
                                                   (self.archivos[0] if self.archivos else ".")))

        def guardar_folio(self, todo=False):
            t = self.sel
            if t is None:
                return self.decir("Elige un folio de la tabla.")
            if not (todo or self._partes()):
                return self.decir("Marca al menos una cosa en Qué se guarda.")
            destino = self.salida()
            try:
                os.makedirs(destino, exist_ok=True)
                hechos = guardar(t, destino, todo or self.c_rx.isChecked(), todo or self.c_tx.isChecked(),
                                 todo or self.c_resp.isChecked())
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo guardar", "%s\n\nCarpeta: %s" % (ex.strerror or ex, destino))
            if hechos:
                self.decir("Guardado en %s: %s" % (destino, ", ".join(os.path.basename(r) for _, r in hechos)), 0)
                if self.aviso:
                    self.aviso.mostrar("✓ Guardado: " + ", ".join(os.path.basename(r) for _, r in hechos))
            else:
                self.decir("Este folio no trae eso en el log, así que no se guardó nada.")

        def generar_trama(self):
            from PySide6.QtWidgets import QInputDialog
            t = self.sel
            if t is None:
                return self.decir("Elige un folio de la tabla.")
            if t["json"] is None:
                return self.decir("Este folio no tiene un RX valido para armar la trama.")
            tipo, numero, masc = identificacion_rx(t["json"])
            kw = {}
            if not numero:
                v, ok = QInputDialog.getText(self, "Documento del cliente",
                                             "El RX trae el documento %s.\nNúmero de documento del cliente:" % (
                                                 "enmascarado" if masc else "vacío"))
                if not ok:
                    return
                kw["numero_id"] = v.strip()
            if not tipo:
                cc = str((t["json"].get("DocumentInfo") or {}).get("CountryCode") or "CO").upper()
                v, ok = QInputDialog.getText(self, "Tipo de documento",          # cambio v1.17: codigos por pais
                                             "El RX no trae el tipo de documento.\n" + TIPOS_ID_PAIS.get(cc, TIPOS_ID_PAIS["CO"]))
                if not ok:
                    return
                kw["tipo_id"] = v.strip()
            ya = ""                                      # nuevo v1.17: en Ecuador, el numero que ya le dio el facturador
            if str((t["json"].get("DocumentInfo") or {}).get("CountryCode") or "").upper() == "EC" and t.get("fiscal"):
                ya = str(t["fiscal"])
            v, ok = QInputDialog.getText(self, "Consecutivo fiscal",
                                         "Consecutivo para NumeroDocumento (sin prefijo; en Ecuador el secuencial o el\n"
                                         "numero completo 002-001-000183188). Déjalo vacío si lo asigna Satcom:%s" % (
                                             "\n(viene el que ya le asignó el facturador: reproceso del mismo)" if ya else ""),
                                         text=ya)
            if not ok:
                return
            kw["consecutivo"] = v.strip()
            if kw["consecutivo"]:
                v, ok = QInputDialog.getText(self, "Reproceso (opcional)",
                                             "Si el comprobante ya existe en mySatcom, su IdRequerimiento\n"
                                             "(así se actualiza ese mismo y conserva el número). Vacío = nuevo:")
                if not ok:
                    return
                if v.strip():
                    kw["id_requerimiento"] = re.sub(r"\D", "", v)
            destino = self.salida()
            try:
                os.makedirs(destino, exist_ok=True)
                ruta, avisos = guardar_trama(t, destino, **kw)
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo guardar", "%s\n\nCarpeta: %s" % (ex.strerror or ex, destino))
            self.decir("Trama guardada: %s" % ruta, 0)
            if self.aviso:
                self.aviso.mostrar("✓ Trama guardada: %s" % os.path.basename(ruta), "alerta" if avisos else "bien")
            if avisos:
                QMessageBox.information(self, "Trama generada con avisos",
                                        "Se guardó en:\n%s\n\nRevisa:\n- %s" % (ruta, "\n- ".join(avisos)))

        def reproceso_lote(self):
            from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QPlainTextEdit
            if not any(x["json"] is not None for x in self.txs):
                return self.decir("Primero abre los RX (o el log) de los folios a reprocesar.")
            d = QDialog(self)
            d.setWindowTitle("Reproceso en lote")
            d.resize(680, 520)
            lay = QVBoxLayout(d)
            lay.setContentsMargins(20, 18, 20, 16)
            lay.addWidget(QLabel("Reproceso en lote", objectName="titulo"))
            ayuda = QLabel("Una línea por folio: <b>bill</b> (o folio fiscal), <b>número de la factura</b> (<code>-</code> si lo "
                           "asigna Satcom), <b>cédula</b>, <b>tipo de documento</b> y <b>nombre del cliente</b> (opcionales, en ese orden; "
                           "sirven para poner o cambiar los del RX) y el "
                           "<b>IdRequerimiento</b> del comprobante que ya existe en mySatcom (opcional). Separados por tab, coma, "
                           "punto y coma o espacios; se puede pegar desde Excel.<br>Ej.: <code>118756  FE116984  "
                           "1012345678  13  263161293395324555</code> o <code>118944  -  900123456  31  Hotel Sol SAS</code>", objectName="suave")
            ayuda.setWordWrap(True)
            lay.addWidget(ayuda)
            ed = QPlainTextEdit()
            ed.setPlaceholderText("118756\tFE116984\t263161293395324555\n118944\tFE117159\t...")
            ed.setPlainText(str(self.cfg.value("lote_plan", "") or ""))
            lay.addWidget(ed, 1)
            chk = QCheckBox("Guardar también el RX corregido (buckets que faltaban)")
            chk.setChecked(True)
            lay.addWidget(chk)
            info_ = QLabel("Se generan en la carpeta de salida: TRAMA_<número>_bill<bill>.xml. Cada trama se revisa "
                           "(base + IVA = total = pagos) antes de guardarse.", objectName="suave")
            info_.setWordWrap(True)
            lay.addWidget(info_)
            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            bb.button(QDialogButtonBox.StandardButton.Ok).setText("Generar tramas")
            bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
            bb.accepted.connect(d.accept)
            bb.rejected.connect(d.reject)
            lay.addWidget(bb)
            if d.exec() != QDialog.DialogCode.Accepted or not ed.toPlainText().strip():
                return
            self.cfg.setValue("lote_plan", ed.toPlainText())
            destino = self.salida()
            try:
                inf, res = generar_lote(self.txs, ed.toPlainText(), destino, guardar_rx=chk.isChecked())
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo guardar", "%s\n\nCarpeta: %s" % (ex.strerror or ex, destino))
            self.textos["aud"] = "\n".join(inf)
            lineas = []
            for linea in inf:
                c = ("bad" if "[ERROR]" in linea or "ERROR:" in linea else "ok" if "[OK]" in linea else
                     "warn" if "[AVISO]" in linea or linea.startswith("      -") else
                     "accent" if linea.startswith(("REPROCESO", "LINEAS", "RX CARGADOS")) else "ink")
                lineas.append('<span style="color:%s">%s</span>' % (T[c], html.escape(linea)))
            self.w["aud"].setHtml('<pre style="font-family:%s; font-size:12px; margin:6px">%s</pre>' % (
                ", ".join("'%s'" % f for f in F_MONO), "\n".join(lineas)))
            self.ver(len(self.VISTAS) - 1)
            malos = sum(r["estado"] == "ERROR" for r in res)
            self.decir(inf[0], 0, aviso=True)
            if self.aviso:
                self.aviso.mostrar("✓ %d trama(s) en %s" % (len(res) - malos, os.path.basename(destino)),
                                   "alerta" if malos else "bien")

        def config_desde_trama(self):
            from PySide6.QtWidgets import QInputDialog
            inicio = str(self.cfg.value("carpeta_trama", "") or self.cfg.value("carpeta_log", "") or "")
            rutas, _ = QFileDialog.getOpenFileNames(self, "Tramas autorizadas de Satcom (puedes elegir varias)", inicio,
                                                    "Tramas Satcom (*.xml *.txt);;Todos los archivos (*)")
            if not rutas:
                return
            self.cfg.setValue("carpeta_trama", os.path.dirname(rutas[0]))
            hotel = None
            por_trama = {}                                    # v1.25: ruta -> hotel (cada trama su hotel)
            try:
                for r in rutas:
                    _, raiz = leer_trama(r)
                    h = hotel_por_punto(raiz)
                    if not buscar_tx_de_trama(raiz, self.txs, h or None):
                        sugerido = h or (self.sel or {}).get("hotel") or next((x["hotel"] for x in self.txs if x["hotel"]), "")
                        pto = (raiz.findtext("Punto") or "").strip()
                        h, ok = QInputDialog.getText(
                            self, "Hotel de la trama",
                            "%s (Punto %s) no está en el log cargado.\nHotelCode de Opera (vacío = omitir esta trama):" % (
                                os.path.basename(r), pto or "?"), text=sugerido)
                        if not ok:
                            return
                        h = h.strip().upper()
                        if not h:
                            continue
                    por_trama[r] = h or None
            except Exception as ex:
                return QMessageBox.warning(self, "No se pudo leer la trama", "%s\n\n%s" % (r, ex))
            rutas = [r for r in rutas if r in por_trama]
            if not rutas:
                return
            self.decir("Procesando %s…" % plural(len(rutas), "trama", "tramas"), 0)
            QApplication.processEvents()
            if len(rutas) == 1:
                try:
                    hotel, ruta_cfg, inf = crear_config_desde_trama(rutas[0], por_trama[rutas[0]], self.txs)
                except (ValueError, OSError) as ex:
                    self.decir("")
                    return QMessageBox.warning(self, "No se pudo crear la config", str(ex))
                msg = "Config de %s guardada en %s" % (hotel, ruta_cfg)
            else:
                inf = validar_tramas(rutas, por_trama, self.txs)
                msg = inf[0]
            self.textos["aud"] = "\n".join(inf)
            lineas = []
            for linea in inf:
                c = ("bad" if linea.startswith("  -") or "[ERROR]" in linea else
                     "ok" if linea.startswith("  +") or "[OK]" in linea or "es igual" in linea else
                     "warn" if "[AVISO]" in linea or "no se pudo" in linea or "distinta" in linea else
                     "accent" if linea.startswith(("TRAMAS", "CAMPOS", "DETALLE", "---")) else "ink")
                lineas.append('<span style="color:%s">%s</span>' % (T[c], html.escape(linea)))
            self.w["aud"].setHtml('<pre style="font-family:%s; font-size:12px; margin:6px">%s</pre>' % (
                ", ".join("'%s'" % f for f in F_MONO), "\n".join(lineas)))
            self.ver(len(self.VISTAS) - 1)
            self.decir(msg, 0, aviso=True)

        def exportar_ids(self):
            if not self.txs:
                return self.decir("Primero abre un log.")
            sugerido = os.path.join(self.salida(), "IdExterno_%s.csv" % os.path.splitext(
                os.path.basename(self.archivos[0]))[0].replace(" ", "_"))
            ruta, _ = QFileDialog.getSaveFileName(self, "Exportar IdExterno", sugerido, "CSV (*.csv)")
            if not ruta:
                return
            try:
                n = exportar_idexternos(self.txs, ruta)
            except OSError as ex:
                return QMessageBox.warning(self, "No se pudo guardar", str(ex.strerror or ex))
            self.decir("%s con IdExterno guardados en %s" % (plural(n, "folio", "folios"), ruta), 0, aviso=True)

        def json_pantalla_completa(self):                  # v1.24 (n33)
            t = self.sel
            if not t or not t.get("rx"):
                return self.decir("Elige un folio que tenga RX en el log.")
            try:
                import visor_json as VJ
            except ImportError:
                return self.decir("Falta visor_json.py junto a este archivo.")
            VJ.abrir(self, t["rx"], titulo_visor(t))

        def copiar(self):
            clave, nombre = self.VISTAS[self.vistas.currentIndex()]
            texto = self.textos.get(clave)
            if not texto:
                return self.decir("Esta pestaña no tiene nada que copiar.")
            QApplication.clipboard().setText(texto)
            self.decir("%s copiado al portapapeles, %s." % (nombre, plural(texto.count("\n") + 1, "línea", "líneas")),
                       aviso=True)

        def elegir_salida(self):
            ruta = QFileDialog.getExistingDirectory(self, "Carpeta de salida", self.salida())
            if ruta:
                self.ed_salida.setText(ruta)

        def abrir_salida(self):
            d = self.salida()
            if os.path.isdir(d):
                QDesktopServices.openUrl(QUrl.fromLocalFile(d))
            else:
                self.decir("Esa carpeta todavía no existe: %s" % d)

        def menu_fila(self, pos):
            if self.tabla.itemAt(pos) is None or self.sel is None:
                return
            t, m = self.sel, QMenu(self)
            for texto, fn in (("Guardar lo marcado", self.guardar_folio),
                              ("Guardar RX, TX y respuesta", lambda: self.guardar_folio(True)),
                              ("Generar trama Satcom", self.generar_trama),
                              ("Exportar IdExterno del log (CSV)…", self.exportar_ids)):
                a = QAction(texto, m)
                a.triggered.connect(lambda _=False, f=fn: f())
                m.addAction(a)
            m.addSeparator()
            for nombre, valor in (("BillNo", t["bill"]), ("FolioNo", t["folio"]), ("FiscalFolioId", t["fiscalid"]),
                                  ("número fiscal", t["fiscal"] if t["estado"] == "SUCCESS" else ""),
                                  ("IdExterno", t.get("idext"))):
                if valor:
                    a = QAction("Copiar %s" % nombre, m)
                    a.triggered.connect(lambda _=False, n=nombre, v=valor: (
                        QApplication.clipboard().setText(v), self.decir("%s copiado: %s" % (n, v), aviso=True)))
                    m.addAction(a)
            m.exec(self.tabla.viewport().mapToGlobal(pos))

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    hoja = QSS
    valores = dict(T, f_display=", ".join('"%s"' % f for f in F_DISPLAY),
                   f_texto=", ".join('"%s"' % f for f in F_TEXTO), f_mono=", ".join('"%s"' % f for f in F_MONO))
    for clave in sorted(valores, key=len, reverse=True):
        hoja = hoja.replace("@" + clave, valores[clave])
    if ST:                                               # nuevo: tema compartido
        ST.preparar(app)
        hoja = ST.hoja(QSS, T)
    app.setStyleSheet(hoja)
    v = Ventana(modo)
    if ST:                                               # nuevo: tema compartido
        ST.pulir(v)
    v.showMaximized()                    # siempre lo mas grande posible
    if iniciales:
        v.cargar(list(iniciales))
    if ejecutar:
        app.exec()
    return app, v


# --------------------------------------------------------------------------
# Principal
# --------------------------------------------------------------------------
def interactivo():
    print("flip_rx %s - extractor de RX/TX de FLIP (OFIS Adapter)\n" % VERSION)
    archivos = []
    while not archivos:
        r = input("Ruta del log (archivo o carpeta; puede arrastrarlo aqui): ").strip()
        if r:
            archivos = expandir([r])
    txs = leer_logs(archivos)
    salida = os.path.dirname(os.path.abspath(archivos[0]))
    print("%d folios leidos de %d archivo(s). Los archivos se guardan en: %s\n" % (len(txs), len(archivos), salida))
    while True:
        v = input("BillNo / FolioNo / FiscalFolioId  (L = listar, A = auditar, Enter = salir): ").strip()
        if not v:
            return 0
        if v.upper() == "L":
            tabla(txs)
        elif v.upper() == "A":
            auditar(txs)
        else:
            hallados = buscar(txs, cualquiera=v)
            if hallados:
                extraer_varios(hallados, salida, guardar_tx=True, guardar_resp=False)
            else:
                print("No se encontro '%s' como BillNo, FolioNo, FiscalFolioId ni nombre.\n" % v)
        print()


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Extrae RX (JSON) / TX (XML) de FLIP desde logs del OFIS Adapter y valida buckets y totales.")
    ap.add_argument("logs", nargs="*", help="archivo(s), carpeta o patron de logs OFIS Adapter")
    ap.add_argument("-b", "--bill", help="BillNo")
    ap.add_argument("-f", "--folio", help="FolioNo")
    ap.add_argument("-i", "--fiscalid", help="FiscalFolioId")
    ap.add_argument("--bd", metavar="CONFIG", nargs="?", const="",
                    help="buscar en la BD (log_tramas_flip) con la conexion del mySatcom.config (sin ruta: el del equipo)")
    ap.add_argument("--comprobante", help="con --bd: numero_comprobante (o su final) o id_externo")
    ap.add_argument("--dias", type=int, default=30, help="con --bd: cuantos dias hacia atras (0 = todo)")
    ap.add_argument("-n", "--nombre", help="nombre del huesped, pagador o empresa (parte del nombre, sin tildes)")
    ap.add_argument("-o", "--out", help="carpeta de salida (por defecto, la del log)")
    ap.add_argument("--tx", action="store_true", help="guardar tambien el TX (XML)")
    ap.add_argument("--todo", action="store_true", help="guardar RX + TX + respuesta del facturador")
    ap.add_argument("--no-validar", action="store_true", help="solo extraer, sin validaciones")
    ap.add_argument("--listar", action="store_true", help="listar todos los folios del log")
    ap.add_argument("--idexternos", metavar="CSV", nargs="?", const="",
                    help="lista los IdExterno de los folios aceptados (y los guarda en CSV si se da la ruta)")
    ap.add_argument("--auditar", action="store_true", help="validar todos los folios del log")
    ap.add_argument("--evaluar", action="store_true", help="mostrar la validacion completa de cada folio o RX suelto")
    ap.add_argument("--trama", action="store_true", help="armar la trama Satcom (Requerimiento) desde el RX")
    ap.add_argument("--doc", help="numero de documento del cliente para la trama (si el RX viene enmascarado)")
    ap.add_argument("--tipodoc", help="tipo de documento del cliente para la trama (13 CC, 31 NIT, 41 pasaporte...)")
    ap.add_argument("--config-trama", metavar="XML", nargs="+",
                    help="crear la config del hotel desde una o varias tramas autorizadas (archivos o carpetas) y validarlas")
    ap.add_argument("--hotel", help="HotelCode de Opera para --config-trama (si el folio no esta en el log)")
    ap.add_argument("--consecutivo", help="consecutivo fiscal para NumeroDocumento de la trama (sin prefijo)")
    ap.add_argument("--lote", metavar="LISTA",
                    help="reproceso en lote: archivo con 'bill numero IdRequerimiento' por linea; una trama por folio")
    ap.add_argument("--rx-corregido", action="store_true", help="con --lote, guardar tambien el RX con los buckets corregidos")
    ap.add_argument("--tol", type=float, default=0.01, help="tolerancia al comparar totales (0.01)")
    ap.add_argument("--gui", action="store_true", help="abrir la interfaz grafica")
    ap.add_argument("--sin-animacion", action="store_true", help="interfaz sin animaciones (equipos lentos o escritorio remoto)")
    ap.add_argument("--consola", action="store_true", help="modo interactivo por consola (sin ventana)")
    ap.add_argument("--modo", choices=list(MODOS), default="rx",
                    help="con que vista abre la ventana: rx (normal), tramas o auditoria")
    a = ap.parse_args(argv)
    if a.sin_animacion and ST and hasattr(ST, "sin_animacion"):     # v1.14
        ST.sin_animacion()

    if a.config_trama:
        txs = leer_logs(expandir(a.logs)) if a.logs else []
        archivos = archivos_de_tramas(a.config_trama)
        if len(archivos) == 1:
            try:
                _, _, inf = crear_config_desde_trama(archivos[0], a.hotel, txs)
            except (ValueError, OSError) as ex:
                print("ERROR: %s" % ex)
                return 1
        else:
            inf = validar_tramas(a.config_trama, a.hotel, txs)
        print("\n".join(inf))
        return 0
    if a.bd is not None:                                  # nuevo v1.20
        if not (a.bill or a.folio or a.fiscalid or a.nombre or a.comprobante):
            print("Con --bd indique --comprobante, -b BillNo, -f FolioNo, -i FiscalFolioId o -n Nombre.")
            return 1
        try:
            txs = leer_bd(conexion_bd(a.bd or config_por_defecto()), a.bill, a.folio, a.fiscalid, a.nombre, a.dias,
                          comprobante=a.comprobante)
        except Exception as ex:
            print("ERROR BD: %s" % ex)
            return 1
        if not txs:
            print("No se encontro el folio en la BD (ultimos %s dias)." % (a.dias or "todos los"))
            return 1
        salida = a.out or os.path.join(os.getcwd(), "RX_desde_BD")
        os.makedirs(salida, exist_ok=True)
        extraer_varios(txs, salida, guardar_tx=False, guardar_resp=False, validar_rx=not a.no_validar, tol=a.tol)
        return 0
    if a.lote:
        txs = leer_logs(expandir(a.logs)) if a.logs else []
        plan = leer_texto(a.lote) if os.path.isfile(a.lote) else a.lote
        salida = a.out or (os.path.dirname(os.path.abspath(a.lote)) if os.path.isfile(a.lote) else os.getcwd())
        inf, res = generar_lote(txs, plan, salida, guardar_rx=a.rx_corregido)
        print("\n".join(inf))
        return 1 if any(r["estado"] == "ERROR" for r in res) else 0
    accion = a.bill or a.folio or a.fiscalid or a.nombre or a.listar or a.auditar or a.evaluar or a.idexternos is not None
    if a.gui or (not accion and not a.consola):
        try:
            gui(a.logs or None, a.tol, modo=a.modo)
            return 0
        except ImportError:  # sin PySide6: se sigue por consola
            print("Falta la libreria de la interfaz. Instalela una vez con:")
            print("    pip install PySide6-Essentials")
            if a.logs:
                print("Mientras tanto: -b BillNo, -f FolioNo, -i FiscalFolioId, --listar o --auditar.")
                return 1
            print("Mientras tanto se continua por consola.\n")
    if not a.logs:
        return interactivo()
    archivos = expandir(a.logs)
    if not archivos:
        return 1
    txs = leer_logs(archivos)
    if not txs:
        print("No se encontraron folios: el archivo no es un log del OFIS Adapter ni un RX.")
        return 1
    if a.listar:
        tabla(txs)
    if a.idexternos is not None:
        con = [t for t in txs if t.get("idext")]
        print("%-9s %-9s %-10s %-22s %s" % ("Tipo", "BillNo", "IdExterno", "Numero fiscal", "Fecha/hora"))
        for t in con:
            print("%-9s %-9s %-10s %-22s %s" % (t["tipo"][:9], t["bill"], t["idext"], t["fiscal"], t["ts"][:19]))
        print("%d de %d folios con IdExterno." % (len(con), len(txs)))
        if a.idexternos:
            exportar_idexternos(txs, a.idexternos)
            print("CSV -> %s" % a.idexternos)
    if a.auditar:
        auditar(txs, a.tol)
    if a.evaluar:
        evaluar_todos(buscar(txs, a.bill, a.folio, a.fiscalid, nombre=a.nombre), a.tol)
        return 0
    if not (a.bill or a.folio or a.fiscalid or a.nombre):
        if not (a.listar or a.auditar or a.idexternos is not None):
            print("Indique -b BillNo, -f FolioNo, -i FiscalFolioId o -n Nombre (o --listar / --auditar).")
            return 1
        return 0
    hallados = buscar(txs, a.bill, a.folio, a.fiscalid, nombre=a.nombre)
    if not hallados:
        print("No se encontro el folio (BillNo=%s FolioNo=%s FiscalFolioId=%s Nombre=%s) en %d folios leidos." % (
            a.bill, a.folio, a.fiscalid, a.nombre, len(txs)))
        return 1
    salida = a.out or os.path.dirname(os.path.abspath(archivos[0]))
    os.makedirs(salida, exist_ok=True)
    extraer_varios(hallados, salida, guardar_tx=a.tx or a.todo, guardar_resp=a.todo,
                   validar_rx=not a.no_validar, tol=a.tol)
    if a.trama:
        for t in hallados:
            if t["json"] is None:
                print("TRAMA: el folio %s no tiene un RX valido" % t["bill"])
                continue
            ruta, avisos = guardar_trama(t, salida, numero_id=a.doc, tipo_id=a.tipodoc, consecutivo=a.consecutivo)
            print("TRAMA -> %s" % ruta)
            for x in avisos:
                print("  [AVISO] %s" % x)
    return 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Extractor RX")
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
