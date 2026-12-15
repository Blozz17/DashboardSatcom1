#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
micros_carga.py - Documentos de Micros que no llegaron a mySatcom (Centro de herramientas SatcomLa).

Automatiza lo que se hace a mano con la hoja "CHK A CARGAR A MYSATCOM" del Excel de revisión (visto en Bolivia,
HLTA Los Tajibos, videos del 30/11/2026):
    1. Lee la hoja: Punto (RVC), Empleado, Número de ticket, Fecha y hora de cierre, Importe, Sucursal, Punto.
    2. Arma UNA consulta a la base de Micros (SQL Anywhere, "micros (DBA) on sqlMICROSV5") para todos los cheques:
           SELECT ... FROM "DBA"."DOCUMENTO" WHERE DOC_CHECK_NUM IN (...) AND DOC_FECHA entre fechas; COMMIT;
       (el COMMIT suelta los bloqueos de lectura en la base viva del POS, igual que a mano).
       Se corre directo por un DSN de ODBC (si este equipo llega a la base) o se copia, se pega en Interactive SQL
       y se pega aquí el resultado (Copiar datos > Filas, con o sin encabezados, o un CSV exportado).
    3. Por cada cheque elige la fila correcta: el número de cheque se repite con los años, así que cruza la fecha y
       hora de cierre, el empleado y el importe. De DOC_URL saca el número de factura (numero=16393), el CUF y el NIT.
    4. Busca cada número en la web de mySatcom (mismo acceso y receta que "Reproceso web") en la sucursal y punto del
       Excel y el día del cheque: "ya está" (con su estado) o "falta en mySatcom".
    5. Relanzar (como a mano, F2 en Interactive SQL): arma el script que pasa DOC_PROCESO_FE de 1 a 0 SOLO en las
       filas elegidas (DOC_ID + cheque, y solo si siguen en 1), con COMMIT y una consulta de verificación. Antes deja
       el respaldo de TODO el registro de cada documento en respaldo_micros.txt. Después de correrlo, el servicio
       de Micros los vuelve a mandar: se espera y se vuelve a revisar en mySatcom.
    6. Deja en una carpeta las consultas, el resultado (CSV para Excel), el respaldo y un resumen.

La herramienta NO escribe en Micros: la consulta y el script se corren en el servidor de Micros (allá están el
usuario y la clave del Sybase), en Interactive SQL. El script de relanzamiento respeta el candado de solo lectura.

Uso:
    python micros_carga.py                                         ventana
    python micros_carga.py --excel revision.xlsx --sql             imprime la consulta para Interactive SQL
    python micros_carga.py --excel revision.xlsx --resultado pegado.txt [--salida carpeta]
    python micros_carga.py --excel revision.xlsx --dsn micros --usuario dba      consulta directa por ODBC
"""
from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
import re
import sys
import urllib.parse
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

VERSION = "1.6"                                          # 01/12/2026: config real del sender (DB_SERVIDOR/DB_USER/DB_PWD,
# dbSchema, tabla_actualizar, campo_actualizar, campo_filtrar; no confunde usuarioFESI/claveFESI) y guía de cómo entrar
# (SQL Central > ODBC "Micros" > Interactive SQL), video 01/12/2026. v1.4: montos y fecha como texto + marca SATCOM_FIN:
# el pegado con comas de Interactive SQL ("0,000,30,000") ya no se desarma. v1.3: lee DSN, usuario y clave del config del
# sender (C:\\MySatcom\\Servicios\\MySatcomSender\\mysatcom.sender.service.exe.config). v1.2: cheques escritos o pegados a mano (sin Excel),
# fechas dd-mm-aaaa. v1.1: + script de relanzamiento (DOC_PROCESO_FE 1 -> 0),
# respaldo del registro completo, número de factura de DOC_NUM. v1.0: búsqueda en Micros y en mySatcom (solo lectura)

TABLA = '"DBA"."DOCUMENTO"'
# Columnas vistas en Interactive SQL (videos 30/11/2026). Se piden en este orden: así un pegado SIN encabezados
# también se entiende.
COLUMNAS = ["DOC_ID", "DOC_NUM", "DOC_FECHA", "DOC_CHECK_NUM", "DOC_RVC", "DOC_TRANS_EMPLOYEE", "DOC_CHECK_EMPLOYEE",
            "DOC_BASE_CERO", "DOC_BASE_DIF_CERO", "DOC_BASE_NO_IVA", "DOC_MONTO_IVA", "DOC_PROPINA", "DOC_DESCUENTO",
            "DOC_ANULADA", "DOC_CLAVE_ACCESO", "DOC_URL", "FECHA_NEGOCIO", "DOC_PUNTO_EMISION", "DOC_SERIE_PEMISION",
            "DOC_SERIE_SUCURSAL", "DOC_PROCESO_FE"]
# Detrás de estas columnas la consulta trae D.* (el registro completo) para el respaldo.
# v1.4: Interactive SQL copia "Filas" separadas por coma y muestra los montos con coma decimal (0,000,30,000): los montos y
# la fecha se piden como texto (30.000, 2026-11-26 10:49:51.879) y una marca '#' AS SATCOM_FIN cierra las columnas
# propias, así se leen por posición aunque D.* (detrás de la marca) venga desarmado. D.* queda tal cual en el respaldo.
MONTOS = {"DOC_BASE_CERO", "DOC_BASE_DIF_CERO", "DOC_BASE_NO_IVA", "DOC_MONTO_IVA", "DOC_PROPINA", "DOC_DESCUENTO"}
MARCA = "SATCOM_FIN"


def _reproceso_web():
    """Reproceso web solo existe en la edicion Escritorio: aqui se pide con aviso claro si falta."""
    try:
        import reproceso_web
    except ImportError:
        raise RuntimeError("Esta funcion usa Reproceso web, que viene en la edicion Escritorio.")
    return reproceso_web


def _sel(c):
    return "CAST(D.%s AS VARCHAR(40)) AS %s" % (c, c) if c in MONTOS or c == "DOC_FECHA" else "D." + c


def columnas_sql():
    return ", ".join(_sel(c) for c in COLUMNAS) + ", '#' AS %s, D.*" % MARCA
HOLGURA_DIAS = 1                                         # se piden filas un día antes y uno después del rango del Excel
MINUTOS_SEGURO = 20                                      # diferencia de hora de cierre para dar la fila por segura
HORAS_MAX = 36                                           # más lejos que esto no es el mismo cheque
TIPO_DOC = "01"                                          # 003-004-01 0000016393: tipo 01 (compra-venta) por defecto

COLS_EXCEL = OrderedDict([
    ("ticket", [r"^(numero|num|nro)_?(de_)?(ticket|cheque|check|chk)", r"ticket|cheque|^chk"]),
    ("suc_pto_ticket", [r"sucursal\+punto", r"sucursal_?\+"]),
    ("rvc", [r"^punto$"]),                             # la primera "Punto" es el nombre del RVC (Bar Cielo SC)
    ("empleado", [r"^empleado"]),
    ("fecha_cierre", [r"fecha_?y_?hora", r"hora_?de_?cierre|cierre"]),
    ("fecha_negocio", [r"fecha_?(de_)?neg"]),
    ("medio", [r"tipo_?de_?medio|medio"]),
    ("importe", [r"^importe", r"total"]),
    ("subtotal", [r"^subtotal"]),
    ("descuento", [r"descuen"]),
    ("sucursal", [r"^sucursal$"]),
    ("punto", [r"^punto$"]),                           # la segunda "Punto" (número), ver _columnas
    ("factura", [r"^factura", r"^numero_?(de_)?factura"]),
    ("comentario", [r"^comentario"]),
])


# ======================================================================= utilidades
def _norm(c):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(c or "")).encode("ascii", "ignore").decode().strip().lower()
    return re.sub(r"\s+", "_", t)


def numero(v):
    """'1.205,000' / '150,00' / '150.5' / 150 -> float (o None). En Bolivia Interactive SQL usa punto de miles y coma
    decimal; un CSV puede venir con punto decimal."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().replace(" ", "")
    if not t or t.upper() == "(NULL)":
        return None
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t):        # '3.919' / '183.461' = miles
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def entero(v):
    n = numero(v)
    return int(n) if n is not None else None


def fecha(v):
    """datetime de: serie de Excel (46336.935), '10/11/2026 22:27', '28/11/2026 10:05 PM', '2026-11-10 22:27:00.000'."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v
    t = str(v).strip()
    if not t or t.upper() == "(NULL)":
        return None
    if re.fullmatch(r"\d{5}(\.\d+)?", t):
        f = float(t)
        if 36526 <= f <= 73051:
            return datetime(1899, 12, 30) + timedelta(days=f)
        return None
    t = re.sub(r"\s+", " ", t.replace("a. m.", "AM").replace("p. m.", "PM").replace("a.m.", "AM").replace("p.m.", "PM"))
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d?):(\d\d)(?::(\d\d))?)?", t)
    if m:
        a, mm, d, h, mi, s = (int(x or 0) for x in m.groups())
        return datetime(a, mm, d, h, mi, s)
    m = re.match(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?: (\d{1,2}):(\d\d)(?::(\d\d))?(?: ?([AaPp])\.?[Mm]\.?)?)?", t)
    if m:
        d, mm, a = int(m.group(1)), int(m.group(2)), int(m.group(3))
        h, mi, s = int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0)
        ap = (m.group(7) or "").upper()
        if ap == "P" and h < 12:
            h += 12
        elif ap == "A" and h == 12:
            h = 0
        try:
            return datetime(a, mm, d, h, mi, s)
        except ValueError:
            return None
    return None


def _nombre(t):
    """'229. Alejandr Vargas' -> 'alejandr vargas'."""
    return re.sub(r"\s+", " ", re.sub(r"^\s*\d+\.?\s*", "", _norm(t).replace("_", " "))).strip()


# ======================================================================= Excel
@dataclass
class Cheque:
    fila: int
    ticket: str
    rvc: str = ""
    empleado: str = ""
    cierre: datetime | None = None
    negocio: datetime | None = None
    medio: str = ""
    importe: float | None = None
    sucursal: str = ""
    punto: str = ""
    factura: str = ""
    comentario: str = ""
    avisos: list = field(default_factory=list)


def hojas_xlsx(ruta):
    """[(nombre, ruta interna)] en el orden del libro (no el de los archivos sheetN.xml)."""
    import zipfile
    with zipfile.ZipFile(ruta) as z:
        wb = z.read("xl/workbook.xml").decode("utf-8", "replace")
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace") if "xl/_rels/workbook.xml.rels" in z.namelist() else ""
    destino = {}
    for m in re.finditer(r"<Relationship\b[^>]*>", rels):
        i = re.search(r'Id="([^"]+)"', m.group(0))
        t = re.search(r'Target="([^"]+)"', m.group(0))
        if i and t:
            destino[i.group(1)] = "xl/" + t.group(1).lstrip("/").replace("xl/", "", 1)
    out = []
    for m in re.finditer(r"<sheet\b[^>]*/?>", wb):
        n = re.search(r'name="([^"]+)"', m.group(0))
        r = re.search(r'r:id="([^"]+)"', m.group(0))
        if n:
            import html
            out.append((html.unescape(n.group(1)), destino.get(r.group(1), "") if r else ""))
    return out


def leer_hoja(ruta, interna):
    """Filas (listas de texto) de una hoja del .xlsx."""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(ruta) as z:
        comp = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(ns + "si"):
                comp.append("".join(t.text or "" for t in si.iter(ns + "t")))
        raiz = ET.fromstring(z.read(interna))
    filas = []
    for fila in raiz.iter(ns + "row"):
        vals = {}
        for c in fila.findall(ns + "c"):
            ref = re.match(r"([A-Z]+)", c.get("r", "A"))
            col = 0
            for ch in ref.group(1):
                col = col * 26 + ord(ch) - 64
            tipo, v = c.get("t"), c.find(ns + "v")
            if tipo == "s" and v is not None:
                txt = comp[int(v.text)]
            elif tipo == "inlineStr":
                txt = "".join(t.text or "" for t in c.iter(ns + "t"))
            else:
                txt = v.text if v is not None else ""
            if re.fullmatch(r"-?\d+\.0+", txt or ""):
                txt = txt.split(".")[0]
            vals[col - 1] = (txt or "").strip()
        if vals:
            filas.append([vals.get(i, "") for i in range(max(vals) + 1)])
        else:
            filas.append([])
    return filas


def _columnas(nombres):
    """{campo: índice}. Hay dos columnas "Punto": la primera (texto, nombre del RVC) y la que va junto a Sucursal."""
    hallado = {}
    puntos = [j for j, n in enumerate(nombres) if n == "punto"]
    for campo, patrones in COLS_EXCEL.items():
        if campo in ("rvc", "punto"):
            continue
        for p in patrones:
            j = next((j for j, n in enumerate(nombres) if n and re.search(p, n) and j not in hallado.values()), None)
            if j is not None:
                hallado[campo] = j
                break
    if len(puntos) >= 2:
        hallado["rvc"], hallado["punto"] = puntos[0], puntos[-1]
    elif puntos:
        suc = hallado.get("sucursal")
        hallado["punto" if suc is not None and puntos[0] > suc else "rvc"] = puntos[0]
    return hallado


def cheques_de_filas(filas):
    cab, cols = None, {}
    for i, f in enumerate(filas[:20]):
        nombres = [_norm(c) for c in f]
        h = _columnas(nombres)
        if "ticket" in h and ("fecha_cierre" in h or "fecha_negocio" in h):
            cab, cols = i, h
            break
    if cab is None:
        raise ValueError("No encontré los encabezados (Número de ticket, Fecha y hora de cierre...) en la hoja.")
    out = []
    for i, f in enumerate(filas[cab + 1:], start=cab + 2):
        g = lambda k: (str(f[cols[k]]).strip() if k in cols and cols[k] < len(f) and f[cols[k]] is not None else "")
        t = re.sub(r"\D", "", g("ticket"))
        if not t:
            continue
        c = Cheque(fila=i, ticket=str(int(t)), rvc=g("rvc"), empleado=g("empleado"), cierre=fecha(g("fecha_cierre")),
                   negocio=fecha(g("fecha_negocio")), medio=g("medio"), importe=numero(g("importe")),
                   sucursal=g("sucursal"), punto=g("punto"), factura=g("factura"), comentario=g("comentario"))
        if not c.cierre and not c.negocio:
            c.avisos.append("sin fecha")
        out.append(c)
    return out


# Orden de columnas de la hoja CHK A CARGAR (para una fila copiada SIN encabezados)
ORDEN_HOJA = ["Punto", "Empleado", "Sucursal+Punto+ticket", "Numero de ticket", "Fecha de negocio",
              "Fecha y hora de cierre", "Tipo de medio", "Importe de pago", "Subtotal de ticket", "Descuento",
              "Sucursal", "Punto", "Factura", "Comentario"]
RE_FECHA_TXT = re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{4}(?:\s+\d{1,2}:\d\d(?::\d\d)?(?:\s?[AaPp]\.?[Mm]\.?)?)?|"
                          r"\b\d{4}-\d\d-\d\d(?:[ T]\d\d?:\d\d(?::\d\d)?)?")


def cheques_de_texto(texto):
    """nuevo v1.2: cheques escritos o pegados a mano (cuando solo hay una captura de la hoja).
    - Filas copiadas de la hoja (tabuladas), con o sin la fila de encabezados.
    - Una línea por cheque: cheque, fecha [hora], importe [sucursal punto] [empleado], p. ej.
          3028 26-11-2026 10:49 30.00 2 5
          cheque 3028, 26/11/2026 22:49, 30,00, suc 2 pto 5, Jose Yer Rodriguez"""
    lineas = [l for l in (texto or "").replace("\r\n", "\n").split("\n") if l.strip()]
    if not lineas:
        return []
    filas = [l.split("\t") for l in lineas]
    if any(len(f) >= 6 for f in filas):                  # copiado de la hoja
        try:
            return cheques_de_filas(filas)
        except ValueError:
            return cheques_de_filas([ORDEN_HOJA] + [f for f in filas if len(f) >= 6])
    out = []
    for i, l in enumerate(lineas, start=1):
        resto = l
        fechas = []
        for m in RE_FECHA_TXT.finditer(l):
            fechas.append(fecha(m.group(0)))
            resto = resto.replace(m.group(0), " ", 1)
        fechas = [f for f in fechas if f]
        cierre = next((f for f in fechas if f.hour or f.minute), None)
        negocio = next((f for f in fechas if not (f.hour or f.minute)), None)
        suc = re.search(r"suc\w*\.?\s*(\d+)", resto, re.I)
        pto = re.search(r"(?:pto|punto)\.?\s*(\d+)", resto, re.I)
        for m in (suc, pto):
            if m:
                resto = resto.replace(m.group(0), " ", 1)
        imp = re.search(r"(?<!\d)(?<!\d[.,])\d+[.,]\d{1,2}(?!\d)(?![.,]\d)", resto)
        if imp:
            resto = resto.replace(imp.group(0), " ", 1)
        ints = re.findall(r"(?<!\d)(?<!\d[.,])\d+(?!\d)(?![.,]\d)", resto)
        if not ints:
            continue
        ticket, libres = ints[0], ints[1:]
        sucursal = suc.group(1) if suc else (libres.pop(0) if libres else "")
        punto = pto.group(1) if pto else (libres.pop(0) if libres else "")
        empleado = re.sub(r"\s+", " ", re.sub(r"(?i)\b(cheque|chk|check|ticket|suc\w*|pto|punto|visa|efectivo|"
                                               r"mastercard|tarjeta)\b|[\d,.;:]+", " ", resto)).strip()
        c = Cheque(fila=i, ticket=str(int(ticket)), cierre=cierre, negocio=negocio or (cierre.replace(hour=0, minute=0) if cierre else None),
                   importe=numero(imp.group(0)) if imp else None, sucursal=sucursal, punto=punto,
                   empleado=empleado if len(empleado) >= 4 else "")
        if not (cierre or negocio):
            c.avisos.append("sin fecha")
        out.append(c)
    return out


AVISO_TEXTO = ""   # ultimo aviso de codificacion de leer_texto (vacio si el archivo se leyo bien)
_MOJIBAKE = re.compile("Ã[\u00a0-\u00bf]|Â[\u00a0-\u00bf]|â€")


def leer_texto(ruta):
    """Texto de un CSV/TXT de Micros. Las exportaciones de Interactive SQL (ISL) suelen salir en ANSI (cp1252) y no en UTF-8:
    con errors='replace' las ñ y las tildes se vuelven '?' y el cruce por nombre falla sin avisar. Aquí se prueba UTF-8 estricto,
    luego UTF-16 (BOM) y por último cp1252, y se deja el motivo en AVISO_TEXTO (también cuando hay doble codificación)."""
    global AVISO_TEXTO
    AVISO_TEXTO = ""
    with open(ruta, "rb") as fh:
        b = fh.read()
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        AVISO_TEXTO = "El archivo está en UTF-16: se convirtió; guardarlo como UTF-8 evita sorpresas."
        return b.decode("utf-16", "replace")
    try:
        txt = b.decode("utf-8-sig")
    except UnicodeDecodeError:
        AVISO_TEXTO = ("El archivo no está en UTF-8 (probable exportación ISL en ANSI/cp1252): se leyó como cp1252. "
                       "Revisar tildes y ñ; en Interactive SQL exportar con codificación UTF-8.")
        return b.decode("cp1252", "replace")
    if _MOJIBAKE.search(txt):
        AVISO_TEXTO = ("El texto trae secuencias tipo 'Ã±' o 'Ã³': el archivo se guardó con doble codificación "
                       "(UTF-8 leído como ANSI). Exportar de nuevo desde ISL con la codificación correcta.")
    elif "\ufffd" in txt:
        AVISO_TEXTO = "El archivo trae caracteres no válidos (�): probablemente se perdieron tildes o ñ al exportar."
    return txt


def leer_excel(ruta, hoja=None):
    """(nombre de hoja, [Cheque]). Si no se dice la hoja, toma la de 'CHK A CARGAR' (o la que tenga 'cargar' / 'chk')."""
    if not ruta.lower().endswith((".xlsx", ".xlsm")):
        txt = leer_texto(ruta)
        sep = max(("\t", ";", ","), key=txt.split("\n")[0].count)
        return os.path.basename(ruta), cheques_de_filas(list(csv.reader(txt.splitlines(), delimiter=sep)))
    hs = hojas_xlsx(ruta)
    if not hs:
        raise ValueError("El Excel no tiene hojas.")
    elegida = None
    if hoja:
        elegida = next((h for h in hs if h[0].strip().lower() == hoja.strip().lower()), None)
    elegida = elegida or next((h for h in hs if re.search(r"chk.*cargar|cargar.*mysatcom", h[0], re.I)), None) \
        or next((h for h in hs if re.search(r"chk|cargar", h[0], re.I)), None) or hs[0]
    return elegida[0], cheques_de_filas(leer_hoja(ruta, elegida[1]))


# ======================================================================= Micros
def _rango(cheques):
    fs = [c.cierre or c.negocio for c in cheques if (c.cierre or c.negocio)]
    if not fs:
        return None, None
    return (min(fs) - timedelta(days=HOLGURA_DIAS)).date(), (max(fs) + timedelta(days=HOLGURA_DIAS + 1)).date()


def sql_micros(cheques, commit=True):
    """Consulta para Interactive SQL (SQL Anywhere). Solo lectura; el COMMIT final suelta los bloqueos de lectura."""
    nums = sorted({c.ticket for c in cheques}, key=int)
    if not nums:
        raise ValueError("No hay cheques.")
    desde, hasta = _rango(cheques)
    L = ["-- Centro de herramientas SatcomLa - micros_carga %s - %s" % (VERSION, datetime.now().strftime("%d/%m/%Y %H:%M")),
         "-- Solo lectura: %d cheque(s). Copia el resultado (con encabezados) y pégalo en la herramienta." % len(nums),
         "SELECT %s" % columnas_sql(),
         "FROM %s D" % TABLA,
         "WHERE DOC_CHECK_NUM IN (%s)" % ", ".join("'%s'" % n for n in nums)]
    if desde:
        L.append("  AND DOC_FECHA >= '%s' AND DOC_FECHA < '%s'" % (desde.isoformat(), hasta.isoformat()))
    L.append("ORDER BY DOC_CHECK_NUM, DOC_FECHA;")
    if commit:
        L.append("COMMIT;")
    return "\n".join(L) + "\n"


def filas_de_pegado(texto):
    """[dict columna -> valor] del texto pegado desde Interactive SQL (tabulado) o de un CSV (; o ,).
    Con encabezados (DOC_...) se usan; sin encabezados se asume el orden de COLUMNAS (el de sql_micros)."""
    lineas = [l for l in (texto or "").replace("\r\n", "\n").split("\n") if l.strip()]
    if not lineas:
        return []
    prim = lineas[0]
    sep = "\t" if "\t" in prim else (";" if prim.count(";") >= prim.count(",") and ";" in prim else ",")
    filas = list(csv.reader(lineas, delimiter=sep))
    cab = [c.strip().strip('"').upper() for c in filas[0]]
    con_cab = any(c.startswith("DOC_") for c in cab)
    datos = filas[1:] if con_cab else filas
    lineas_datos = lineas[1:] if con_cab else lineas
    if con_cab and cab and cab[0] in ("", "#"):          # encabezado con la columna del número de fila
        cab = cab[1:]
        datos = [f[1:] for f in datos]
    out = []
    for f, linea in zip(datos, lineas_datos):
        if not any(x.strip() for x in f):
            continue
        if con_cab:
            cols = cab
        else:
            n = len(COLUMNAS)
            if len(f) > n + 1 and f[n].strip() != "#" and f[n + 1].strip() == "#":
                f = f[1:]                                # pegado con el número de fila de la grilla
            elif len(f) > 3 and fecha(f[3]) and not fecha(f[2]) and not (len(f) > n and f[n].strip() == "#"):
                f = f[1:]
            cols = COLUMNAS + [MARCA] + ["COL_%d" % (j + 1) for j in range(len(COLUMNAS) + 1, len(f))]
        if MARCA in cols:                                # v1.4: lo de después de la marca (D.*) solo vale si no
            k = cols.index(MARCA)                        # se desarmó (tabulado); con comas queda en el respaldo
            if k < len(f) and f[k].strip() == "#" and sep == ",":
                cols = cols[:k + 1]
        d = {}
        for j, c in enumerate(cols):
            if c and c not in d:                         # D.* repite las columnas pedidas: vale la primera
                d[c] = f[j].strip() if j < len(f) else ""
        d["_LINEA"] = linea
        d["_CAB"] = lineas[0] if con_cab else ""
        out.append(d)
    return out


CONFIG_SENDER = r"C:\MySatcom\Servicios\MySatcomSender\mysatcom.sender.service.exe.config"


def _cadena(cs):
    """'DSN=micros;UID=dba;PWD=x' -> {'dsn':..., 'usuario':..., 'clave':...}."""
    d = {}
    for parte in re.split(r";(?=(?:[^{}]|\{[^}]*\})*$)", cs or ""):
        if "=" not in parte:
            continue
        k, v = parte.split("=", 1)
        k, v = k.strip().lower().replace(" ", ""), v.strip().strip("{}")
        if k in ("dsn", "datasource", "datasourcename"):
            d.setdefault("dsn", v)
        elif k in ("uid", "userid", "user", "usuario"):
            d.setdefault("usuario", v)
        elif k in ("pwd", "password", "clave"):
            d.setdefault("clave", v)
    return d


LLAVES_SENDER = {"db_servidor": "dsn", "db_user": "usuario", "db_pwd": "clave", "dbschema": "esquema",
                 "tabla_actualizar": "tabla", "campo_actualizar": "campo", "campo_filtrar": "filtro"}
# Lo que el sender usa para marcar (visto en su config): dba.DOCUMENTO, DOC_PROCESO_FE, filtro DOC_ID
RELANZAR = {"esquema": "DBA", "tabla": "DOCUMENTO", "campo": "DOC_PROCESO_FE", "filtro": "DOC_ID"}


def _ident(v, defecto):
    v = str(v or "").strip()
    return v if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", v) else defecto


def aplicar_config(c):
    """v1.5: toma del config del sender la tabla, el campo que se marca y el filtro (solo nombres válidos)."""
    for k in RELANZAR:
        RELANZAR[k] = _ident(c.get(k), RELANZAR[k])
    return dict(RELANZAR)


GUIA_ENTRAR = """Cómo entrar a la base de Micros (en el servidor del cliente, por AnyDesk):
1. Usuario y clave: C:\\MySatcom\\Servicios\\MySatcomSender\\mysatcom.sender.service.exe.config
   (DB_SERVIDOR = nombre del ODBC, DB_USER, DB_PWD).
2. Abre SQL Central (SQL Anywhere 17) > Connect:
   Authentication: Database · User ID: DB_USER · Password: DB_PWD
   Action: Connect with an ODBC Data Source · ODBC Data Source name: DB_SERVIDOR (Micros) > Connect.
3. Queda "micros - DBA" (sqlMICROSV5). Abre Interactive SQL desde ahí.
4. Pega la consulta de esta herramienta y ejecútala (F5 / botón ▶). NO corras SELECT * sin WHERE: trae toda la
   tabla (183.000 filas) y deja bloqueos.
5. En Results: clic derecho > Copy Data > Rows (con encabezados si se puede) y pégalo aquí.
6. Para relanzar, pega relanzar_micros.sql y ejecútalo. En History el UPDATE debe decir "Update counts: 1".
   El servicio lo toma en ~1 minuto y vuelve a dejar el campo en 1: la prueba final es verlo en mySatcom."""


def leer_config_sender(ruta=CONFIG_SENDER):
    """nuevo v1.3: [dict(nombre, dsn, usuario, clave)] de las cadenas de conexión y appSettings del config del sender de
    Micros (allá están el usuario y la clave del Sybase). La clave solo se usa en memoria: no se guarda."""
    import xml.etree.ElementTree as ET
    raiz = ET.parse(ruta).getroot()
    out = []
    for add in raiz.iter("add"):
        cs = add.get("connectionString")
        if cs:
            d = _cadena(cs)
            if d.get("dsn") or d.get("usuario"):
                out.append(dict(d, nombre=add.get("name") or "connectionString"))
    sueltos, sender = {}, {}
    for add in raiz.iter("add"):                         # v1.5: llaves exactas del sender de Micros (video 01/12/2026)
        k, v = (add.get("key") or "").lower(), add.get("value") or ""
        if k in LLAVES_SENDER:
            sender[LLAVES_SENDER[k]] = v
    for add in raiz.iter("add"):
        k, v = (add.get("key") or "").lower(), add.get("value") or ""
        if not k or k in LLAVES_SENDER or re.search(r"fesi|ftp|smtp|mail|correo", k):
            continue                                     # credenciales de otras cosas (FTP de FESI...) no son de la BD
        if "=" in v and ";" in v:
            d = _cadena(v)
            if d.get("dsn") or d.get("usuario"):
                out.append(dict(d, nombre=add.get("key")))
                continue
        if re.search(r"dsn|odbc", k):
            sueltos.setdefault("dsn", v)
        elif re.search(r"usuario|user|uid", k):
            sueltos.setdefault("usuario", v)
        elif re.search(r"clave|password|pwd|pass", k):
            sueltos.setdefault("clave", v)
    if sender.get("dsn") or sender.get("usuario"):
        sender.setdefault("dsn", "Micros")
        out.insert(0, dict(sender, nombre="sender (DB_SERVIDOR / DB_USER / DB_PWD)"))
    elif sueltos.get("dsn") or sueltos.get("usuario"):
        sueltos.setdefault("dsn", "Micros")              # Micros trae el DSN de sistema "Micros"
        out.append(dict(sueltos, nombre="appSettings"))
    if out and sender:
        for k in ("esquema", "tabla", "campo", "filtro"):
            if sender.get(k):
                out[0][k] = sender[k]
    out.sort(key=lambda d: 0 if d["nombre"].startswith("sender") else
             (1 if re.search(r"micros", d.get("dsn", "") + d.get("nombre", ""), re.I) else 2))
    return out


def filas_de_odbc(cheques, dsn, usuario="", clave="", espera=15):
    """Consulta directa por ODBC (SQL Anywhere). Solo lectura: termina con rollback/commit para soltar bloqueos."""
    import pyodbc
    dsn = str(dsn or "").strip()
    if not dsn or re.search(r"[;={}]", dsn):
        raise ValueError("Escribe el nombre del DSN de ODBC de Micros (ej. micros).")
    partes = ["DSN=%s" % dsn]
    if usuario:
        partes.append("UID=%s" % usuario)
    if clave:
        partes.append("PWD={%s}" % clave.replace("}", "}}"))
    cn = pyodbc.connect(";".join(partes) + ";", autocommit=False, timeout=espera)
    try:
        cur = cn.cursor()
        nums = sorted({c.ticket for c in cheques}, key=int)
        desde, hasta = _rango(cheques)
        sql = "SELECT %s FROM %s D WHERE DOC_CHECK_NUM IN (%s)" % (columnas_sql(), TABLA, ", ".join("?" * len(nums)))
        args = list(nums)
        if desde:
            sql += " AND DOC_FECHA >= ? AND DOC_FECHA < ?"
            args += [datetime.combine(desde, datetime.min.time()), datetime.combine(hasta, datetime.min.time())]
        cur.execute(sql + " ORDER BY DOC_CHECK_NUM, DOC_FECHA", args)
        nombres = [d[0].upper() for d in cur.description]
        out = []
        for r in cur.fetchall():
            d = {}
            for n, v in zip(nombres, r):
                d.setdefault(n, "" if v is None else (v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else v))
            out.append(d)
        return out
    finally:
        try:
            cn.rollback()
        finally:
            cn.close()


@dataclass
class Documento:
    doc_id: str
    check: str
    fecha: datetime | None
    empleado: str
    rvc: str
    total: float | None
    anulada: bool
    cuf: str
    url: str
    numero: str
    nit: str
    crudo: dict
    proceso_fe: int | None = None
    numero_url: str = ""


def monto(v):
    """v1.4: un monto pedido como texto viene con punto decimal ('30.000' = 30); el que muestra Interactive SQL trae
    coma decimal ('30,000' / '1.205,000')."""
    t = str(v if v is not None else "").strip()
    if re.fullmatch(r"-?\d+\.\d+", t):
        return float(t)
    return numero(v)


def total_doc(r):
    vals = [monto(r.get(k)) for k in ("DOC_BASE_CERO", "DOC_BASE_DIF_CERO", "DOC_BASE_NO_IVA")]
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


def datos_url(url):
    """De la URL del QR de SIAT: dict(numero, cuf, nit)."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(str(url or "").strip()).query)
    g = lambda k: (q.get(k) or [""])[0].strip()
    return dict(numero=g("numero"), cuf=g("cuf"), nit=g("nit"))


def documento(r):
    r = {str(k).upper(): v for k, v in r.items()}
    u = str(r.get("DOC_URL") or "")
    u = "" if u.upper() == "(NULL)" else u
    d = datos_url(u)
    cuf = str(r.get("DOC_CLAVE_ACCESO") or "").strip()
    cuf = "" if cuf.upper() == "(NULL)" else cuf
    chk = entero(r.get("DOC_CHECK_NUM"))
    num = entero(r.get("DOC_NUM"))                       # Julian: DOC_NUM es el número de la factura
    return Documento(doc_id=str(entero(r.get("DOC_ID")) or r.get("DOC_ID") or ""), check=str(chk) if chk is not None else "",
                     fecha=fecha(r.get("DOC_FECHA")), empleado=str(r.get("DOC_TRANS_EMPLOYEE") or ""),
                     rvc=str(entero(r.get("DOC_RVC")) or ""), total=total_doc(r),
                     anulada=(entero(r.get("DOC_ANULADA")) or 0) != 0, cuf=cuf or d["cuf"], url=u,
                     numero=str(num) if num else d["numero"], nit=d["nit"], crudo=r,
                     proceso_fe=entero(r.get("DOC_PROCESO_FE")), numero_url=d["numero"])


@dataclass
class Cruce:
    cheque: Cheque
    doc: Documento | None = None
    estado: str = ""                                     # encontrado | dudoso | no_micros | sin_factura
    motivo: str = ""
    candidatos: int = 0
    web: str = ""                                        # ya_esta | falta | (vacío = no revisado) | error
    web_detalle: str = ""

    @property
    def completo(self):
        if not (self.doc and self.doc.numero):
            return ""
        s, p = entero(self.cheque.sucursal), entero(self.cheque.punto)
        if s is None or p is None:
            return ""
        return "%03d-%03d-%s%010d" % (s, p, TIPO_DOC, int(self.doc.numero))


def _puntaje(ch, d):
    """(apto, puntaje, explicación). Menor puntaje = mejor."""
    ref = ch.cierre or ch.negocio
    if not d.fecha or not ref:
        return False, 1e9, "sin fecha"
    minutos = abs((d.fecha - ref).total_seconds()) / 60.0
    if ch.cierre is None:                                # solo fecha de negocio: mismo día o madrugada siguiente
        minutos = 0 if d.fecha.date() == ref.date() or (d.fecha - ref) < timedelta(hours=30) and d.fecha >= ref else minutos
    if minutos > HORAS_MAX * 60:
        return False, 1e9, "otra fecha"
    p, notas = minutos, ["%.0f min" % minutos]
    if ch.empleado:
        e1, e2 = _nombre(ch.empleado), _nombre(d.empleado)
        if e1 and e2 and (e1 in e2 or e2 in e1 or e1.split()[0] == e2.split()[0]):
            p -= 30
            notas.append("mismo empleado")
        elif e2:
            p += 60
            notas.append("otro empleado")
    if ch.importe is not None and d.total is not None:
        if abs(ch.importe - d.total) < 0.05:
            p -= 30
            notas.append("mismo importe")
        else:
            p += 15
            notas.append("importe %.2f" % d.total)
    if d.anulada:
        p += 120
        notas.append("ANULADA")
    return True, p, ", ".join(notas)


def cruzar(cheques, filas):
    docs = [documento(r) for r in filas]
    por_check = {}
    for d in docs:
        por_check.setdefault(d.check, []).append(d)
    out = []
    for ch in cheques:
        cand = []
        for d in por_check.get(ch.ticket, []):
            ok, p, nota = _puntaje(ch, d)
            if ok:
                cand.append((p, nota, d))
        cand.sort(key=lambda x: x[0])
        c = Cruce(cheque=ch, candidatos=len(cand))
        if not cand:
            c.estado = "no_micros"
            c.motivo = "Micros no tiene el cheque %s cerca del %s" % (ch.ticket, _f(ch.cierre or ch.negocio))
        else:
            p, nota, d = cand[0]
            c.doc = d
            segundo = cand[1][0] if len(cand) > 1 else None
            seguro = (abs((d.fecha - (ch.cierre or ch.negocio)).total_seconds()) <= MINUTOS_SEGURO * 60 if ch.cierre else True) \
                and (segundo is None or segundo - p >= 20) and not d.anulada
            c.estado = "encontrado" if seguro else "dudoso"
            c.motivo = nota + ("" if seguro else " (revisa: %d fila(s) posibles)" % len(cand))
            if not d.numero:
                c.estado, c.motivo = "sin_factura", nota + "; la fila no tiene número de factura (no se facturó)"
            elif d.numero_url and d.numero_url.lstrip("0") != d.numero.lstrip("0"):
                c.motivo += "; OJO: DOC_NUM %s y la URL dice %s" % (d.numero, d.numero_url)
            if d.proceso_fe == 0:
                c.motivo += "; DOC_PROCESO_FE ya está en 0 (relanzado o pendiente)"
        out.append(c)
    return out


def _f(d):
    return d.strftime("%d/%m/%Y %H:%M") if d else "?"


# ======================================================================= mySatcom (misma receta que Reproceso web)
def revisar_web(cruces, cli, log=print):
    """Busca en mySatcom cada número encontrado. cli = reproceso_web.ClienteWeb ya ingresado."""
    for c in cruces:
        if not (c.doc and c.doc.numero):
            continue
        ref = c.doc.fecha or c.cheque.cierre or c.cheque.negocio
        desde, hasta = ref - timedelta(days=1), ref + timedelta(days=1)
        try:
            filas = cli.buscar(c.doc.numero, desde, hasta, completo=c.completo)
        except Exception as ex:                         # noqa: BLE001 - se informa por fila
            c.web, c.web_detalle = "error", str(ex)[:160]
            log("  %s: error en la web: %s" % (c.doc.numero, ex))
            continue
        s, p = entero(c.cheque.sucursal), entero(c.cheque.punto)
        mias = [f for f in filas if _misma_serie(f.get("numero"), s, p, c.doc.numero)]
        if mias:
            f = mias[0]
            c.web, c.web_detalle = "ya_esta", "%s %s" % (f.get("numero"), f.get("estado") or "")
        else:
            c.web = "falta"
            otros = ", ".join(sorted({f.get("numero", "") for f in filas})[:4])
            c.web_detalle = "no está en %s entre %s y %s%s" % (
                c.completo or c.doc.numero, desde.strftime("%d/%m/%Y"), hasta.strftime("%d/%m/%Y"),
                ("; con ese número hay: " + otros) if otros else "")
        log("  %s -> %s" % (c.completo or c.doc.numero, "ya está" if c.web == "ya_esta" else "FALTA en mySatcom"))
    return cruces


def _misma_serie(completo, suc, pto, num):
    g = [int(x) for x in re.findall(r"\d+", str(completo or ""))]
    if len(g) < 3:
        return False
    ultimo = str(g[-1])
    mismo_num = int(num) == g[-1] or re.fullmatch(r"\d{1,2}0+%s" % int(num), ultimo) is not None
    return mismo_num and (suc is None or g[0] == suc) and (pto is None or g[1] == pto)


# ======================================================================= relanzar (DOC_PROCESO_FE 1 -> 0)
def para_relanzar(cruces, incluir_dudosos=False):
    """(elegidos, avisos). Si ya se revisó la web, solo los que FALTAN en mySatcom."""
    revisada = any(c.web for c in cruces)
    elegidos, avisos = [], []
    for c in cruces:
        d = c.doc
        if not d:
            continue
        nombre = "cheque %s (fila %s)" % (c.cheque.ticket, c.cheque.fila)
        if c.estado == "sin_factura":
            avisos.append("%s: sin número de factura en Micros, no se relanza" % nombre)
        elif c.estado == "dudoso" and not incluir_dudosos:
            avisos.append("%s: hay varias filas posibles, revísalo a mano (DOC_ID %s)" % (nombre, d.doc_id))
        elif d.anulada:
            avisos.append("%s: la factura %s está ANULADA en Micros" % (nombre, d.numero))
        elif revisada and c.web != "falta":
            if c.web == "ya_esta":
                avisos.append("%s: la factura %s ya está en mySatcom" % (nombre, d.numero))
            else:
                avisos.append("%s: no se pudo revisar en mySatcom (%s)" % (nombre, c.web_detalle or c.web))
        elif d.proceso_fe == 0:
            avisos.append("%s: DOC_PROCESO_FE ya está en 0 (DOC_ID %s): espera a que el servicio lo mande" % (nombre, d.doc_id))
        elif not re.fullmatch(r"\d+", d.doc_id or ""):
            avisos.append("%s: DOC_ID no válido (%r)" % (nombre, d.doc_id))
        else:
            elegidos.append(c)
    if not revisada and elegidos:
        avisos.insert(0, "Todavía no se revisó en mySatcom: revisa antes para no relanzar algo que ya está.")
    return elegidos, avisos


def sql_relanzar(elegidos, cfg=None):
    """Script para Interactive SQL: DOC_PROCESO_FE de 1 a 0 por DOC_ID (con cheque y valor actual como seguro)."""
    if not elegidos:
        raise ValueError("No hay documentos para relanzar.")
    ids = [c.doc.doc_id for c in elegidos]
    r = dict(RELANZAR, **(cfg or {}))
    tabla = '"%s"."%s"' % (_ident(r.get("esquema"), "DBA"), _ident(r.get("tabla"), "DOCUMENTO"))
    campo = _ident(r.get("campo"), "DOC_PROCESO_FE")
    filtro = "DOC_ID"                                    # el valor que se pone es DOC_ID: otro filtro no aplica
    L = ["-- Centro de herramientas SatcomLa - micros_carga %s - %s" % (VERSION, datetime.now().strftime("%d/%m/%Y %H:%M")),
         "-- RELANZAR %d documento(s) de Micros: %s 1 -> 0 (lo mismo que F2 a mano)." % (len(elegidos), campo),
         "-- Respaldo del registro completo: respaldo_micros.txt en la misma carpeta.",
         "-- En History cada UPDATE debe decir 'Update counts: 1'. Si dice 0, ese documento ya no estaba en 1: no se tocó."]
    for c in elegidos:
        d = c.doc
        L.append("-- cheque %s  factura %s  %s  %s  %s" % (d.check, d.numero, c.completo, _f(d.fecha), d.empleado))
        L.append("UPDATE %s SET %s = 0 WHERE %s = %s AND DOC_CHECK_NUM = '%s' AND %s = 1;"
                 % (tabla, campo, filtro, int(d.doc_id), int(d.check), campo))
    L.append("COMMIT;")
    L.append("-- Verificación: en 0 = todavía no lo toma el servicio; vuelve a 1 en ~1 minuto. La prueba final es mySatcom.")
    L.append("SELECT DOC_ID, DOC_NUM, DOC_CHECK_NUM, DOC_FECHA, %s FROM %s WHERE DOC_ID IN (%s);"
             % (campo, tabla, ", ".join(str(int(i)) for i in ids)))
    L.append("COMMIT;")
    return "\n".join(L) + "\n"


def respaldo_txt(cruces):
    """Todo el registro de DOCUMENTO de cada cheque encontrado (campo = valor) y la línea tal como se pegó."""
    L = ["Respaldo de Micros (DBA.DOCUMENTO) - micros_carga %s - %s" % (VERSION, datetime.now().strftime("%d/%m/%Y %H:%M")), ""]
    for c in cruces:
        if not c.doc:
            continue
        d = c.doc
        L.append("=" * 78)
        L.append("Fila Excel %s | cheque %s | factura %s %s | DOC_ID %s | %s" % (
            c.cheque.fila, d.check, d.numero, c.completo, d.doc_id, ETIQUETA.get(c.estado, c.estado)))
        L.append("-" * 78)
        for k, v in d.crudo.items():
            if not k.startswith("_"):
                L.append("%-28s %s" % (k, v))
        if d.crudo.get("_LINEA"):
            L.append("")
            if d.crudo.get("_CAB"):
                L.append("[encabezado pegado] " + d.crudo["_CAB"])
            L.append("[línea pegada]      " + d.crudo["_LINEA"])
        L.append("")
    return "\n".join(L) + "\n"


def escribir_relanzar(cruces, elegidos, carpeta):
    sql = sql_relanzar(elegidos)
    with open(os.path.join(carpeta, "relanzar_micros.sql"), "w", encoding="utf-8") as f:
        f.write(sql)
    with open(os.path.join(carpeta, "respaldo_micros.txt"), "w", encoding="utf-8") as f:
        f.write(respaldo_txt(cruces))
    with open(os.path.join(carpeta, "relanzados.jsonl"), "a", encoding="utf-8") as f:
        for c in elegidos:
            f.write(json.dumps(dict(cuando=datetime.now().isoformat(timespec="seconds"), doc_id=c.doc.doc_id,
                                    cheque=c.doc.check, factura=c.doc.numero, comprobante=c.completo), ensure_ascii=False) + "\n")
    return sql


# ======================================================================= salida
ETIQUETA = {"encontrado": "En Micros", "dudoso": "En Micros (revisar)", "no_micros": "No está en Micros",
            "sin_factura": "Sin factura en Micros"}
ETIQUETA_WEB = {"ya_esta": "Ya está en mySatcom", "falta": "FALTA en mySatcom", "error": "Error web", "": "Sin revisar"}
CAMPOS_SALIDA = ["Fila Excel", "Ticket", "Punto", "Empleado", "Cierre", "Importe", "Sucursal", "Punto venta",
                 "Micros", "Detalle Micros", "DOC_ID", "Fecha Micros", "Empleado Micros", "Total Micros", "Factura",
                 "Comprobante", "CUF", "mySatcom", "Detalle mySatcom"]


def fila_salida(c):
    d = c.doc
    return [c.cheque.fila, c.cheque.ticket, c.cheque.rvc, c.cheque.empleado, _f(c.cheque.cierre or c.cheque.negocio),
            "" if c.cheque.importe is None else "%.2f" % c.cheque.importe, c.cheque.sucursal, c.cheque.punto,
            ETIQUETA.get(c.estado, c.estado), c.motivo, d.doc_id if d else "", _f(d.fecha) if d else "",
            d.empleado if d else "", "" if not d or d.total is None else "%.2f" % d.total, d.numero if d else "",
            c.completo, d.cuf if d else "", ETIQUETA_WEB.get(c.web, c.web), c.web_detalle]


def resumen(cruces):
    n = lambda e: sum(1 for c in cruces if c.estado == e)
    w = lambda e: sum(1 for c in cruces if c.web == e)
    L = ["%d cheque(s): %d en Micros, %d por revisar, %d sin factura, %d no están en Micros." % (
        len(cruces), n("encontrado"), n("dudoso"), n("sin_factura"), n("no_micros"))]
    if any(c.web for c in cruces):
        L.append("mySatcom: %d ya están, %d faltan, %d con error." % (w("ya_esta"), w("falta"), w("error")))
    for c in cruces:
        L.append("  fila %s  cheque %s  %s  -> %s%s%s" % (
            c.cheque.fila, c.cheque.ticket, _f(c.cheque.cierre or c.cheque.negocio), ETIQUETA.get(c.estado, c.estado),
            (" factura %s (%s)" % (c.doc.numero, c.completo)) if c.doc and c.doc.numero else "",
            (" | " + ETIQUETA_WEB.get(c.web, c.web)) if c.web else ""))
    return "\n".join(L)


def carpeta_salida(base=None):
    raiz = base or os.path.join(os.path.dirname(os.path.abspath(__file__)), "micros_carga")
    d = os.path.join(raiz, datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(d, exist_ok=True)
    return d


def escribir(cruces, carpeta, sql="", origen=""):
    with open(os.path.join(carpeta, "resultado.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(CAMPOS_SALIDA)
        for c in cruces:
            w.writerow(fila_salida(c))
    with open(os.path.join(carpeta, "resumen.txt"), "w", encoding="utf-8") as f:
        f.write("micros_carga %s - %s\n%s\n\n%s\n" % (VERSION, datetime.now().strftime("%d/%m/%Y %H:%M"), origen, resumen(cruces)))
    if sql:
        with open(os.path.join(carpeta, "consulta_micros.sql"), "w", encoding="utf-8") as f:
            f.write(sql)
    if any(c.doc for c in cruces):
        with open(os.path.join(carpeta, "respaldo_micros.txt"), "w", encoding="utf-8") as f:
            f.write(respaldo_txt(cruces))
    faltan = [c for c in cruces if c.web == "falta" or (not c.web and c.estado == "encontrado")]
    with open(os.path.join(carpeta, "para_cargar.json"), "w", encoding="utf-8") as f:
        json.dump([dict(fila=c.cheque.fila, ticket=c.cheque.ticket, doc_id=c.doc.doc_id, factura=c.doc.numero,
                        comprobante=c.completo, cuf=c.doc.cuf, nit=c.doc.nit, fecha=_f(c.doc.fecha),
                        total=c.doc.total, revisado_web=bool(c.web)) for c in faltan if c.doc],
                  f, ensure_ascii=False, indent=2)
    return carpeta


# ======================================================================= consola
def main(argv=None):
    ap = argparse.ArgumentParser(description="Cheques de Micros que no llegaron a mySatcom (solo lectura).")
    ap.add_argument("--excel", help="Excel de revisión (hoja CHK A CARGAR A MYSATCOM) o CSV")
    ap.add_argument("--hoja", help="Nombre de la hoja (por defecto la de 'CHK A CARGAR')")
    ap.add_argument("--cheques", help="Sin Excel: cheques a mano, uno por línea o separados por ';' "
                                      "(ej. \"3028 26-11-2026 10:49 30.00 2 5\")")
    ap.add_argument("--sql", action="store_true", help="Imprime la consulta para Interactive SQL y termina")
    ap.add_argument("--resultado", help="Archivo con el resultado pegado de Interactive SQL (o CSV exportado)")
    ap.add_argument("--dsn", help="DSN de ODBC de Micros para consultar directo")
    ap.add_argument("--usuario", default="", help="Usuario de la base de Micros (DSN)")
    ap.add_argument("--salida", help="Carpeta de salida")
    ap.add_argument("--relanzar", action="store_true", help="Arma también relanzar_micros.sql (DOC_PROCESO_FE 1 -> 0)")
    a = ap.parse_args(argv)
    if not a.excel and not a.cheques:
        return gui()
    if a.cheques:
        hoja, cheques = "a mano", cheques_de_texto(a.cheques.replace(";", "\n"))
    else:
        hoja, cheques = leer_excel(a.excel, a.hoja)
    print("Hoja '%s': %d cheque(s)" % (hoja, len(cheques)))
    if AVISO_TEXTO:
        print("AVISO: " + AVISO_TEXTO)
    sql = sql_micros(cheques)
    if a.sql:
        print(sql)
        return 0
    if a.resultado:
        filas = filas_de_pegado(leer_texto(a.resultado))
        if AVISO_TEXTO:
            print("AVISO: " + AVISO_TEXTO)
    elif a.dsn:
        filas = filas_de_odbc(cheques, a.dsn, a.usuario, getpass.getpass("Clave de %s (vacío = sin clave): " % a.dsn))
    else:
        print(sql)
        print("Corre la consulta en Interactive SQL y vuelve con --resultado archivo.txt (o usa --dsn).")
        return 0
    cruces = cruzar(cheques, filas)
    d = escribir(cruces, carpeta_salida(a.salida), sql, "Excel: %s (hoja %s)" % (a.excel, hoja))
    print(resumen(cruces))
    if a.relanzar:
        elegidos, avisos = para_relanzar(cruces)
        for x in avisos:
            print("  aviso: " + x)
        if elegidos:
            try:
                import satcom_sesion
                satcom_sesion.exigir_escritura("armar el relanzamiento de Micros")
            except ImportError:
                pass
            escribir_relanzar(cruces, elegidos, d)
            print("relanzar_micros.sql: %d documento(s). Córrelo en Interactive SQL de Micros." % len(elegidos))
    print("\nResultado en %s" % d)
    return 0


# ======================================================================= ventana
def gui():
    import threading
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                                   QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                                   QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)
    try:
        import satcom_theme as ST
    except Exception:
        ST = None
    app = QApplication.instance() or QApplication(sys.argv)
    QSS = """
    QWidget { font-size: 13px; }
    #titulo { font-size: 26px; font-weight: 600; }
    #suave { color: gray; }
    QPlainTextEdit { font-family: Consolas, 'Cascadia Mono', monospace; font-size: 12px; }
    """
    if ST:
        ST.preparar(app)
        app.setStyleSheet(ST.hoja(QSS))
    else:
        app.setStyleSheet(QSS)

    class Puente(QObject):
        linea = Signal(str)
        fin = Signal()

    def boton(texto, fn, tipo="secundario"):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _=False: fn())
        return b

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Cheques de Micros a mySatcom  v%s" % VERSION)
            self.cheques, self.cruces, self.hoja, self.sql = [], [], "", ""
            self.puente = Puente()
            self.puente.linea.connect(self.log)
            self.puente.fin.connect(self.pintar)
            w = QWidget()
            self.setCentralWidget(w)
            col = QVBoxLayout(w)
            col.setContentsMargins(28, 20, 28, 14)
            col.addWidget(QLabel("Cheques de Micros a mySatcom", objectName="titulo"))
            col.addWidget(QLabel("Hoja \"CHK A CARGAR A MYSATCOM\" -> consulta a DOCUMENTO de Micros -> elige la fila del "
                                 "cheque (fecha, empleado, importe) -> número de factura y CUF -> revisa si ya está en "
                                 "mySatcom -> respaldo y script para relanzar (DOC_PROCESO_FE 1 -> 0) que corres en Micros.", objectName="suave", wordWrap=True))
            f = QHBoxLayout()
            self.e_excel = QLineEdit(placeholderText="Excel de revisión (39.Revision SIAT ... .xlsx)")
            f.addWidget(self.e_excel, 1)
            f.addWidget(boton("Excel…", self.elegir_excel))
            f.addWidget(boton("Leer", self.leer, "primario"))
            col.addLayout(f)
            self.t_manual = QPlainTextEdit(placeholderText="Sin Excel (solo una captura): escribe o pega los cheques, uno por "
                                           "línea: cheque fecha hora importe sucursal punto   ej. 3028 26-11-2026 10:49 30.00 2 5")
            self.t_manual.setMaximumHeight(64)
            col.addWidget(self.t_manual)
            tabs = QTabWidget()
            # --- Micros: pegar
            t1 = QWidget()
            c1 = QVBoxLayout(t1)
            h = QHBoxLayout()
            h.addWidget(QLabel("1. Copia la consulta, córrela en Interactive SQL de Micros (por AnyDesk), copia el "
                               "resultado con encabezados y pégalo abajo.", objectName="suave", wordWrap=True), 1)
            h.addWidget(boton("¿Cómo entro?", self.guia))
            h.addWidget(boton("Copiar consulta", self.copiar_sql))
            c1.addLayout(h)
            self.t_pegado = QPlainTextEdit(placeholderText="Pega aquí el resultado de Interactive SQL (o abre un CSV exportado)")
            c1.addWidget(self.t_pegado, 1)
            h2 = QHBoxLayout()
            h2.addWidget(boton("Abrir CSV…", self.abrir_csv))
            h2.addStretch(1)
            h2.addWidget(boton("Cruzar con el Excel", self.cruzar_pegado, "primario"))
            c1.addLayout(h2)
            tabs.addTab(t1, "Micros: pegar resultado")
            # --- Micros: ODBC
            t2 = QWidget()
            c2 = QHBoxLayout(t2)
            self.e_dsn = QLineEdit("Micros", placeholderText="ODBC de Micros (DB_SERVIDOR del sender)")
            self.e_uid = QLineEdit(placeholderText="Usuario (ej. dba)")
            self.e_pwd = QLineEdit(placeholderText="Clave", echoMode=QLineEdit.EchoMode.Password)
            for x in (self.e_dsn, self.e_uid, self.e_pwd):
                c2.addWidget(x, 1)
            c2.addWidget(boton("Leer config del sender", self.leer_config))
            c2.addWidget(boton("Consultar Micros", self.consultar_odbc, "primario"))
            tabs.addTab(t2, "Micros: directo por ODBC")
            col.addWidget(tabs)
            # --- mySatcom
            fw = QHBoxLayout()
            fw.addWidget(QLabel("mySatcom:", objectName="suave"))
            self.c_srv = QComboBox()
            try:
                RW = _reproceso_web()
                for n, v in RW.servidores().items():
                    u, _ = RW._srv(v)
                    self.c_srv.addItem("%s  (%s)" % (n, u), u)
                i = next((i for i in range(self.c_srv.count()) if "bolivia" in self.c_srv.itemText(i).lower()), 0)
                self.c_srv.setCurrentIndex(i)
            except Exception:
                pass
            fw.addWidget(self.c_srv, 2)
            self.e_emisor = QLineEdit(placeholderText="Id emisor (ej. 4)")
            fw.addWidget(self.e_emisor)
            fw.addWidget(boton("Revisar en mySatcom", self.revisar_web, "primario"))
            fw.addWidget(boton("Guardar resultado", self.guardar))
            fw.addWidget(boton("Relanzar en Micros…", self.relanzar, "primario"))
            col.addLayout(fw)
            sp = QSplitter(Qt.Orientation.Vertical)
            self.tabla = QTableWidget(0, len(CAMPOS_SALIDA))
            self.tabla.setHorizontalHeaderLabels(CAMPOS_SALIDA)
            self.tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            sp.addWidget(self.tabla)
            self.t_log = QPlainTextEdit(readOnly=True)
            sp.addWidget(self.t_log)
            sp.setSizes([380, 140])
            col.addWidget(sp, 1)
            pie = QHBoxLayout()
            pie.addStretch(1)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="suave"))
            col.addLayout(pie)
            self.resize(1280, 860)
            if ST:
                ST.pulir(self)

        def log(self, t):
            self.t_log.appendPlainText(t)

        def elegir_excel(self):
            r, _ = QFileDialog.getOpenFileName(self, "Excel de revisión", "", "Excel (*.xlsx *.xlsm);;CSV (*.csv *.txt)")
            if r:
                self.e_excel.setText(r)
                self.leer()

        def leer(self):
            try:
                if self.t_manual.toPlainText().strip() and not self.e_excel.text().strip():
                    self.hoja, self.cheques = "a mano", cheques_de_texto(self.t_manual.toPlainText())
                    if not self.cheques:
                        raise ValueError("No entendí los cheques escritos: cheque fecha hora importe sucursal punto.")
                else:
                    self.hoja, self.cheques = leer_excel(self.e_excel.text().strip())
                self.sql = sql_micros(self.cheques)
            except Exception as ex:
                QMessageBox.warning(self, "Cheques", str(ex))
                return
            self.cruces = [Cruce(cheque=c, estado="", motivo="sin consultar Micros") for c in self.cheques]
            self.log("Hoja '%s': %d cheque(s): %s" % (self.hoja, len(self.cheques), ", ".join(c.ticket for c in self.cheques)))
            self.pintar()

        def copiar_sql(self):
            if not self.cheques:
                self.leer()
            if self.sql:
                QGuiApplication.clipboard().setText(self.sql)
                self.log("Consulta copiada (%d cheques). Al terminar, el COMMIT suelta los bloqueos en Micros." % len(self.cheques))

        def abrir_csv(self):
            r, _ = QFileDialog.getOpenFileName(self, "Resultado de Micros", "", "CSV / texto (*.csv *.txt *.tsv)")
            if r:
                self.t_pegado.setPlainText(leer_texto(r))
                if AVISO_TEXTO:
                    self.log("AVISO: " + AVISO_TEXTO)

        def _cruzar(self, filas):
            self.cruces = cruzar(self.cheques, filas)
            self.log("%d fila(s) de Micros.\n%s" % (len(filas), resumen(self.cruces)))
            self.pintar()

        def cruzar_pegado(self):
            if not self.cheques:
                self.leer()
            filas = filas_de_pegado(self.t_pegado.toPlainText())
            if not filas:
                QMessageBox.information(self, "Micros", "Pega primero el resultado de la consulta.")
                return
            self._cruzar(filas)

        def guia(self):
            QMessageBox.information(self, "Cómo entrar a Micros", GUIA_ENTRAR)

        def leer_config(self):
            ruta = CONFIG_SENDER if os.path.exists(CONFIG_SENDER) else QFileDialog.getOpenFileName(
                self, "Config del sender", "C:\\MySatcom", "Config (*.config *.xml)")[0]
            if not ruta:
                return
            try:
                cands = leer_config_sender(ruta)
            except Exception as ex:
                QMessageBox.warning(self, "Config del sender", "No se pudo leer %s: %s" % (ruta, ex))
                return
            if not cands:
                QMessageBox.information(self, "Config del sender", "No encontré DSN ni usuario en %s." % ruta)
                return
            c = cands[0]
            self.e_dsn.setText(c.get("dsn", ""))
            self.e_uid.setText(c.get("usuario", ""))
            self.e_pwd.setText(c.get("clave", ""))
            r = aplicar_config(c)
            self.log("Relanzar marca %s.%s.%s por %s (del config)." % (r["esquema"], r["tabla"], r["campo"], r["filtro"]))
            self.log("Config del sender (%s): DSN %s, usuario %s, clave %s%s" % (
                c.get("nombre"), c.get("dsn") or "?", c.get("usuario") or "?", "leída" if c.get("clave") else "NO encontrada",
                (" (hay %d conexiones; se tomó la primera)" % len(cands)) if len(cands) > 1 else ""))

        def consultar_odbc(self):
            if not self.cheques:
                self.leer()
            try:
                filas = filas_de_odbc(self.cheques, self.e_dsn.text(), self.e_uid.text().strip(), self.e_pwd.text())
            except Exception as ex:
                QMessageBox.warning(self, "Micros por ODBC", "No se pudo consultar: %s\n\nUsa la pestaña de pegar." % ex)
                return
            self._cruzar(filas)

        def revisar_web(self):
            if not any(c.doc and c.doc.numero for c in self.cruces):
                QMessageBox.information(self, "mySatcom", "Primero cruza con Micros: no hay números de factura.")
                return
            RW = _reproceso_web()
            base = self.c_srv.currentData() or ""
            acc = RW.leer_acceso(base) if base else {}
            usr, pwd = acc.get("usuario", ""), acc.get("clave", "")
            if not usr:
                usr, ok = QInputDialog.getText(self, "mySatcom", "Usuario de %s:" % base)
                if not ok or not usr:
                    return
            if not pwd:
                pwd, ok = QInputDialog.getText(self, "mySatcom", "Clave de %s:" % usr, QLineEdit.EchoMode.Password)
                if not ok:
                    return
            emisor = self.e_emisor.text().strip() or acc.get("emisor", "")
            pais = acc.get("pais") or RW.pais_servidor(base)
            receta, _ = RW.receta_para(base)

            def trabajo():
                try:
                    cli = RW.ClienteWeb(receta)
                    self.puente.linea.emit("Ingresando a %s..." % base)
                    cli.ingresar(usr, pwd, emisor or None, pais or None)
                    revisar_web(self.cruces, cli, log=self.puente.linea.emit)
                    self.puente.linea.emit(resumen(self.cruces))
                except Exception as ex:                  # noqa: BLE001
                    self.puente.linea.emit("Error con mySatcom: %s" % ex)
                self.puente.fin.emit()
            threading.Thread(target=trabajo, daemon=True).start()

        def guardar(self):
            if not self.cruces:
                return
            d = escribir(self.cruces, carpeta_salida(), self.sql, "Excel: %s (hoja %s)" % (self.e_excel.text(), self.hoja))
            self.log("Guardado en %s" % d)
            try:
                os.startfile(d)                         # type: ignore[attr-defined]
            except Exception:
                pass

        def relanzar(self):
            elegidos, avisos = para_relanzar(self.cruces)
            if not elegidos:
                QMessageBox.information(self, "Relanzar", "No hay documentos para relanzar.\n\n" + "\n".join(avisos))
                return
            try:
                import satcom_sesion
                satcom_sesion.exigir_escritura("armar el relanzamiento de Micros")
            except ImportError:
                pass
            except Exception as ex:                      # candado de solo lectura
                QMessageBox.warning(self, "Relanzar", str(ex))
                return
            lista = "\n".join("  cheque %s  factura %s  %s  DOC_ID %s" % (c.doc.check, c.doc.numero, c.completo, c.doc.doc_id)
                              for c in elegidos)
            r = QMessageBox.question(self, "Relanzar en Micros", (
                "Se arma el script que pasa DOC_PROCESO_FE de 1 a 0 en %d documento(s):\n\n%s\n\n%s"
                "Se guarda antes el respaldo de cada registro. El script se copia al portapapeles: lo corres tú en "
                "Interactive SQL de Micros. ¿Seguir?") % (len(elegidos), lista,
                                                          ("Avisos:\n" + "\n".join(avisos) + "\n\n") if avisos else ""))
            if r != QMessageBox.StandardButton.Yes:
                return
            d = escribir(self.cruces, carpeta_salida(), self.sql, "Excel: %s (hoja %s)" % (self.e_excel.text(), self.hoja))
            sql = escribir_relanzar(self.cruces, elegidos, d)
            QGuiApplication.clipboard().setText(sql)
            self.log("Script de relanzamiento copiado (%d documentos). Respaldo y script en %s. Después de correrlo, "
                     "espera unos minutos y vuelve a 'Revisar en mySatcom'." % (len(elegidos), d))
            try:
                os.startfile(d)                          # type: ignore[attr-defined]
            except Exception:
                pass

        def pintar(self):
            self.tabla.setRowCount(len(self.cruces))
            for i, c in enumerate(self.cruces):
                for j, v in enumerate(fila_salida(c)):
                    it = QTableWidgetItem(str(v))
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.tabla.setItem(i, j, it)

    v = Ventana()
    v.show()
    return app.exec()


if __name__ == "__main__":
    if len(sys.argv) == 1:                               # la ventana pide la clave, como los demás módulos
        try:
            import satcom_theme as _acceso
        except ImportError:
            sys.exit("Falta satcom_theme.py junto a este archivo: sin él no se puede validar el acceso.")
        _acceso.exigir_clave_o_salir("Cheques de Micros a mySatcom")
    sys.exit(main())
