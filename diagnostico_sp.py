#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diagnostico_sp.py - Diagnóstico de SP del FLIP (Centro de herramientas SatcomLa).

Problema (caso HRSJ, 26/11/2026): la factura llega completa desde OPERA pero mySatcom la saca como
«Consumidor Final» o sin detalles, porque el SP que arma esa parte de la factura (spflip_<pais>_info_cliente,
_detalles, ...) no devuelve nada para esa transacción. Hoy se revisa a mano en SSMS.

Qué hace, con un número de comprobante o folio:
    1. Peso de las bases (alerta si una se acerca al tope de 10 GB de SQL Express).
    2. Busca el caso en sat_logging.dbo.log_tramas_flip  ->  id_apiclient e id_emisor.
    3. Lee sat_catalogo.dbo.sc_flip_emisor del emisor  ->  qué SP arma cada parte (vacío = el SP normal del país).
    4. Ejecuta cada SP con ese id_apiclient DENTRO DE UNA TRANSACCIÓN QUE SIEMPRE SE DESHACE (ROLLBACK).
       No ejecuta los que tocan secuenciales, hacen COMMIT o cambian objetos: de esos solo muestra el texto.
       Marca cuál devuelve vacío o falla, con la causa probable.
    5. Arreglo guiado: genera los scripts (respaldo, versión _test, prueba, ALTER del original y revertir) para
       correrlos en SSMS. NUNCA modifica un SP por su cuenta.

Uso:
    python diagnostico_sp.py                       ventana
    python diagnostico_sp.py COMPROBANTE [--pais CR] [--sin-ejecutar]   consola
"""
import datetime
import time
import os
import re
import sys
import threading
from collections import OrderedDict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

VERSION = "1.4"  # cambio 1.4 (09/12/2026): botón «Reportería…» (diagnostica y repuebla la tabla resumen de los reportes). Antes 1.3 (09/12/2026, tickets Zoho): mide los segundos de cada SP y avisa si tarda (timeout = «Sin datos de resumen»); sin detalles apunta al Mapa de buckets. Antes: cambio 1.2 (03/12/2026): busca por folio/BillNo, folio en cero e id_apiclient repetido (HRSJ). Antes 1.1: búsqueda flexible, IVA por línea, conteo de líneas (HRSJ)

BASE_SP = "sat_logging"
SEGUNDOS_LENTO = 5   # nuevo 1.3: un SP que tarda más de esto es sospechoso de timeout
BASE_CATALOGO = "sat_catalogo"
LIMITE_EXPRESS_MB = 10240.0
AVISO_PCT, ERROR_PCT = 0.80, 0.95

# columna de sc_flip_emisor -> (parte, sufijo del SP por defecto, qué arma)
PARTES = OrderedDict([
    ("fl_info_cliente", ("info_cliente", "info_cliente", "el cliente (nombre, identificación, correo)")),
    ("fl_info_emisor", ("info_emisor", "info_emisor", "el emisor")),
    ("fl_info_comprobante", ("info_comprobante", "info_comprobante", "la cabecera del comprobante")),
    ("fl_info_adicional_comprobante", ("info_adicional_comprobante", "info_adicional_comprobante",
                                       "la información adicional")),
    ("fl_impuestos_globales", ("impuestos_globales", "imp_globales", "los impuestos totales")),
    ("fl_formas_pago", ("formas_pago", "formas_pago", "las formas de pago")),
    ("fl_detalles", ("detalles", "detalles", "las líneas de detalle")),
    ("fl_info_adicional_detalles", ("info_adicional_detalles", "info_adicional_detalles",
                                    "la información adicional de los detalles")),
    ("fl_impuestos_detalles", ("impuestos_detalles", "impuestos_detalles", "los impuestos por línea")),
])
PAISES = ("CR", "EC", "CO", "BO", "PA", "PE", "GT", "MX", "DO", "SV", "HN")

# lo que impide ejecutar un SP aunque sea dentro de una transacción que se deshace
_BLOQUEOS = [
    (r"\bNEXT\s+VALUE\s+FOR\b", "usa una secuencia (NEXT VALUE FOR): el número se gasta aunque se deshaga"),
    (r"foliosecuencial|secuencial", "toca secuenciales"),
    (r"\bCOMMIT\b", "hace COMMIT propio: podría confirmar cambios"),
    (r"\b(?:CREATE|ALTER|DROP)\s+(?:TABLE|PROC|PROCEDURE|VIEW|FUNCTION|TRIGGER|INDEX|SEQUENCE)\b",
     "crea o cambia objetos de la base"),
    (r"\bTRUNCATE\s+TABLE\b", "hace TRUNCATE"),
    (r"\bxp_\w+|\bOPENROWSET\b|\bOPENQUERY\b|\bsp_send_dbmail\b", "llama procesos externos (xp_, OPENROWSET, correo)"),
]
_ESCRIBE = re.compile(r"\b(?:INSERT\s+(?:INTO\s+)?|UPDATE\s+|DELETE\s+(?:FROM\s+)?|MERGE\s+(?:INTO\s+)?)"
                      r"(?!@|#|INTO\b|FROM\b)([\[\]\w\.]+)", re.I)


# --------------------------------------------------------------------------
# Lógica pura (sin BD)
# --------------------------------------------------------------------------
def sin_comentarios(texto):
    t = re.sub(r"/\*.*?\*/", " ", texto or "", flags=re.S)
    return re.sub(r"--[^\n]*", " ", t)


def riesgo_sp(texto):
    """(bloqueos, escribe_en): bloqueos = razones para NO ejecutarlo; escribe_en = tablas reales que modifica
    (se permite, porque todo se deshace con ROLLBACK, pero se avisa)."""
    t = _RE_CABECERA.sub(" ", sin_comentarios(texto), count=1)      # la cabecera del propio SP no cuenta
    bloq = [msg for pat, msg in _BLOQUEOS if re.search(pat, t, re.I)]
    escribe = sorted({m.group(1) for m in _ESCRIBE.finditer(t)
                      if not m.group(1).lower().startswith(("@", "#")) and m.group(1).upper() not in ("TOP", "SET")})
    return bloq, escribe


def inferir_pais(fila_emisor=None, comprobante="", procedimientos=()):
    """País del emisor: por los SP personalizados de sc_flip_emisor, luego por el formato del comprobante.
    None si no se puede saber (la ventana pide elegirlo)."""
    for v in (fila_emisor or {}).values():
        m = re.match(r"spflip_([a-z]{2})_", str(v or ""), re.I)
        if m:
            return m.group(1).upper()
    c = str(comprobante or "").strip()
    if re.fullmatch(r"\d{3}-\d{3}-\d{9}", c):
        return "EC"
    if re.fullmatch(r"\d{18,20}", c):
        return "CR"
    paises = {m.group(1).upper() for p in procedimientos for m in [re.match(r"spflip_([a-z]{2})_info_cliente$", p, re.I)] if m}
    return paises.pop() if len(paises) == 1 else None


def sp_por_parte(fila_emisor, pais, procedimientos):
    """[(parte, sp, personalizado, descripcion)] para las partes que tienen SP (personalizado o el del país)."""
    existentes = {p.lower(): p for p in procedimientos}
    pais = (pais or "").lower()
    salida = []
    for col, (parte, sufijo, desc) in PARTES.items():
        v = str((fila_emisor or {}).get(col) or "").strip()
        if v and v.upper() != "NULL":
            salida.append((parte, v, True, desc))
            continue
        defecto = "spflip_%s_%s" % (pais, sufijo)
        if pais and defecto.lower() in existentes:
            salida.append((parte, existentes[defecto.lower()], False, desc))
    return salida


def _vacio(v):
    return v is None or str(v).strip() in ("", ".", ". .", "NULL")


def evaluar(parte, conjuntos, error=None, texto=""):
    """(nivel, mensaje) para el resultado de un SP. conjuntos = [(columnas, filas), ...]."""
    if error:
        return "ERROR", "El SP falla: %s" % str(error).strip()[:400]
    filas = sum(len(f) for _, f in conjuntos)
    pista = pistas(texto, parte)
    if parte == "info_cliente":
        if not conjuntos or not conjuntos[0][1]:
            return "ERROR", ("No devuelve el cliente: por eso la factura sale como «Consumidor Final»." +
                             (" " + pista if pista else ""))
        cols, fs = conjuntos[0]
        d = dict(zip([str(c).lower() for c in cols], fs[0]))
        nombre = next((d[k] for k in ("nombrecomercial", "razonsocial", "nombre") if k in d and not _vacio(d[k])), None)
        ident = d.get("numeroidentificacion")
        if not nombre:
            return "ERROR", "Devuelve el cliente sin nombre: sale como «Consumidor Final»." + (" " + pista if pista else "")
        if "consumidor final" in str(nombre).lower():
            return "AVISO", "Devuelve «Consumidor Final». Si en OPERA el huésped tiene datos, el SP no los está leyendo."
        if "numeroidentificacion" in d and _vacio(ident):
            return "AVISO", "Devuelve el nombre (%s) pero sin número de identificación." % nombre
        return "OK", "Cliente: %s%s" % (nombre, (" · " + str(ident)) if not _vacio(ident) else "")
    if parte == "detalles":
        lineas = len(conjuntos[0][1]) if conjuntos else 0           # cambio 1.1: solo el 1.er resultado son líneas
        if lineas == 0:
            return "ERROR", ("No devuelve detalles: la factura sale sin líneas." + (" " + pista if pista else "") +
                             " Si solo pasa con ESTA factura, buscar un TrxCode de sus cargos sin bucket (Mapa de buckets).")
        imp = impuestos_por_linea(conjuntos)
        return "OK", "%d línea(s) de detalle%s" % (lineas, (", %d con impuesto por línea" % imp) if imp else "")
    if parte in ("info_comprobante", "impuestos_globales", "formas_pago") and filas == 0:
        return "ERROR", "No devuelve nada: falta %s en la factura." % PARTES_DESC.get(parte, parte)
    if filas == 0:
        return "AVISO", "No devuelve filas (puede ser normal para esta parte)."
    return "OK", "%d fila(s)" % filas


def impuestos_por_linea(conjuntos):
    """nuevo 1.1: filas de impuesto que el SP de detalles trae por línea (CodigoImpuesto + ValorImpuesto)."""
    n = 0
    for cols, fs in (conjuntos or [])[1:]:
        cs = [str(c).lower() for c in cols]
        if "codigoimpuesto" in cs and "valorimpuesto" in cs and "numerodocumento" not in cs:   # no exoneraciones
            n += len(fs)
    return n


def ajustar_impuestos_globales(partes):
    """nuevo 1.1 (HRSJ): si impuestos_globales viene vacío pero el detalle trae el impuesto por línea,
    no es un error: el IVA viaja en cada línea."""
    glob = next((p for p in partes if p["parte"] == "impuestos_globales"), None)
    det = next((p for p in partes if p["parte"] == "detalles"), None)
    if not glob or not det or glob.get("error") or not glob.get("ejecutado"):
        return
    if sum(len(f) for _, f in glob.get("conjuntos") or []) == 0 and impuestos_por_linea(det.get("conjuntos")):
        glob["nivel"] = "AVISO"
        glob["mensaje"] = ("No devuelve filas, pero el SP de detalles trae el impuesto por línea: "
                           "es normal si este emisor arma el IVA en cada línea.")


PARTES_DESC = {p: d for _, (p, _s, d) in PARTES.items()}


def pistas(texto, parte):
    """Causa probable leyendo el SP (frases cortas)."""
    t = sin_comentarios(texto)
    out = []
    if re.search(r"\[?primary\]?\s*=\s*'true'", t, re.I):
        out.append("El SP exige dirección o teléfono principal ([primary]='true'): si el huésped no lo tiene, "
                   "el cliente queda vacío (caso HRSJ: tomar el cliente siempre de PayeeInfo).")
    if parte == "info_cliente" and re.search(r"\bINNER\s+JOIN\b", t, re.I):
        out.append("Usa INNER JOIN: si falta la dirección, el teléfono o el correo, no sale ninguna fila (probar LEFT JOIN).")
    if parte == "detalles" and re.search(r"FLIP_TRX_BY_GRP|grupo|grp", t, re.I):
        out.append("Arma los detalles por grupo: un TrxCode sin grupo deja la línea fuera (revisar el Mapa de buckets).")
    return " ".join(out)


def nivel_peso(mb, express=True):
    if not express:
        return "OK"
    if mb >= LIMITE_EXPRESS_MB * ERROR_PCT:
        return "ERROR"
    if mb >= LIMITE_EXPRESS_MB * AVISO_PCT:
        return "AVISO"
    return "OK"


SQL_PESO = """SELECT d.name,
       CAST(SUM(CASE WHEN mf.type = 0 THEN mf.size ELSE 0 END) * 8.0 / 1024 AS DECIMAL(15,2)) AS datos_mb,
       CAST(SUM(mf.size) * 8.0 / 1024 AS DECIMAL(15,2)) AS total_mb,
       CAST(SERVERPROPERTY('EngineEdition') AS INT) AS motor
FROM sys.databases d JOIN sys.master_files mf ON d.database_id = mf.database_id
GROUP BY d.name ORDER BY datos_mb DESC"""


def evaluar_peso(filas):
    """filas = [(nombre, datos_mb, total_mb, motor)]. El tope de Express (motor 4) es de 10 GB de DATOS por base."""
    out = []
    for nombre, datos, total, motor in filas:
        express = int(motor or 0) == 4
        datos = float(datos or 0)
        out.append({"base": nombre, "datos_mb": datos, "total_mb": float(total or 0), "express": express,
                    "nivel": nivel_peso(datos, express),
                    "pct": round(datos / LIMITE_EXPRESS_MB * 100, 1) if express else None})
    return out


# ---------- scripts del arreglo guiado ----------
_RE_CABECERA = re.compile(r"\b(?:CREATE\s+OR\s+ALTER|CREATE|ALTER)\s+PROC(?:EDURE)?\s+"
                          r"((?:\[[^\]]+\]|\w+)\s*\.\s*)?(\[[^\]]+\]|\w+)", re.I)


def renombrar(definicion, nuevo, verbo="CREATE OR ALTER"):
    """La definición del SP con otro nombre y otro verbo (CREATE OR ALTER / ALTER). Solo cambia la cabecera."""
    m = _RE_CABECERA.search(definicion or "")
    if not m:
        raise ValueError("No encuentro la cabecera CREATE/ALTER PROCEDURE en la definición.")
    return definicion[:m.start()] + "%s PROCEDURE [dbo].[%s]" % (verbo, nuevo) + definicion[m.end():]


def _limpio(nombre):
    n = re.sub(r"^\[?dbo\]?\.", "", str(nombre or ""), flags=re.I).strip("[]")
    if not re.fullmatch(r"\w+", n):
        raise ValueError("Nombre de SP no válido: %r" % nombre)
    return n


def scripts_arreglo(sp, definicion, id_trx, base=BASE_SP, hoy=None):
    """Scripts para SSMS, en orden. Ninguno se ejecuta desde aquí."""
    sp = _limpio(sp)
    hoy = (hoy or datetime.date.today()).strftime("%Y%m%d")
    id_trx = int(id_trx)
    resp, test = "%s_respaldo_%s" % (sp, hoy), "%s_test" % sp
    cab = "USE [%s]\nGO\n" % re.sub(r"[^\w]", "", base)
    s = OrderedDict()
    s["1_respaldo"] = (cab + "-- 1) Respaldo del SP tal como está hoy (copia con otro nombre; el original no cambia)\n"
                       + renombrar(definicion, resp, "CREATE OR ALTER") + "\nGO\n")
    s["2_version_test"] = (cab + "-- 2) Versión de prueba: haz aquí el cambio y córrelo. El original no cambia.\n"
                           + renombrar(definicion, test, "CREATE OR ALTER") + "\nGO\n")
    s["3_probar"] = (cab + "-- 3) Comparar: original vs _test con el caso (dentro de una transacción que se deshace)\n"
                     "BEGIN TRAN\n  EXEC [dbo].[%s] %d\n  EXEC [dbo].[%s] %d\nROLLBACK\nGO\n" % (sp, id_trx, test, id_trx))
    s["4_aplicar"] = (cab + "-- 4) SOLO con el _test probado y la confirmación de Julian: pasa el _test al original.\n"
                      "--    Genera este script de nuevo DESPUÉS de cambiar el _test (toma su texto de la base).\n"
                      + renombrar(definicion, sp, "ALTER") + "\nGO\n")
    s["5_revertir"] = (cab + "-- 5) Revertir: deja el original como estaba (desde el respaldo del paso 1)\n"
                       + renombrar(definicion, sp, "ALTER") + "\nGO\n")
    return s


# --------------------------------------------------------------------------
# Base de datos (solo lectura; los SP se ejecutan dentro de una transacción que siempre se deshace)
# --------------------------------------------------------------------------
def conexion(config=None):
    import flip_rx as FR
    return FR.conexion_bd(config or FR.config_por_defecto())


def _consultar(c, base, sql, params=()):
    import reprocesador_tramas as RP
    return RP.consultar(c, base, sql, params)


def ejecutar_seguro(c, sp, id_trx, base=BASE_SP, conectar=None):
    """Ejecuta el SP con @id dentro de BEGIN TRAN ... ROLLBACK. Devuelve [(columnas, filas)]. Nada queda guardado."""
    sp = _limpio(sp)
    if conectar is None:
        import reprocesador_tramas as RP
        conectar = RP.conectar_sql
    cn = conectar(c, base)
    try:
        # cambio v1.0.1 (probado en el lab 03/12): con parámetros pyodbc manda el lote dentro de sp_executesql y un
        # BEGIN TRAN ahí adentro da el error 266 («Transaction count after EXECUTE…») en TODOS los SP. La transacción se
        # abre aparte, sin parámetros, con autocommit (sin transacciones implícitas), y el finally hace ROLLBACK.
        cur = cn.cursor()
        cur.execute("SET LOCK_TIMEOUT 5000; SET NOCOUNT ON; BEGIN TRAN;")
        cur.execute("EXEC [dbo].[%s] ?;" % sp, (int(id_trx),))
        conjuntos = []
        while True:
            if cur.description:
                conjuntos.append(([d[0] for d in cur.description], [tuple(r) for r in cur.fetchall()]))
            if not cur.nextset():
                break
        return conjuntos
    finally:
        try:
            cn.cursor().execute("IF @@TRANCOUNT > 0 ROLLBACK")
        except Exception:
            pass
        try:
            cn.rollback()
        except Exception:
            pass
        cn.close()


def buscar_caso(c, valor, consultar=None):
    """Filas de log_tramas_flip para un comprobante, id externo o folio (las más recientes primero)."""
    consultar = consultar or (lambda sql, p=(): _consultar(c, BASE_SP, sql, p))
    v = str(valor or "").strip()
    if not v:
        raise ValueError("Escribe un número de comprobante o folio.")
    cols = "id, id_apiclient, id_emisor, numero_comprobante, id_externo, fecha_in, estado, detalle_proceso"
    _, filas = consultar("SELECT TOP (10) %s FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                         "WHERE numero_comprobante = ? OR CAST(id_externo AS varchar(50)) = ? "
                         "OR CAST(id_apiclient AS varchar(50)) = ? ORDER BY fecha_in DESC" % cols, (v, v, v))
    if not filas:
        like = "%" + v.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]") + "%"
        try:
            _, filas = consultar("SELECT TOP (10) %s FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                                 "WHERE fecha_in >= DATEADD(day, -60, GETDATE()) AND (numero_comprobante LIKE ? "
                                 "OR request_opera LIKE ?) ORDER BY fecha_in DESC" % cols, (like, like))
        except Exception:
            _, filas = consultar("SELECT TOP (10) %s FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                                 "WHERE numero_comprobante LIKE ? ORDER BY fecha_in DESC" % cols, (like,))
    nombres = [x.strip() for x in cols.split(",")]
    casos = [dict(zip(nombres, f)) for f in filas]
    if not casos:                                                   # nuevo 1.1: búsqueda flexible (HRSJ, 19 dígitos)
        cola = re.sub(r"\D", "", v)[-6:].lstrip("0")
        if len(cola) >= 3:
            _, filas = consultar("SELECT TOP (50) %s FROM [dbo].[log_tramas_flip] WITH (NOLOCK) "
                                 "WHERE fecha_in >= DATEADD(day, -60, GETDATE()) AND numero_comprobante LIKE ? "
                                 "ORDER BY fecha_in DESC" % cols, ("%" + cola,))
            casos = [c2 for c2 in (dict(zip(nombres, f)) for f in filas)
                     if coincide_flexible(v, c2.get("numero_comprobante"))]
            for c2 in casos:
                c2["_como"] = "flexible"
    if not casos and re.fullmatch(r"\d{1,12}", v):                 # nuevo 1.2: folio o BillNo de Opera (flip_folioheaderinfo)
        casos = buscar_por_folio(v, consultar, cols, nombres)
    return casos


def buscar_por_folio(v, consultar, cols, nombres):
    """nuevo 1.2 (HRSJ 03/12): FolioNo/BillNo -> flip_folioheaderinfo (id_sat, fecha_sat) -> el intento de log_tramas_flip
    con ese id_apiclient y la fecha más cercana. El id_apiclient se repite entre fechas: nunca cruzar sin la fecha."""
    try:
        _, cab = consultar("SELECT TOP (10) id_sat, fecha_sat FROM [dbo].[flip_folioheaderinfo] WITH (NOLOCK) "
                           "WHERE CAST(foliono AS varchar(50)) = ? OR CAST(billno AS varchar(50)) = ? "
                           "ORDER BY fecha_sat DESC", (v, v))
    except Exception:
        return []
    casos = []
    for id_sat, fecha in cab:
        try:
            _, filas = consultar("SELECT TOP (1) %s FROM [dbo].[log_tramas_flip] WITH (NOLOCK) WHERE id_apiclient = ? "
                                 "AND ABS(DATEDIFF(second, fecha_in, ?)) <= 120 "
                                 "ORDER BY ABS(DATEDIFF(second, fecha_in, ?))" % cols, (id_sat, fecha, fecha))
        except Exception:
            continue
        for f in filas:
            c2 = dict(zip(nombres, f))
            c2["_como"], c2["_folio"] = "folio", v
            casos.append(c2)
    return casos


def revisar_folio(c, caso, consultar=None):
    """nuevo 1.2 (HRSJ 03/12): dos causas que ningún SP arregla. Devuelve {'cero': bool, 'repetido': n, 'avisos': [...]}.
    - Folio en cero: flip_totalinfo.grossamount = 0 -> «Sin datos de resumen» es normal: nada que facturar.
    - id_apiclient repetido: más de un folio en flip_folioheaderinfo con ese id_sat (fechas distintas) -> los SP leen solo
      por id_sat, traen 2 filas y fallan con «La subconsulta ha devuelto más de un valor»."""
    consultar = consultar or (lambda sql, p=(): _consultar(c, BASE_SP, sql, p))
    r = {"cero": False, "repetido": 0, "avisos": []}
    ida, fecha = caso.get("id_apiclient"), caso.get("fecha_in")
    try:
        _, filas = consultar("SELECT fecha_sat, foliono FROM [dbo].[flip_folioheaderinfo] WITH (NOLOCK) WHERE id_sat = ? "
                             "ORDER BY fecha_sat", (ida,))
        if len(filas) > 1:
            r["repetido"] = len(filas)
            r["avisos"].append("id_apiclient %s repetido: %d folios lo usan (%s). Los SP leen flip_* solo por ese id y "
                               "fallan con «La subconsulta ha devuelto más de un valor». No es del SP: reenviar el folio "
                               "desde Opera (genera otro id) y escalar a Satcom (API.OFIS.FLIP)." % (
                                   ida, len(filas), ", ".join("%s %s" % (str(x[1] or "?"), str(x[0])[:19]) for x in filas)))
    except Exception:
        pass
    try:
        if fecha is not None:
            _, tot = consultar("SELECT TOP (1) grossamount FROM [dbo].[flip_totalinfo] WITH (NOLOCK) WHERE id_sat = ? "
                               "ORDER BY ABS(DATEDIFF(second, fecha_sat, ?))", (ida, fecha))
        else:
            _, tot = consultar("SELECT TOP (1) grossamount FROM [dbo].[flip_totalinfo] WITH (NOLOCK) WHERE id_sat = ?", (ida,))
        if tot and tot[0][0] is not None and float(tot[0][0]) == 0:
            r["cero"] = True
            r["avisos"].append("Folio en cero (flip_totalinfo.grossamount = 0): no hay nada que facturar. «Sin datos de "
                               "resumen» es lo esperado: no reprocesar.")
    except Exception:
        pass
    return r


def coincide_flexible(buscado, numero):
    """nuevo 1.1: mismo número aunque sobren o falten ceros (0010000104000084652 ~ 00100001040000084652).
    Si lo buscado es corto (10 dígitos o menos) basta con que el número termine en esos dígitos."""
    b, n = re.sub(r"\D", "", str(buscado or "")), re.sub(r"\D", "", str(numero or ""))
    if not b.strip("0") or not n:
        return False
    if b.replace("0", "") == n.replace("0", "") and n.endswith(b[-6:].lstrip("0")):
        return True
    return len(b) <= 10 and n.lstrip("0").endswith(b.lstrip("0"))


def json_caso(c, id_fila, consultar=None):
    """JSON (RX de OPERA) del intento: request_opera si es JSON, si no la trama desofuscada."""
    import visor_json as VJ
    consultar = consultar or (lambda sql, p=(): _consultar(c, BASE_SP, sql, p))
    try:
        _, f = consultar("SELECT request_opera, trama FROM [dbo].[log_tramas_flip] WITH (NOLOCK) WHERE id = ?", (id_fila,))
    except Exception:
        _, f = consultar("SELECT NULL, trama FROM [dbo].[log_tramas_flip] WITH (NOLOCK) WHERE id = ?", (id_fila,))
    if not f:
        return ""
    rx, trama = (str(x or "") for x in f[0])
    return VJ.desofuscar(rx if rx.strip().startswith("{") else trama)


def fila_emisor(c, id_emisor, consultar=None):
    consultar = consultar or (lambda sql, p=(): _consultar(c, BASE_CATALOGO, sql, p))
    cols, filas = consultar("SELECT TOP (1) * FROM [dbo].[sc_flip_emisor] WITH (NOLOCK) WHERE fl_id_emisor = ?",
                            (id_emisor,))
    return dict(zip([str(x).lower() for x in cols], filas[0])) if filas else {}


def procedimientos(c, consultar=None):
    consultar = consultar or (lambda sql, p=(): _consultar(c, BASE_SP, sql, p))
    _, filas = consultar("SELECT name FROM sys.procedures WHERE name LIKE 'spflip[_]%' ORDER BY name")
    return [str(r[0]) for r in filas]


def definicion(c, sp, consultar=None):
    consultar = consultar or (lambda sql, p=(): _consultar(c, BASE_SP, sql, p))
    _, filas = consultar("SELECT OBJECT_DEFINITION(OBJECT_ID(?))", ("[dbo].[%s]" % _limpio(sp),))
    return str(filas[0][0] or "") if filas and filas[0][0] else ""


def peso_bases(c, consultar=None):
    consultar = consultar or (lambda sql, p=(): _consultar(c, "master", sql, p))
    _, filas = consultar(SQL_PESO)
    return evaluar_peso(filas)


def diagnosticar(c, valor, pais=None, ejecutar=True, id_apiclient=None, api=None):
    """Informe completo. api permite reemplazar las funciones de BD en las pruebas."""
    api = api or {}
    f = lambda n, *a: (api.get(n) or globals()[n])(c, *a)
    rep = {"valor": valor, "peso": [], "casos": [], "caso": None, "emisor": {}, "pais": pais, "partes": [],
           "avisos": []}
    try:
        rep["peso"] = f("peso_bases")
    except Exception as ex:
        rep["avisos"].append("No pude leer el peso de las bases: %s" % ex)
    rep["casos"] = f("buscar_caso", valor)
    if not rep["casos"]:
        rep["avisos"].append("No encontré «%s» en log_tramas_flip (comprobante, id externo, id_apiclient o folio "
                             "de los últimos 60 días)." % valor)
        return rep
    caso = rep["casos"][0]
    if caso.get("_como") == "flexible":                             # nuevo 1.1
        rep["avisos"].append("«%s» no estaba tal cual; tomé %s (mismo número con otros ceros o prefijo)."
                             % (valor, caso.get("numero_comprobante")))
    if id_apiclient:
        caso = next((x for x in rep["casos"] if str(x.get("id_apiclient")) == str(id_apiclient)), caso)
    rep["caso"] = caso
    if caso.get("_como") == "folio":                                # nuevo 1.2
        rep["avisos"].append("Encontrado por el folio %s (flip_folioheaderinfo + fecha)." % caso.get("_folio"))
    try:                                                            # nuevo 1.2: folio en cero / id_apiclient repetido
        rv = f("revisar_folio", caso) if (c is not None or "revisar_folio" in api) else {}
    except Exception:
        rv = {}
    rep["folio_cero"], rep["id_repetido"] = bool(rv.get("cero")), int(rv.get("repetido") or 0)
    rep["avisos"] += rv.get("avisos") or []
    if len({str(x.get("id_apiclient")) for x in rep["casos"]}) > 1:
        rep["avisos"].append("Hay %d intentos para «%s»: uso el más reciente (id_apiclient %s)."
                             % (len(rep["casos"]), valor, caso.get("id_apiclient")))
    rep["emisor"] = f("fila_emisor", caso.get("id_emisor"))
    procs = f("procedimientos")
    rep["pais"] = pais or inferir_pais(rep["emisor"], caso.get("numero_comprobante"), procs)
    if not rep["pais"]:
        rep["avisos"].append("No pude saber el país del emisor: elígelo y vuelve a diagnosticar.")
    if not rep["emisor"]:
        rep["avisos"].append("El emisor %s no está en sc_flip_emisor: uso los SP normales del país."
                             % caso.get("id_emisor"))
    for parte, sp, propio, desc in sp_por_parte(rep["emisor"], rep["pais"], procs):
        texto = f("definicion", sp)
        bloq, escribe = riesgo_sp(texto)
        r = {"parte": parte, "sp": sp, "personalizado": propio, "desc": desc, "texto": texto, "bloqueos": bloq,
             "escribe": escribe, "conjuntos": [], "error": None, "ejecutado": False}
        if not texto:
            r["nivel"], r["mensaje"] = "ERROR", "El SP %s no existe en %s." % (sp, BASE_SP)
        elif bloq:
            r["nivel"], r["mensaje"] = "AVISO", "No lo ejecuto: " + "; ".join(bloq) + ". Revisa el texto."
        elif not ejecutar:
            r["nivel"], r["mensaje"] = "INFO", "Sin ejecutar."
        else:
            try:
                _t0 = time.time()                                   # nuevo 1.3
                r["conjuntos"] = f("ejecutar_seguro", sp, caso.get("id_apiclient"))
                r["segundos"] = round(time.time() - _t0, 1)
                r["ejecutado"] = True
            except Exception as ex:
                r["error"] = ex
            r["nivel"], r["mensaje"] = evaluar(parte, r["conjuntos"], r["error"], texto)
            if r.get("segundos", 0) >= SEGUNDOS_LENTO and r["nivel"] == "OK":      # nuevo 1.3
                r["nivel"] = "AVISO"
            if r.get("segundos", 0) >= SEGUNDOS_LENTO:
                r["mensaje"] += " · tardó %s s: un SP lento hace que FLIP/mySatcom corte por timeout y salga «Sin datos de resumen»." % r["segundos"]
        rep["partes"].append(r)
    ajustar_impuestos_globales(rep["partes"])                       # nuevo 1.1
    return rep


def informe_texto(rep):
    L = ["Diagnóstico de SP  v%s  ·  %s" % (VERSION, rep.get("valor"))]
    for p in rep.get("peso") or []:
        if p["nivel"] != "OK":
            L.append("%s  BD %s: %.0f MB de datos (%s%% del tope de Express)" % (p["nivel"], p["base"], p["datos_mb"],
                                                                               p["pct"]))
    c = rep.get("caso")
    if c:
        L.append("Comprobante %s · id_apiclient %s · emisor %s · país %s · %s" % (
            c.get("numero_comprobante"), c.get("id_apiclient"), c.get("id_emisor"), rep.get("pais") or "?",
            str(c.get("fecha_in"))[:19]))
    for r in rep.get("partes") or []:
        L.append("%-6s %-20s %s%s: %s" % (r["nivel"], r["parte"], r["sp"], " (propio del emisor)" if r["personalizado"]
                                          else "", r["mensaje"]))
    L += ["AVISO  " + a for a in rep.get("avisos") or []]
    return "\n".join(L)


# --------------------------------------------------------------------------
# Ventana
# --------------------------------------------------------------------------
try:
    import satcom_theme as ST
except ImportError:
    ST = None
try:
    import avisos_ui as AV           # nuevo 1.4
except ImportError:
    AV = None

QSS = """
#tarjeta { background: @surface; border: 1px solid @line; border-radius: 16px; }
QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; font-family: @f_mono;
                 font-size: 12px; color: @ink; }
QLineEdit, QComboBox, QDateEdit { background: @surface2; color: @ink; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
"""


# --------------------------------------------------------------------------
# nuevo 1.4: reportería (tabla resumen de los reportes). Reglas tomadas de spco_sop_mon_poblar_info_reportes_2025
# --------------------------------------------------------------------------
BASE_COMPROBANTE = "sat_comprobante"
SP_REPOBLAR = "spct_reproceso_resumen_by_pais"      # se puede cambiar en la ventana
DIAS_MAX_REPOBLAR = 31
PALABRA_REPOBLAR = "REPOBLAR"
# código de país -> (país, tabla resumen que llena el SP)
RESUMEN_PAIS = OrderedDict([
    (506, ("Costa Rica", "com_aux_resumen_CR")),
    (57, ("Colombia", "com_aux_resumen_CO")),
    (593, ("Ecuador", "com_aux_reportes_SRI")),
    (507, ("Panamá", "com_aux_reportes_PA")),
    (504, ("Honduras", "com_aux_reportes_HN")),
])
_ESTADOS_NOMBRE = {10: "rechazado", 15: "rechazado", 2: "en proceso", 20: "en proceso", 52: "en proceso",
                   50: "error", 17: "error", 16: "error"}


def nombre_estado(codigo):
    return _ESTADOS_NOMBRE.get(codigo, "no autorizado")


def rango_reporteria(desde, hasta):
    """(desde, hasta) como date. Acepta date o 'aaaa-mm-dd'."""
    def f(v):
        return v if isinstance(v, datetime.date) else datetime.datetime.strptime(str(v).strip(), "%Y-%m-%d").date()
    d, h = f(desde), f(hasta)
    if h < d:
        raise ValueError("La fecha final es anterior a la inicial.")
    if (h - d).days >= DIAS_MAX_REPOBLAR:
        raise ValueError("El rango es muy grande: máximo %d días por vez." % DIAS_MAX_REPOBLAR)
    return d, h


def _filtro_estado(pais):
    if pais == 504:
        return "a.co_estatus NOT IN (14)"
    return "a.co_estatus IN (SELECT codigo FROM sat_catalogo.dbo.sc_vista_estados_autorizados)"


def sql_diagnostico(pais):
    """Por día de ingreso (co_fecha_in): documentos que el SP poblaría y cuántos faltan. Parámetros: desde, hasta+1."""
    tabla = RESUMEN_PAIS[pais][1]
    join = "LEFT JOIN %s b WITH (NOLOCK) ON b.Id = a.co_id_comprobante\n" % tabla
    falta = "b.Id IS NULL"
    if pais == 57:                    # Colombia: también cuenta como pendiente si no tiene impuestos
        join += ("LEFT JOIN com_informacion_impuestos c WITH (NOLOCK) "
                 "ON c.im_id_comprobante = a.co_id_comprobante\n")
        falta += " OR c.im_id_comprobante IS NULL"
    return ("SELECT CAST(a.co_fecha_in AS date) AS fecha, COUNT(DISTINCT a.co_id_comprobante) AS docs,\n"
            "       COUNT(DISTINCT CASE WHEN %s THEN a.co_id_comprobante END) AS faltan\n"
            "FROM com_log_comprobante_xml a WITH (NOLOCK)\n%s"
            "WHERE a.co_pais = %d AND a.co_fecha_in >= ? AND a.co_fecha_in < ?\n"
            "  AND %s\n"
            "GROUP BY CAST(a.co_fecha_in AS date) ORDER BY 1" % (falta, join, pais, _filtro_estado(pais)))


def sql_excluidos(pais):
    """Los que el reporte puede listar sin montos porque el SP no los puebla."""
    return ("SELECT a.co_estatus, COUNT(DISTINCT a.co_id_comprobante)\n"
            "FROM com_log_comprobante_xml a WITH (NOLOCK)\n"
            "WHERE a.co_pais = %d AND a.co_fecha_in >= ? AND a.co_fecha_in < ?\n"
            "  AND NOT (%s)\n"
            "GROUP BY a.co_estatus ORDER BY 1" % (pais, _filtro_estado(pais)))


def sql_repoblar(sp=SP_REPOBLAR):
    """@borrar = 0 siempre: solo llena lo que falta."""
    return ("EXEC %s.dbo.[%s] @pais = ?, @borrar = 0, @fechaFin = ?, @fechaInicio = ?;"
            % (BASE_COMPROBANTE, _limpio(sp)))


def script_ssms_reporteria(pais, desde, hasta, sp=SP_REPOBLAR):
    """Para pegar en SSMS cuando la herramienta no llega a la BD. ASCII; el EXEC va comentado."""
    d, h = rango_reporteria(desde, hasta)
    d1, h1 = d.strftime("%Y%m%d"), (h + datetime.timedelta(days=1)).strftime("%Y%m%d")

    def poner(sql):
        return sql.replace("?", "'%s'" % d1, 1).replace("?", "'%s'" % h1, 1)
    ejecutar = (sql_repoblar(sp).replace("?", str(pais), 1).replace("?", "'%s'" % h.strftime("%Y%m%d"), 1)
                .replace("?", "'%s'" % d.strftime("%Y%m%d"), 1))
    return ("USE %s;\n\n-- 1. Dias con documentos y cuantos faltan en el resumen\n%s;\n\n"
            "-- 2. No autorizados (salen sin montos)\n%s;\n\n"
            "-- 3. Repoblar (quitar los guiones solo si el paso 1 muestra faltantes)\n-- %s\n"
            % (BASE_COMPROBANTE, poner(sql_diagnostico(pais)), poner(sql_excluidos(pais)), ejecutar))


def diagnosticar_reporteria(c, pais, desde, hasta, consultar=None):
    """Solo lectura."""
    consultar = consultar or (lambda sql, p=(): _consultar(c, BASE_COMPROBANTE, sql, p))
    d, h = rango_reporteria(desde, hasta)
    tabla = RESUMEN_PAIS[pais][1]
    _, filas = consultar("SELECT OBJECT_ID(?)", ("dbo." + tabla,))
    if not filas or filas[0][0] is None:
        raise ValueError("Esta base no tiene la tabla %s: este servidor no puebla reportería de %s así."
                         % (tabla, RESUMEN_PAIS[pais][0]))
    params = (d, h + datetime.timedelta(days=1))
    _, dias = consultar(sql_diagnostico(pais), params)
    _, excl = consultar(sql_excluidos(pais), params)
    dias = [(str(f[0])[:10], int(f[1]), int(f[2])) for f in dias]
    excl = [(int(f[0]), int(f[1])) for f in excl if f[0] is not None]
    return {"pais": pais, "desde": d, "hasta": h, "tabla": tabla, "dias": dias, "excluidos": excl,
            "docs": sum(x[1] for x in dias), "faltan": sum(x[2] for x in dias)}


def texto_reporteria(r):
    out = ["%s · %s a %s · tabla %s" % (RESUMEN_PAIS[r["pais"]][0], r["desde"], r["hasta"], r["tabla"]), "",
           "Día de ingreso | documentos | faltan en el resumen"]
    out += ["%s | %d | %d" % x for x in r["dias"]] or ["(sin documentos para poblar en el rango)"]
    if r["excluidos"]:
        out += ["", "Salen en el reporte SIN montos porque no están autorizados (repoblar no los llena):"]
        out += ["  estado %d (%s): %d" % (e, nombre_estado(e), n) for e, n in r["excluidos"]]
    return "\n".join(out)


def repoblar_reporteria(c, pais, desde, hasta, confirmacion, sp=SP_REPOBLAR, conectar=None):
    """ESCRIBE en la BD. Exige la palabra de confirmación y respeta el candado de solo lectura.
    Devuelve True si el SP corrió, False si avisó que ya hay otra ejecución."""
    if confirmacion != PALABRA_REPOBLAR:
        raise ValueError("Falta la confirmación: escribe %s." % PALABRA_REPOBLAR)
    if pais not in RESUMEN_PAIS:
        raise ValueError("País sin tabla de resumen conocida.")
    d, h = rango_reporteria(desde, hasta)
    import satcom_sesion as SES
    SES.exigir_escritura("repoblar la reportería")
    if conectar is None:
        import reprocesador_tramas as RP
        conectar = RP.conectar_sql
    cn = conectar(c, BASE_COMPROBANTE)
    try:
        try:
            cn.timeout = 0            # un rango de varios días tarda más que una consulta normal
        except Exception:
            pass
        cur = cn.cursor()
        cur.execute(sql_repoblar(sp), (pais, h, d))
        corrio = True
        while True:                   # hay que leer todos los resultados para que el SP termine y avise errores
            if cur.description:
                if "Procedimiento" in [x[0] for x in cur.description]:
                    corrio = False
                cur.fetchall()
            if not cur.nextset():
                break
        return corrio
    finally:
        cn.close()


def gui(ejecutar=True, valor=None):
    from PySide6.QtCore import QDate, Qt, QTimer
    from PySide6.QtGui import QColor, QFont
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDateEdit, QDialog, QFileDialog, QFrame,
                                   QInputDialog,
                                   QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QSplitter,
                                   QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
    T = ST.TEMA if ST else {"ok": "#B8E600", "warn": "#F5B53D", "bad": "#F2555A", "muted": "#9BA8BE"}
    TONO = {"OK": "ok", "AVISO": "warn", "ERROR": "bad", "INFO": "muted"}

    def boton(texto, tipo="secundario", fn=None):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        return b

    class Scripts(QDialog):
        def __init__(self, padre, sp, scripts):
            super().__init__(padre)
            self.setWindowTitle("Arreglo guiado · %s" % sp)
            self.resize(1000, 620)
            self.scripts = scripts
            v = QVBoxLayout(self)
            l = QLabel("Córrelos en SSMS en este orden. Esta herramienta no modifica ningún SP. "
                       "El paso 4 cambia el SP real: solo con el _test probado y la confirmación de Julian. "
                       "Guarda primero los scripts: el 5 te deja revertir.", objectName="alerta")
            l.setWordWrap(True)
            v.addWidget(l)
            self.tabs = QTabWidget()
            for k, txt in scripts.items():
                e = QPlainTextEdit(txt)
                e.setReadOnly(True)
                self.tabs.addTab(e, k.replace("_", " ", 1).replace("_", " "))
            v.addWidget(self.tabs, 1)
            f = QHBoxLayout()
            f.addWidget(boton("Copiar este", "secundario", self.copiar))
            f.addWidget(boton("Guardar todos (.sql)...", "primario", self.guardar))
            f.addStretch(1)
            f.addWidget(boton("Cerrar", "plano", self.accept))
            v.addLayout(f)

        def copiar(self):
            QApplication.clipboard().setText(self.tabs.currentWidget().toPlainText())

        def guardar(self):
            d = QFileDialog.getExistingDirectory(self, "Carpeta para los scripts")
            if not d:
                return
            sub = os.path.join(d, "arreglo_sp_%s" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
            os.makedirs(sub, exist_ok=True)
            for k, txt in self.scripts.items():
                with open(os.path.join(sub, k + ".sql"), "w", encoding="utf-8-sig") as fh:
                    fh.write(txt)
            QApplication.clipboard().setText(sub)
            self.setWindowTitle(self.windowTitle() + "  ·  guardados en " + sub)

    class Reporteria(QDialog):          # nuevo 1.4
        def __init__(self, padre):
            super().__init__(padre)
            self.setWindowTitle("Reportería · tabla resumen")
            self.resize(900, 600)
            self.v_padre, self.r, self.hilo, self.res = padre, None, None, None
            v = QVBoxLayout(self)
            l = QLabel("¿El reporte sale sin montos? Primero diagnostica (solo lectura). Repoblar llena únicamente lo "
                       "que falta (@borrar = 0). El rango es por día de ingreso, no por fecha de emisión.",
                       objectName="suave")
            l.setWordWrap(True)
            v.addWidget(l)
            ayer = QDate.currentDate().addDays(-1)
            f = QHBoxLayout()
            self.c_pais = QComboBox()
            for cod, (nom, _) in RESUMEN_PAIS.items():
                self.c_pais.addItem("%s (%d)" % (nom, cod), cod)
            self.c_pais.currentIndexChanged.connect(lambda _: self.invalidar())
            f.addWidget(self.c_pais)
            self.fechas = []
            for texto in ("Desde", "Hasta"):
                f.addWidget(QLabel(texto, objectName="suave"))
                e = QDateEdit(ayer)
                e.setCalendarPopup(True)
                e.setDisplayFormat("dd/MM/yyyy")
                e.dateChanged.connect(lambda _: self.invalidar())
                self.fechas.append(e)
                f.addWidget(e)
            f.addStretch(1)
            v.addLayout(f)
            f = QHBoxLayout()
            f.addWidget(QLabel("SP", objectName="suave"))
            self.e_sp = QLineEdit(SP_REPOBLAR)
            f.addWidget(self.e_sp, 1)
            v.addLayout(f)
            self.l_aviso = QLabel("")
            self.l_aviso.setWordWrap(True)
            self.l_aviso.setVisible(False)
            v.addWidget(self.l_aviso)
            self.salida = QPlainTextEdit()
            self.salida.setReadOnly(True)
            v.addWidget(self.salida, 1)
            f = QHBoxLayout()
            self.b_diag = boton("Diagnosticar", "primario", self.diagnosticar)
            self.b_pob = boton("Repoblar...", "secundario", self.repoblar)
            self.b_pob.setEnabled(False)
            f.addWidget(self.b_diag)
            f.addWidget(self.b_pob)
            f.addWidget(boton("Copiar SQL para SSMS", "plano", self.copiar_sql))
            f.addStretch(1)
            self.b_cerrar = boton("Cerrar", "plano", self.reject)
            f.addWidget(self.b_cerrar)
            v.addLayout(f)
            self.reloj = QTimer(self)
            self.reloj.timeout.connect(self.revisar_hilo)

        def reject(self):
            if self.hilo is None:                 # no se cierra con el SP corriendo
                super().reject()

        def datos(self):
            return (self.c_pais.currentData(), self.fechas[0].date().toPython(), self.fechas[1].date().toPython())

        def avisar(self, texto, tono):
            if AV:
                AV.aplicar(self.l_aviso, texto, tono)
            else:
                self.l_aviso.setText(texto)
                self.l_aviso.setVisible(bool(texto))

        def invalidar(self):
            self.r = None
            self.b_pob.setEnabled(False)
            self.avisar("", "")

        def copiar_sql(self):
            try:
                QApplication.clipboard().setText(script_ssms_reporteria(*self.datos(), sp=self.e_sp.text()))
                self.avisar("SQL copiado. El EXEC va comentado.", "ok")
            except ValueError as ex:
                self.avisar(str(ex), "warn")

        def diagnosticar(self):
            self.invalidar()
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                if self.v_padre.c is None:
                    self.v_padre.c = conexion()
                self.r = diagnosticar_reporteria(self.v_padre.c, *self.datos())
                self.salida.setPlainText(texto_reporteria(self.r))
                if self.r["faltan"]:
                    self.avisar("Faltan %d de %d documentos en el resumen." % (self.r["faltan"], self.r["docs"]), "warn")
                    self.b_pob.setEnabled(True)
                else:
                    self.avisar("No falta nada por poblar (%d documentos). Si el reporte sale sin montos, mira los no "
                                "autorizados de abajo." % self.r["docs"], "ok")
            except Exception as ex:
                self.avisar("No pude diagnosticar: %s" % ex, "bad")
            finally:
                QApplication.restoreOverrideCursor()

        def repoblar(self):
            if not self.r:
                return
            nom = RESUMEN_PAIS[self.r["pais"]][0]
            palabra, ok = QInputDialog.getText(
                self, "Repoblar reportería",
                "Se va a ESCRIBIR en la base de %s.\n%s, %s a %s: faltan %d documentos.\n\nEscribe %s para seguir:"
                % (self.v_padre.c.get("servidor", "?"), nom, self.r["desde"], self.r["hasta"], self.r["faltan"],
                   PALABRA_REPOBLAR))
            if not ok:
                return
            args = (self.v_padre.c, self.r["pais"], self.r["desde"], self.r["hasta"], palabra.strip(), self.e_sp.text())
            self.res = {}

            def trabajo():
                try:
                    self.res["corrio"] = repoblar_reporteria(*args)
                except Exception as ex:
                    self.res["error"] = ex
            self.hilo = threading.Thread(target=trabajo, daemon=True)
            for w in (self.b_diag, self.b_pob, self.b_cerrar, self.c_pais, self.e_sp, *self.fechas):
                w.setEnabled(False)
            self.avisar("Repoblando... puede tardar varios minutos. No cierres la ventana.", "warn")
            self.hilo.start()
            self.reloj.start(500)

        def revisar_hilo(self):
            if self.hilo.is_alive():
                return
            self.reloj.stop()
            self.hilo = None
            for w in (self.b_diag, self.b_cerrar, self.c_pais, self.e_sp, *self.fechas):
                w.setEnabled(True)
            if "error" in self.res:
                self.invalidar()
                self.avisar("No se repobló: %s" % self.res["error"], "bad")
                return
            if not self.res["corrio"]:
                self.invalidar()
                self.avisar("Ya hay otra ejecución de ese SP en curso. Espera y vuelve a diagnosticar.", "warn")
                return
            antes = self.r["faltan"]
            self.diagnosticar()                   # verificación: volver a contar
            if self.r is None:
                return
            quedan = self.r["faltan"]
            if quedan:
                self.avisar("El SP terminó pero aún faltan %d (antes %d). Revisa el SP: puede estar cancelado por el "
                            "job del servidor o por el control de emergencia." % (quedan, antes),
                            "bad" if quedan == antes else "warn")
            else:
                self.avisar("Listo: se poblaron los %d que faltaban. Genera el reporte de nuevo." % antes, "ok")

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Diagnóstico de SP  v%s" % VERSION)
            self.setMinimumSize(900, 600)
            self.c, self.rep = None, None
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 10)
            col.setSpacing(10)
            col.addWidget(QLabel("Diagnóstico de SP", objectName="titulo"))
            l = QLabel("¿La factura sale como «Consumidor Final» o sin detalles? Escribe el comprobante o el folio. "
                       "Ejecuto cada SP del emisor con ese caso dentro de una transacción que se deshace (no queda "
                       "nada guardado) y te digo cuál devuelve vacío.", objectName="suave")
            l.setWordWrap(True)
            col.addWidget(l)
            fila = QHBoxLayout()
            self.e_valor = QLineEdit()
            self.e_valor.setPlaceholderText("Comprobante, folio o id_apiclient")
            self.e_valor.setMinimumWidth(320)
            self.e_valor.returnPressed.connect(self.diagnosticar)
            fila.addWidget(self.e_valor)
            fila.addWidget(QLabel("País", objectName="suave"))
            self.c_pais = QComboBox()
            self.c_pais.addItems(["Automático"] + list(PAISES))
            fila.addWidget(self.c_pais)
            fila.addWidget(boton("Diagnosticar", "primario", self.diagnosticar))
            fila.addWidget(boton("Ver texto del SP", "secundario", self.ver_texto))
            fila.addWidget(boton("JSON del caso", "secundario", self.ver_json))
            fila.addWidget(boton("Arreglo guiado...", "secundario", self.arreglo))
            fila.addWidget(boton("Copiar informe", "plano", self.copiar))
            fila.addWidget(boton("Reportería...", "secundario", self.reporteria))   # nuevo 1.4
            fila.addStretch(1)
            col.addLayout(fila)
            self.l_peso = QLabel("", objectName="suave")
            self.l_peso.setWordWrap(True)
            col.addWidget(self.l_peso)
            self.l_caso = QLabel("", objectName="conteo")
            self.l_caso.setWordWrap(True)
            col.addWidget(self.l_caso)
            sp = QSplitter(Qt.Orientation.Vertical)
            caja = QFrame(objectName="tarjeta")
            cv = QVBoxLayout(caja)
            self.t = QTableWidget(0, 4)
            self.t.setHorizontalHeaderLabels(["Estado", "Parte", "SP", "Qué pasa"])
            self.t.verticalHeader().setVisible(False)
            self.t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.t.horizontalHeader().setStretchLastSection(True)
            self.t.setWordWrap(True)
            for i, w in enumerate((90, 170, 300)):
                self.t.setColumnWidth(i, w)
            self.t.itemSelectionChanged.connect(self.mostrar)
            cv.addWidget(self.t)
            sp.addWidget(caja)
            self.det = QPlainTextEdit()
            self.det.setReadOnly(True)
            sp.addWidget(self.det)
            sp.setSizes([320, 260])
            col.addWidget(sp, 1)
            pie = QHBoxLayout()
            self.l_estado = QLabel("Solo lectura: no se modifica ningún SP ni se guarda nada en la base.",
                                   objectName="suave")
            pie.addWidget(self.l_estado, 1)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma"))
            col.addLayout(pie)
            if valor:
                self.e_valor.setText(valor)

        def _parte(self):
            i = self.t.currentRow()
            return self.rep["partes"][i] if self.rep and 0 <= i < len(self.rep["partes"]) else None

        def diagnosticar(self):
            v = self.e_valor.text().strip()
            if not v:
                self.l_estado.setText("Escribe un comprobante o folio.")
                return
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self.l_estado.setText("Diagnosticando %s..." % v)
            QApplication.processEvents()
            try:
                if self.c is None:
                    self.c = conexion()
                pais = None if self.c_pais.currentIndex() == 0 else self.c_pais.currentText()
                self.rep = diagnosticar(self.c, v, pais)
                self.pintar()
                self.l_estado.setText("Listo. Nada quedó guardado en la base (todo se ejecutó con ROLLBACK).")
            except Exception as ex:
                self.l_estado.setText("No pude diagnosticar: %s" % ex)
            finally:
                QApplication.restoreOverrideCursor()

        def pintar(self):
            r = self.rep
            malos = [p for p in r["peso"] if p["nivel"] != "OK"]
            if malos:
                self.l_peso.setObjectName("alerta")
                self.l_peso.setText("⚠ " + " · ".join("BD %s: %.1f GB de datos (%s%% del tope de 10 GB de Express)"
                                                      % (p["base"], p["datos_mb"] / 1024, p["pct"]) for p in malos))
            else:
                self.l_peso.setObjectName("suave")
                top = r["peso"][:3]
                self.l_peso.setText("Bases: " + " · ".join("%s %.1f GB" % (p["base"], p["datos_mb"] / 1024) for p in top)
                                    if top else "")
            self.l_peso.style().unpolish(self.l_peso)
            self.l_peso.style().polish(self.l_peso)
            c = r.get("caso")
            txt = ("Comprobante %s · id_apiclient %s · emisor %s · país %s · %s" % (
                c.get("numero_comprobante"), c.get("id_apiclient"), c.get("id_emisor"), r.get("pais") or "?",
                str(c.get("fecha_in"))[:19])) if c else ""
            if r["avisos"]:
                txt += ("\n" if txt else "") + "\n".join("⚠ " + a for a in r["avisos"])
            self.l_caso.setText(txt)
            self.t.setRowCount(0)
            for p in r["partes"]:
                i = self.t.rowCount()
                self.t.insertRow(i)
                vals = (p["nivel"], p["parte"], p["sp"] + ("  (propio)" if p["personalizado"] else ""), p["mensaje"])
                for j, v in enumerate(vals):
                    it = QTableWidgetItem(v)
                    if j == 0:
                        it.setForeground(QColor(T.get(TONO.get(p["nivel"], "muted"), "#9BA8BE")))
                        f = QFont()
                        f.setBold(True)
                        it.setFont(f)
                    self.t.setItem(i, j, it)
            self.t.resizeRowsToContents()
            malo = next((i for i, p in enumerate(r["partes"]) if p["nivel"] == "ERROR"), 0 if r["partes"] else None)
            if malo is not None:
                self.t.selectRow(malo)

        def mostrar(self):
            p = self._parte()
            if not p:
                return
            out = ["%s · %s (%s)" % (p["parte"], p["sp"], p["desc"]), p["mensaje"], ""]
            if p["escribe"]:
                out.append("Escribe en: %s (se deshizo con ROLLBACK)" % ", ".join(p["escribe"]))
            for k, (cols, filas) in enumerate(p["conjuntos"], 1):
                out.append("— Resultado %d: %d fila(s)" % (k, len(filas)))
                out.append(" | ".join(str(x) for x in cols))
                for f in filas[:50]:
                    out.append(" | ".join("" if x is None else str(x) for x in f))
                out.append("")
            if p["ejecutado"] and not p["conjuntos"]:
                out.append("(no devolvió ningún resultado)")
            self.det.setPlainText("\n".join(out))

        def ver_texto(self):
            p = self._parte()
            if p:
                self.det.setPlainText(p["texto"] or "(sin texto)")

        def ver_json(self):
            if not self.rep or not self.rep.get("caso"):
                self.l_estado.setText("Diagnostica un caso primero.")
                return
            try:
                import visor_json as VJ
                c = self.rep["caso"]
                txt = json_caso(self.c, c.get("id"))
                if not txt:
                    self.l_estado.setText("Ese intento no trae JSON ni trama.")
                    return
                VJ.abrir(self, txt, "JSON · comprobante %s · id_apiclient %s" % (c.get("numero_comprobante"),
                                                                                  c.get("id_apiclient")))
            except Exception as ex:
                self.l_estado.setText("No pude abrir el JSON: %s" % ex)

        def arreglo(self):
            p = self._parte()
            if not p or not p["texto"] or not self.rep.get("caso"):
                self.l_estado.setText("Diagnostica un caso y elige el SP que quieres arreglar.")
                return
            try:
                s = scripts_arreglo(p["sp"], p["texto"], self.rep["caso"].get("id_apiclient"))
            except ValueError as ex:
                self.l_estado.setText(str(ex))
                return
            Scripts(self, p["sp"], s).exec()

        def reporteria(self):
            Reporteria(self).exec()

        def copiar(self):
            if self.rep:
                QApplication.clipboard().setText(informe_texto(self.rep))
                self.l_estado.setText("Informe copiado.")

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
    ap = argparse.ArgumentParser(description="Diagnóstico de SP del FLIP (solo lectura; los SP se ejecutan con ROLLBACK).")
    ap.add_argument("valor", nargs="?", help="comprobante, folio o id_apiclient (sin nada abre la ventana)")
    ap.add_argument("--pais", choices=PAISES)
    ap.add_argument("--sin-ejecutar", action="store_true", help="solo ubica los SP, no los ejecuta")
    ap.add_argument("--config", help="ruta del mySatcom.config")
    ap.add_argument("--gui", action="store_true")
    a = ap.parse_args(argv)
    if a.valor and not a.gui:
        rep = diagnosticar(conexion(a.config), a.valor, a.pais, not a.sin_ejecutar)
        print(informe_texto(rep))
        return 1 if any(p["nivel"] == "ERROR" for p in rep["partes"]) else 0
    try:
        gui(valor=a.valor)
    except ImportError:
        print("Falta la libreria de la interfaz:  pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    try:
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Diagnóstico de SP")
    sys.exit(main())
