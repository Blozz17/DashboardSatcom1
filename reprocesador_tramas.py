#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reprocesador_tramas.py - Reprocesador de tramas FLIP / OPERA Cloud  v2.2

Flujo:  1. Conectar (mySatcom.config o login manual tipo SSMS, con deteccion de instancias)
        2. Elegir base, tabla y columna de la trama
        3. Buscar comprobantes en la BD, en logs de OPERA o en JSON / tramas pegadas
        4. Revisar, marcar y enviar el JSON decodificado al API (los secuenciales se protegen)

Interfaz en PySide6 con el tema compartido El Diablo (satcom_theme.py junto a este archivo),
igual que el resto de modulos del dashboard. Sin satcom_theme.py usa los mismos colores igual.

Requisitos: Python 3.8+ en Windows
    pip install PySide6-Essentials pyodbc        (o python-tds si no hay driver ODBC)
Las claves de la BD solo viven en memoria. La del API, si se guarda, va cifrada con DPAPI.

Powered by: Julian Arroyave
"""
import base64
import binascii
import csv
import gzip
import bisect
import json
import os
import queue
import re
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime
from xml.dom import minidom

# Dos formas de hablar con SQL Server (se usa la que funcione):
#   1. pyodbc + cualquier driver ODBC instalado (18, 17, 13, Native Client, 'SQL Server')
#   2. python-tds: protocolo TDS en Python puro, sin ODBC (sirve aunque no haya driver
#      o aunque el driver sea de 32 bits y Python de 64, o al reves)
try:
    import pyodbc
except ImportError:
    pyodbc = None
try:
    import pytds
except ImportError:
    pytds = None

APP_TITULO = "Reprocesador de tramas"
VERSION = "2.9.4"                  # cambio 2.9.4 (11/12/2026): búsqueda por rango de números (244046..244078, 244046..78, «desde 46 hasta 78» con el prefijo); solo arma la lista de valores. 2.9.2 (03/12/2026): al restaurar con emitidos no baja filas que subieron; modo a mano devuelve el secuencial enseguida; regla CR en «anterior»; fila sugerida por el número de la BD; usuario del API cifrado y sin respaldo b64. 2.9.1: config y ofuscación desde satcom_core. 2.9: Basic del API con credenciales ofuscadas (probado en lab: en claro da 401) y HTTP 200 sin número fiscal cuenta como error
# cambio v2.8: Configurar del API se llena con UsuarioAPI/ClaveAPI/ApiUrl del mySatcom.config
# cambio v2.7: el envío con secuencial ya no se cuelga (espera de bloqueo acotada y aviso de quién bloquea)
# cambio v2.6: la prueba del API ubica el puerto donde responde FLIP (lab: 9011 era ApiV5)
APP_VERSION = VERSION
# cambio v2.5: FLIP vive en el sitio APICLIENT (ApiClientV5, PoolApiClient, 9040 / HTTPS 442). El sitio API (ApiV5,
# PoolAPI, 9010 / HTTPS 444) es el nucleo interno: no recibe tramas de FLIP.
URL_DEFAULT = "http://localhost:9040/api/flip/integracion/procesar"
B64_RE = re.compile(r"[A-Za-z0-9+/=]{40,}")

RESUMEN = ["HotelCode", "BillNo", "FolioType", "FiscalFolioId", "Command",
           "BusinessDate", "CountryCode", "PropertyTaxNumber"]

# Columnas que la app sabe usar (si la tabla no las tiene, se omiten)
CAMPOS = ["id", "numero_comprobante", "id_externo", "fecha_in", "estado",
          "detalle_proceso", "id_emisor", "id_apiclient", "id_comprobante"]

MODOS_AUTH = ["Bearer (login previo)", "Basic Auth", "Headers (UsuarioAPI / ClaveAPI)", "Sin autenticación"]
ESTADOS_FILTRO = ["Pendientes (estado vacío)", "Ya procesados (con estado)", "Todos"]
AUTH_SQL = ["Autenticación SQL Server", "Autenticación de Windows"]



# Tokens para colorear el JSON (texto/clave, numero, literal, llaves)
JSON_TOKEN_RE = re.compile(r'("(?:\\.|[^"\\\n])*")(\s*:)?|(-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)'
                           r'|\b(true|false|null)\b|([{}\[\]])')

# ---------------- SQL: colores tipo SSMS y formato ----------------
SQL_TOKEN_RE = re.compile(
    r"(?P<com>--[^\n]*|/\*.*?(?:\*/|\Z))"
    r"|(?P<str>N?'(?:''|[^'])*(?:'|\Z))"
    r"|(?P<br>\[(?:\]\]|[^\]])*(?:\]|\Z))"
    r"|(?P<qi>\"(?:\"\"|[^\"])*(?:\"|\Z))"
    r"|(?P<num>\b0x[0-9A-Fa-f]+\b|(?<![\w@#$])\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"
    r"|(?P<pal>[@#]{0,2}[^\W\d][\w@$#]*)"
    r"|(?P<op><>|!=|>=|<=|\+=|-=|\*=|/=|::|[(),;.*=<>+\-/%&|^~!])"
    r"|(?P<esp>\s+)|(?P<otro>.)", re.S)
# Reservadas de T-SQL: no pueden ser nombres sin corchetes, asi que pasarlas a MAYUSCULA no cambia nada
SQL_RESERVADAS = set("""ADD ALL ALTER AND ANY AS ASC AUTHORIZATION BACKUP BEGIN BETWEEN BREAK BROWSE BULK BY CASCADE
CASE CHECK CHECKPOINT CLOSE CLUSTERED COALESCE COLLATE COLUMN COMMIT COMPUTE CONSTRAINT CONTAINS CONTAINSTABLE CONTINUE
CONVERT CREATE CROSS CURRENT CURRENT_DATE CURRENT_TIME CURRENT_TIMESTAMP CURRENT_USER CURSOR DATABASE DBCC DEALLOCATE
DECLARE DEFAULT DELETE DENY DESC DISK DISTINCT DISTRIBUTED DOUBLE DROP DUMP ELSE END ERRLVL ESCAPE EXCEPT EXEC EXECUTE
EXISTS EXIT EXTERNAL FETCH FILE FILLFACTOR FOR FOREIGN FREETEXT FREETEXTTABLE FROM FULL FUNCTION GOTO GRANT GROUP
HAVING HOLDLOCK IDENTITY IDENTITY_INSERT IDENTITYCOL IF IN INDEX INNER INSERT INTERSECT INTO IS JOIN KEY KILL LEFT LIKE
LINENO LOAD MERGE NATIONAL NOCHECK NONCLUSTERED NOT NULL NULLIF OF OFF OFFSETS ON OPEN OPENDATASOURCE OPENQUERY
OPENROWSET OPENXML OPTION OR ORDER OUTER OVER PERCENT PIVOT PLAN PRECISION PRIMARY PRINT PROC PROCEDURE PUBLIC
RAISERROR READ READTEXT RECONFIGURE REFERENCES REPLICATION RESTORE RESTRICT RETURN REVERT REVOKE RIGHT ROLLBACK ROWCOUNT
ROWGUIDCOL RULE SAVE SCHEMA SELECT SESSION_USER SET SETUSER SHUTDOWN SOME STATISTICS SYSTEM_USER TABLE TABLESAMPLE
TEXTSIZE THEN TO TOP TRAN TRANSACTION TRIGGER TRUNCATE TRY_CONVERT TSEQUAL UNION UNIQUE UNPIVOT UPDATE UPDATETEXT USE
USER VALUES VARYING VIEW WAITFOR WHEN WHERE WHILE WITH WITHIN WRITETEXT""".split())
# Otras palabras que se pintan de azul pero se dejan como las escribiste (podrian ser nombres de columna)
SQL_OTRAS = set("""NOLOCK READUNCOMMITTED READPAST UPDLOCK ROWLOCK TABLOCK NOWAIT OFFSET ROWS ROW ONLY NEXT FIRST
PARTITION NOCOUNT XACT_ABORT OUTPUT GO TRY CATCH THROW RETURNS APPLY TIES MAX INT BIGINT SMALLINT TINYINT BIT DECIMAL
NUMERIC MONEY FLOAT REAL DATE DATETIME DATETIME2 SMALLDATETIME DATETIMEOFFSET TIME CHAR VARCHAR NCHAR NVARCHAR TEXT
NTEXT VARBINARY BINARY UNIQUEIDENTIFIER XML SYSNAME""".split())
SQL_LOGICOS = {"AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE", "BETWEEN", "EXISTS", "ALL", "ANY", "SOME", "CROSS",
               "INNER", "OUTER", "JOIN", "LEFT", "RIGHT", "FULL"}            # en SSMS salen en gris
SQL_FUNCIONES = set("""ABS AVG CAST CEILING CHARINDEX CHOOSE COALESCE CONCAT CONCAT_WS CONVERT COUNT COUNT_BIG
DATEADD DATEDIFF DATEFROMPARTS DATENAME DATEPART DAY DB_NAME DENSE_RANK EOMONTH FLOOR FORMAT GETDATE GETUTCDATE IIF
ISDATE ISJSON ISNULL ISNUMERIC JSON_QUERY JSON_VALUE LAG LEAD LEFT LEN LOWER LTRIM MAX MIN MONTH NEWID NTILE NULLIF
OBJECT_ID OBJECT_NAME OPENJSON PATINDEX QUOTENAME RANK REPLACE REPLICATE REVERSE RIGHT ROUND ROW_NUMBER RTRIM
SCHEMA_NAME SCOPE_IDENTITY SIGN SPACE STR STRING_AGG STRING_SPLIT STUFF SUBSTRING SUM SYSDATETIME TRANSLATE TRIM
TRY_CAST TRY_CONVERT TRY_PARSE UPPER USER_NAME YEAR""".split())
_SQL_CLAUSULAS = {"SELECT", "FROM", "WHERE", "GROUP", "ORDER", "HAVING", "UNION", "EXCEPT", "INTERSECT", "OPTION",
                  "INSERT", "UPDATE", "DELETE", "SET", "VALUES", "DECLARE", "EXEC", "EXECUTE", "USE", "PRINT",
                  "RETURN", "IF", "WHILE", "ELSE", "TRUNCATE", "MERGE", "COMMIT", "ROLLBACK", "CREATE", "ALTER",
                  "DROP"}
_SQL_JOINS = {"JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "OUTER"}


def tokens_sql(sql: str):
    """[(tipo, texto, empieza_renglon)] sin los espacios. tipo: com, str, br, qi, num, pal, op, otro."""
    out, nl = [], True
    for m in SQL_TOKEN_RE.finditer(sql):
        if m.lastgroup == "esp":
            nl = nl or "\n" in m.group()
        elif m.lastgroup:
            out.append((m.lastgroup, m.group(), nl))
            nl = False
    return out


def formatear_sql(sql: str, sangria: int = 4) -> str:
    """Deja la consulta legible: reservadas en MAYUSCULA, una clausula por renglon, columnas una por renglon,
    AND/OR sangrados, JOIN en su renglon y subconsultas indentadas. No toca nombres, textos ni comentarios: la
    consulta hace exactamente lo mismo."""
    tk_ = tokens_sql(sql)
    sp = " " * sangria
    out, lin = [], ""
    st = {"nivel": 0, "cl": "", "lista": -1, "case": 0}   # cl = clausula actual; lista = indice donde empieza
    pila = []                                             # parentesis: (es_subconsulta, estado_guardado)
    prev = None                                           # (tipo, texto, clase) del token anterior
    pegar = False

    def sig(i):
        j = i + 1
        while j < len(tk_) and tk_[j][0] == "com":
            j += 1
        if j >= len(tk_):
            return ""
        return tk_[j][1].upper() if tk_[j][0] == "pal" else tk_[j][1]

    def prof():                                           # parentesis normales dentro de la subconsulta actual
        n = 0
        for sub, _ in reversed(pila):
            if sub:
                break
            n += 1
        return n

    def cortar(extra=0):
        nonlocal lin, pegar
        if lin.strip():
            out.append(lin.rstrip())
        lin = sp * (st["nivel"] + extra)
        pegar = False

    def poner(txt, clase, espacio=None):
        nonlocal lin, pegar
        if espacio is None:
            p = prev[1] if prev else ""
            pk = prev[2] if prev else ""
            if not lin.strip() or pegar or p in ("(", ".") or txt in (")", ",", ";", "."):
                espacio = False
            elif txt == "(":
                espacio = pk in ("kw", "log", "op") and not (pk == "kw" and p.upper() in SQL_OTRAS)
            else:
                espacio = True
        if not espacio and lin.strip() and _se_pegan(lin, txt):
            espacio = True                                # pegados formarian otro token (ej. "-" "-1" = comentario)
        lin += (" " if espacio else "") + txt
        pegar = False

    def lista_con_comas(j):
        n = c = 0
        for t, x, _ in tk_[j:]:
            X = x.upper()
            if t == "pal" and X == "CASE":
                c += 1
            elif t == "pal" and X == "END" and c:
                c -= 1
            elif c:
                continue
            elif t == "op" and x == "(":
                n += 1
            elif t == "op" and x == ")":
                if n == 0:
                    return False
                n -= 1
            elif n == 0 and t == "op" and x in (",", ";"):
                return x == ","
            elif n == 0 and t == "pal" and (X in _SQL_CLAUSULAS or X in _SQL_JOINS or X == "INTO"):
                return False
        return False

    def inicio_lista(i, X):
        j = i + 1
        if X in ("GROUP", "ORDER"):
            return j + 1 if j < len(tk_) and tk_[j][1].upper() == "BY" else j
        while j < len(tk_) and tk_[j][1].upper() in ("DISTINCT", "ALL"):
            j += 1
        if j < len(tk_) and tk_[j][1].upper() == "TOP":
            j += 1
            if j < len(tk_) and tk_[j][1] == "(":
                n = 0
                while j < len(tk_):
                    n += {"(": 1, ")": -1}.get(tk_[j][1], 0)
                    j += 1
                    if n == 0:
                        break
            else:
                j += 1
            while j < len(tk_) and tk_[j][1].upper() in ("PERCENT", "WITH", "TIES"):
                j += 1
        return j

    def entre_between(i):
        n = 0
        for t, x, _ in reversed(tk_[:i]):
            if t == "op" and x == ")":
                n += 1
            elif t == "op" and x == "(":
                if n == 0:
                    return False
                n -= 1
            elif n == 0 and t == "pal":
                X = x.upper()
                if X == "BETWEEN":
                    return True
                if X in ("AND", "OR", "WHERE", "ON", "HAVING", "WHEN", "THEN", "SELECT", "SET"):
                    return False
        return False

    for i, (t, x, nl) in enumerate(tk_):
        if i == st["lista"]:                              # empieza la lista de columnas: una por renglon
            cortar(1)
        if t == "com":
            if nl and lin.strip():
                cortar(1 if st["lista"] >= 0 else 0)
            poner(x, "com")
            if x.startswith("--"):
                ind = len(lin) - len(lin.lstrip())
                if lin.strip():
                    out.append(lin.rstrip())
                lin = " " * ind
            prev = (t, x, "com")
            continue
        if t == "pal":
            X = x.upper()
            tras_punto = prev is not None and prev[1] == "."
            if tras_punto:
                clase = "id"
            elif X in SQL_FUNCIONES and sig(i) == "(":
                clase, x = "fn", X
            elif X in SQL_LOGICOS:
                clase, x = "log", X
            elif X in SQL_RESERVADAS:
                clase, x = "kw", X
            elif X in SQL_OTRAS:
                clase = "kw"
                if pila and pila[-1][1].get("_hint"):    # WITH (NOLOCK): ahi si es palabra clave
                    x = X
            else:
                clase = "id"
            if clase not in ("kw", "log") or tras_punto:
                if X == "GO" and nl:
                    pass
                else:
                    poner(x, clase)
                    prev = (t, x, clase)
                    continue
            p = prev[1].upper() if prev else ""
            if X == "GO" and (nl or prev is None):
                cortar()
                poner(x, clase)
                cortar()
                out.append("")
                st.update(cl="", lista=-1)
                prev = (t, x, clase)
                continue
            if X == "CASE":
                st["case"] += 1
                poner(x, clase)
                prev = (t, x, clase)
                continue
            if X == "END" and st["case"]:
                st["case"] -= 1
                poner(x, clase)
                prev = (t, x, clase)
                continue
            if st["case"] or prof():
                poner(x, clase)
                prev = (t, x, clase)
                continue
            if X == "BEGIN":
                cortar()
                poner(x, clase)
                if sig(i) not in ("TRAN", "TRANSACTION", "DISTRIBUTED"):
                    st["nivel"] += 1
                st.update(cl="BEGIN", lista=-1)
                prev = (t, x, clase)
                continue
            if X == "END":
                st["nivel"] = max(0, st["nivel"] - 1)
                cortar()
                poner(x, clase)
                st.update(cl="END", lista=-1)
                prev = (t, x, clase)
                continue
            empieza = X in _SQL_CLAUSULAS
            if X == "WITH" and (prev is None or p == ";" or not lin.strip()):
                empieza = True
            if X in ("DELETE", "UPDATE", "INSERT") and p in ("ON", "FOR", "AFTER", "OF", ",", "INSTEAD"):
                empieza = False
            if X == "SET" and p in ("ON", "OFF"):
                empieza = False
            if X == "IF" and p == "ELSE":
                empieza = False
            es_join = X in _SQL_JOINS and p not in _SQL_JOINS and sig(i) != "(" and \
                (X == "JOIN" or sig(i) in ("JOIN", "OUTER", "APPLY") or
                 sig(i) in ("LOOP", "HASH", "MERGE"))
            if empieza:
                cortar()
                poner(x, clase)
                st["cl"], st["lista"] = X, -1
                if X in ("SELECT", "GROUP", "ORDER"):
                    j = inicio_lista(i, X)
                    if lista_con_comas(j):
                        st["lista"] = j
            elif es_join:
                cortar()
                poner(x, clase)
                st["cl"], st["lista"] = "JOIN", -1
            elif X in ("AND", "OR") and st["cl"] in ("WHERE", "HAVING", "JOIN") and not entre_between(i):
                cortar(1)
                poner(x, clase)
            else:
                poner(x, clase)
            prev = (t, x, clase)
            continue
        if t == "op":
            if x == "(":
                sub = sig(i) in ("SELECT", "WITH")
                poner("(", "op")
                ind = (len(lin) - len(lin.lstrip())) // sangria      # sangria del renglon donde abre
                pila.append((sub, dict(st, _ind=ind, _hint=bool(prev) and prev[1].upper() == "WITH" and not sub)))
                if sub:
                    st.update(nivel=ind + 1, lista=-1, case=0, cl="")
                    cortar()
            elif x == ")":
                sub, guardado = pila.pop() if pila else (False, None)
                if sub:
                    ind = guardado.pop("_ind")
                    st.clear()
                    st.update(guardado)
                    cortar()
                    lin = sp * ind
                    poner(")", "op", espacio=False)
                else:
                    poner(")", "op")
            elif x == ",":
                poner(",", "op")
                if st["lista"] >= 0 and i > st["lista"] and not prof() and not st["case"]:
                    cortar(1)
            elif x == ";":
                poner(";", "op")
                cortar()
                out.append("")
                st.update(cl="", lista=-1)
            elif x in ("-", "+", "~") and (prev is None or prev[2] in ("op", "kw", "log") and prev[1] != ")"):
                poner(x, "op")
                pegar = True                              # signo de un numero: sin espacio
            else:
                poner(x, "op")
            prev = (t, x, "op")
            continue
        poner(x, t)                                       # textos, numeros, [nombres], "nombres"
        prev = (t, x, t)
    cortar()
    res = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")
    return res


def _se_pegan(a: str, b: str) -> bool:
    x, y = a[-1], b[0]
    pal = re.compile(r"[\w@#$]")
    if pal.match(x) and pal.match(y):
        return True
    if x + y in ("--", "/*", "*/", "<>", ">=", "<=", "!=", "<=", "+=", "-=", "*=", "/=", "::", "N'"):
        return True
    return x == "." and y.isdigit() and len(a) > 1 and a[-2].isdigit()


def _clase_sql(m, txt):
    """Clase de color de un token SQL (para resaltar): kw, log, fn, sis, str, com, op, num o ''."""
    g = m.lastgroup
    if g in ("com", "str", "num"):
        return g
    if g == "op":
        return "op"
    if g != "pal":
        return ""
    x = m.group().upper()
    antes = txt[max(0, m.start() - 1):m.start()]
    if x.startswith("@@"):
        return "fn"
    if antes == ".":
        return "sis" if txt[max(0, m.start() - 4):m.start()].lower() == "sys." else ""
    if x in ("SYS", "INFORMATION_SCHEMA") and txt[m.end():m.end() + 1] == ".":
        return "sis"
    if x in SQL_FUNCIONES and re.match(r"\s*\(", txt[m.end():m.end() + 40]):
        return "fn"
    if x in SQL_LOGICOS:
        return "log"
    if x in SQL_RESERVADAS or x in SQL_OTRAS:
        return "kw"
    return ""


def ruta_icono():
    """El .ico: primero el empaquetado dentro del .exe (_MEIPASS), luego junto al .exe / .py.
    Prefiere uno que se llame como el programa; si no, el primero que encuentre."""
    carpetas = [getattr(sys, "_MEIPASS", ""), _base_dir(), os.path.dirname(os.path.abspath(__file__))]
    nombre = os.path.splitext(os.path.basename(sys.executable if getattr(sys, "frozen", False) else __file__))[0]
    for d in carpetas:
        if not d or not os.path.isdir(d):
            continue
        icos = sorted(x for x in os.listdir(d) if x.lower().endswith(".ico"))
        if icos:
            preferido = next((x for x in icos if os.path.splitext(x)[0].lower() == nombre.lower()), icos[0])
            return os.path.join(d, preferido)
    return None


def _base_dir():
    aqui = os.path.dirname(os.path.abspath(__file__))
    if getattr(sys, "frozen", False) and aqui.startswith(getattr(sys, "_MEIPASS", "\0")):
        return os.path.dirname(sys.executable)      # congelado como modulo: junto al .exe
    return aqui                                     # script (tambien cuando el .exe lo corre desde su carpeta)


def _datos_dir():                                    # nuevo: settings, errores y logs_envio van a la sesion (portable)
    try:
        import satcom_sesion
        return satcom_sesion.carpeta_datos(_base_dir())
    except ImportError:
        return _base_dir()


SETTINGS_PATH = os.path.join(_datos_dir(), "reprocesador_settings.json")   # cambio: _datos_dir()


def _candado(accion):                                # nuevo: candado de solo lectura (satcom_sesion)
    """Sin satcom_sesion no hay candado. Restaurar una copia de secuenciales no pasa por aqui: siempre se permite."""
    try:
        import satcom_sesion
    except ImportError:
        return
    satcom_sesion.exigir_escritura(accion)


def _en_solo_lectura():                              # nuevo
    try:
        import satcom_sesion
        return satcom_sesion.solo_lectura()
    except ImportError:
        return False
SETTINGS_DEFAULT = {
    "servidores_recientes": [], "servidor": "", "auth_sql": AUTH_SQL[0], "usuario_sql": "sa",
    "base": "", "tabla": "", "top": "200",
    "url_envio": URL_DEFAULT, "url_login": "", "plantilla_login": '{"usuario": "{usuario}", "clave": "{clave}"}',
    "campo_token": "token", "modo_auth": MODOS_AUTH[1],      # Basic Auth por defecto
    "usuario_api": "", "clave_api": "",                      # clave cifrada (DPAPI en Windows)
    "pausa_ms": "300", "ignorar_ssl": True, "guardar_log": True,
    "ofuscar_api": True,          # nuevo v2.9: FLIP valida Basic con usuario y clave OFUSCADOS (como en el mySatcom.config)
    "sec_base": "", "sec_tabla": "", "proteger_sec": True,
    "config_path": "", "sec_pendiente": None, "ultimo_log": "", "logs": [], "carpetas_json": [], "json_subcarpetas": True, "plegado": {},
    "estados_ok": [], "estados_error": [], "mapa_sec": {}, "sec_fila_manual": "", "sp_info": {},      # clasificacion manual de la columna estado (boton "Estados...")
}


def cargar_settings() -> dict:
    s = dict(SETTINGS_DEFAULT)
    guardado = {}
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            guardado = json.load(f)
        s.update(guardado)
    except Exception:
        pass
    if "clave_api" not in guardado or (s.get("modo_auth") == MODOS_AUTH[0] and not s.get("url_login")):
        s["modo_auth"] = MODOS_AUTH[1]       # ajustes viejos (Bearer sin login configurado) -> Basic
    s.setdefault("usuario_api", "")
    s.setdefault("clave_api", "")
    if not s.get("config_path"):                     # nuevo: el mySatcom.config que encontro el perfil de sesion
        try:
            import satcom_sesion
            cfg = satcom_sesion.perfil().get("config", "")
            if cfg and os.path.isfile(cfg):
                s["config_path"] = cfg
        except ImportError:
            pass
    return s


# ---- clave del API guardada cifrada: en Windows con DPAPI (solo tu usuario de Windows en este
#      equipo puede descifrarla); en otros sistemas solo se oculta con Base64.
def _dpapi(datos: bytes, cifrar: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(datos, len(datos))
    entrada = BLOB(len(datos), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    salida = BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if cifrar else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(entrada), None, None, None, None, 0x01, ctypes.byref(salida)):
        raise OSError("DPAPI no pudo procesar la clave")
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(salida.pbData)


def cifrar_clave(clave: str) -> str:
    if not clave:
        return ""
    datos = clave.encode("utf-8")
    if sys.platform.startswith("win"):
        try:
            return "dpapi:" + base64.b64encode(_dpapi(datos, True)).decode()
        except Exception:
            return ""                                  # cambio v2.9.2: sin DPAPI no se guarda (b64 es texto en claro)
    return "b64:" + base64.b64encode(datos).decode()


def usuario_api_guardado(s: dict) -> str:
    """nuevo v2.9.2: el usuario del API se guarda cifrado como la clave; uno viejo en claro se sigue leyendo."""
    v = str((s or {}).get("usuario_api") or "")
    return descifrar_clave(v) if v.startswith(("dpapi:", "b64:")) else v


def descifrar_clave(valor: str) -> str:
    try:
        if valor.startswith("dpapi:"):
            return _dpapi(base64.b64decode(valor[6:]), False).decode("utf-8")
        if valor.startswith("b64:"):
            return base64.b64decode(valor[4:]).decode("utf-8")
    except Exception:
        pass
    return ""


def guardar_settings(s: dict):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


# ======================================================================= mySatcom.config
def rutas_config_por_defecto() -> list:
    return [os.path.join(_base_dir(), "mySatcom.config"),
            os.path.join(os.getcwd(), "mySatcom.config"),
            r"C:\MySatcom\mySatcom.config"]


# cambio v2.9.1: config y ofuscación viven en satcom_core (núcleo común); aquí quedan los mismos nombres.
# El import va dentro de cada función porque una prueba extrae estas funciones sin el módulo completo.
def _parsear_conn_str(conn_str: str) -> dict:
    import satcom_core
    return satcom_core.parsear_cadena(conn_str)


def leer_mysatcom_config(ruta: str) -> dict:
    import satcom_core
    return satcom_core.leer_mysatcom_config(ruta)


def desofuscar_config(v: str) -> str:
    """UsuarioAPI / ClaveAPI del mySatcom.config (ClsString). Si no tiene ese formato se devuelve tal cual."""
    import satcom_core
    return satcom_core.desofuscar(v)


def ofuscar_config(v: str) -> str:
    """nuevo v2.9: inverso de desofuscar_config. Si el valor ya viene ofuscado se devuelve tal cual."""
    import satcom_core
    return satcom_core.ofuscar(v)


def sin_numero_fiscal(cuerpo) -> str:
    """nuevo v2.9: el API responde HTTP 200 aunque no emita (ej. 'Secuencial no configurado', FiscalFolioNo '--').
    Devuelve el motivo si la respuesta trae el número fiscal vacío; '' si se emitió o no se puede saber."""
    txt = str(cuerpo or "")
    try:
        data = json.loads(txt)
    except ValueError:
        data = None
    folio, mensajes = None, []

    def recorrer(x):
        nonlocal folio
        if isinstance(x, dict):
            for k, v in x.items():
                kl = re.sub(r"[^a-z]", "", str(k).lower())
                if kl in ("fiscalfoliono", "numerofiscal", "fiscalfolio") and not isinstance(v, (dict, list)):
                    folio = "" if v is None else str(v).strip()
                elif any(p in kl for p in ("mensaje", "message", "error", "detalle", "observacion")) \
                        and isinstance(v, str) and v.strip():
                    mensajes.append(v.strip())
                recorrer(v)
        elif isinstance(x, list):
            for v in x:
                recorrer(v)
    if data is not None:
        recorrer(data)
    else:
        m = re.search(r"N[uú]mero\s+Fiscal\s*:\s*(\S*)", txt, re.I)
        if m:
            folio = m.group(1).strip()
    if folio is None or folio.strip("-–— ").lower() not in ("", "null", "none", "0"):
        return ""
    detalle = "; ".join(dict.fromkeys(mensajes))[:300]
    return "El API respondió 200 pero sin número fiscal: no emitió" + (f" ({detalle})" if detalle else "") + "."


def url_api_desde_config(api_url: str, actual: str) -> str:
    """ApiClientUrl (o ApiUrl) del config ('http://localhost:9040/') + la ruta de envío que se este usando."""   # cambio v2.5
    if not api_url:
        return actual
    ruta = urllib.parse.urlparse(actual or URL_DEFAULT).path or urllib.parse.urlparse(URL_DEFAULT).path
    return api_url.rstrip("/") + "/" + ruta.lstrip("/")


# ======================================================================= SQL Server
# cambio v2.9.1: la conexión robusta (ODBC / rutas sin SQL Browser / python-tds) se movió a satcom_core
# para que la usen todas las herramientas. Aquí quedan los mismos nombres.
import satcom_core as _SC
instancias_locales = _SC.instancias_locales
instancias_red = _SC.instancias_red
drivers_odbc = _SC.drivers_odbc
arquitectura = _SC.arquitectura
_RUTA_OK = _SC._RUTA_OK
_es_local = _SC._es_local
puerto_instancia_local = _SC.puerto_instancia_local
puerto_por_browser = _SC.puerto_por_browser
variantes_servidor = _SC.variantes_servidor
_es_error_de_red = _SC._es_error_de_red
_opciones_cifrado = _SC._opciones_cifrado
_error_de_atributo = _SC._error_de_atributo
_es_error_de_login = _SC._es_error_de_login
_CursorTDS = _SC._CursorTDS
_ConexionTDS = _SC._ConexionTDS
_conectar_tds = _SC._conectar_tds
_METODO_OK = _SC._METODO_OK
_DESCRIPCION = _SC._DESCRIPCION
conectar_sql = _SC.conectar_sql
driver_en_uso = _SC.driver_en_uso
ruta_usada = _SC.ruta_usada


def mensaje_sql(ex) -> str:
    """Traduce los errores más comunes del driver a algo entendible."""
    if isinstance(ex, BloqueoSQL):                     # nuevo v2.7: el mensaje ya viene armado, completo
        return str(ex)
    t = str(ex)
    tl = t.lower()
    if "xffffffff" in tl or "error 26" in tl or "buscar el servidor" in tl or "locating server" in tl:
        return ("No se encontró la instancia (error 26). Se probaron rutas alternativas sin éxito. "
                "Revisa que el servicio SQL Server este iniciado, o enciende el servicio 'SQL Server Browser', "
                "o escribe la instancia con puerto: SERVIDOR,PUERTO.")
    if "18456" in t or "login failed" in tl or "error de inicio de sesi" in tl:
        return "Usuario o clave incorrectos (error 18456)."
    if "4060" in t or "cannot open database" in tl:
        return "El usuario no tiene acceso a esa base de datos (error 4060)."
    m = re.findall(r"\]([^\[\]]+?)\s*\(\d+\)", t)
    return (m[-1] if m else t).strip()[:240]


def consultar(c: dict, base: str, sql: str, params=()):
    cn = conectar_sql(c, base)
    try:
        cur = cn.cursor()
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        return cols, cur.fetchall()
    finally:
        cn.close()


def listar_bases(c):
    _, rows = consultar(c, "master", "SELECT name FROM sys.databases WHERE database_id > 4 "
                                     "AND state_desc = 'ONLINE' AND HAS_DBACCESS(name) = 1 ORDER BY name")
    return [r[0] for r in rows]


def listar_tablas(c, base):
    """Tablas que tienen alguna columna con 'trama' en el nombre (si no hay, todas)."""
    _, rows = consultar(c, base, """
        SELECT s.name, t.name, MAX(CASE WHEN c.name LIKE '%trama%' THEN 1 ELSE 0 END)
        FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
        JOIN sys.columns c ON c.object_id = t.object_id
        GROUP BY s.name, t.name ORDER BY 3 DESC, s.name, t.name""")
    con_trama = [f"{r[0]}.{r[1]}" for r in rows if r[2]]
    return (con_trama, True) if con_trama else ([f"{r[0]}.{r[1]}" for r in rows], False)


def listar_columnas(c, base, tabla):
    _, rows = consultar(c, base, "SELECT name FROM sys.columns WHERE object_id = OBJECT_ID(?) "
                                 "ORDER BY column_id", (_qtabla(tabla),))
    return [r[0] for r in rows]


def _q(nombre: str) -> str:
    return "[" + nombre.replace("]", "]]") + "]"


def _qtabla(tabla: str) -> str:
    esquema, _, nombre = tabla.partition(".")
    return f"{_q(esquema)}.{_q(nombre)}" if nombre else _q(esquema)


def _lista(texto: str) -> list:
    return [x for x in re.split(r"[,\s;]+", texto.strip()) if x]


PROHIBIDAS_SQL = ("insert", "update", "delete", "merge", "drop", "alter", "truncate", "create", "exec",
                  "execute", "grant", "revoke", "deny", "backup", "restore", "dbcc", "shutdown", "kill",
                  "openrowset", "opendatasource", "bulk", "into", "sp_", "xp_")


def validar_sql_lectura(sql: str) -> str:
    """Solo deja pasar consultas de lectura. Retorna el SQL limpio o lanza ValueError."""
    sin_coment = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    sin_textos = re.sub(r"'(?:[^']|'')*'", "''", sin_coment)          # ignora lo que va entre comillas
    limpio = sin_textos.strip().rstrip(";").strip()
    if not limpio:
        raise ValueError("Escribe una consulta.")
    if not re.match(r"(?is)^(select|with)\b", limpio):
        raise ValueError("Solo se permiten consultas que empiecen por SELECT o WITH.")
    if ";" in limpio:
        raise ValueError("Escribe una sola consulta (sin ';' en medio).")
    for p in PROHIBIDAS_SQL:
        patron = rf"\b{p}\w*" if p.endswith("_") else rf"\b{p}\b"
        if re.search(patron, limpio, flags=re.I):
            raise ValueError(f"La consulta contiene '{p.rstrip('_')}': aqui solo se permiten lecturas.")
    return sql.strip().rstrip(";")


def sql_con_valores(sql: str, params: list) -> str:
    """Reemplaza cada '?' por su valor literal (para mostrar/editar la consulta)."""
    partes = sql.split("?")
    out = partes[0]
    for valor, resto in zip(params, partes[1:]):
        out += ("N'" + str(valor).replace("'", "''") + "'") + resto
    return out


def ref_completa(base: str, tabla: str) -> str:
    """[base].[esquema].[tabla] para que la consulta funcione sin importar la base activa."""
    return f"{_q(base)}.{_qtabla(tabla)}"


def _patron_ref(base: str, tabla: str):
    """Reconoce la tabla escrita con o sin corchetes, con o sin la base delante."""
    esquema, _, nombre = tabla.partition(".")
    p = lambda x: r"\[?" + re.escape(x) + r"\]?"
    return re.compile(rf"(?<![\w\].])(?:{p(base)}\s*\.\s*)?{p(esquema)}\s*\.\s*{p(nombre)}(?![\w\[])", re.I)


def cambiar_tabla_en_sql(sql: str, base_vieja: str, tabla_vieja: str, base_nueva: str, tabla_nueva: str):
    """Cambia la tabla vieja por la nueva en la consulta. Retorna (sql, cuantos_reemplazos)."""
    return _patron_ref(base_vieja, tabla_vieja).subn(ref_completa(base_nueva, tabla_nueva).replace("\\", "\\\\"), sql)


def plantilla_sql(base: str, tabla: str, columnas: list, col_trama: str, top: int = 200) -> str:
    disp = {c.lower(): c for c in columnas}
    sel = [_q(disp[c]) for c in CAMPOS if c in disp]
    if col_trama and col_trama.lower() in disp:
        sel.append(_q(disp[col_trama.lower()]))
    sql = f"SELECT TOP ({int(top)}) {', '.join(sel) or '*'}\nFROM {ref_completa(base, tabla)} WITH (NOLOCK)\n"
    if "estado" in disp:
        sql += f"WHERE {_q(disp['estado'])} IS NULL\n"
    if "id" in disp:
        sql += f"ORDER BY {_q(disp['id'])} DESC"
    return sql.rstrip()


# Busqueda por valores: en que campo y como compara
CAMPOS_BUSQUEDA = [("Número de comprobante", "numero_comprobante"), ("ID", "id"),
                   ("Folio (id_externo)", "id_externo"), ("Id comprobante", "id_comprobante")]
MODOS_COINCIDENCIA = ["Automática", "Exacta", "Termina en", "Contiene"]


def separar_valores(texto: str, rangos: bool = False) -> list:
    """'0092199123,413414134 143414134' -> ['0092199123', '413414134', '143414134'] (sin repetidos).
    rangos=True (2.9.4): antes expande '244046..78' y similares (ver expandir_rangos; puede lanzar ValueError)."""
    if rangos:
        texto = expandir_rangos(texto)
    vistos, out = set(), []
    for v in re.split(r"[,\s;|]+", texto.strip()):
        v = v.strip().strip("'\"")
        if v and v not in vistos:
            vistos.add(v)
            out.append(v)
    return out


MAX_RANGO = 500          # tope de numeros que genera un rango (la consulta admite 2000 parametros)
_RANGO = re.compile(r"(?<![\w.-])((?:[A-Za-z0-9]+-)*)(\d+)(\.\.|-)(\d+)(?![\w.-])")


def expandir_rangos(texto: str, maximo: int = MAX_RANGO) -> str:
    """nuevo 2.9.4: '244046..244078', '244046-78', '244046 hasta 78' o 'desde 244046 hasta 244078' -> lista de numeros
    separados por espacio (solo arma la lista; no busca ni envia nada). El fin puede ser corto: se completa con el
    inicio (244046..78 = 244046..244078). Se conserva el prefijo (002-001-000244046..78) y los ceros a la izquierda.
    El guion solo vale como rango si el inicio tiene 4 o mas digitos y el fin no es mas largo (001-001-000000100 NO es rango)."""
    t = re.sub(r"\b(?:desde|del)\s+(?=\d)", "", texto, flags=re.I)
    t = re.sub(r"(?<=\d)\s+(?:hasta|al?)\s+(?=\d)|(?<=\d)\s*[\u2013\u2014]\s*(?=\d)|\s*\.\.+\s*", "..", t, flags=re.I)

    def sub(m):
        pref, a, sep, b = m.group(1), m.group(2), m.group(3), m.group(4)
        if sep == "-" and (len(a) < 4 or len(b) > len(a)):
            return m.group(0)                      # no es rango: es un numero con guiones
        fin = a[:len(a) - len(b)] + b if len(b) < len(a) else b
        ini_n, fin_n = int(a), int(fin)
        if fin_n < ini_n:
            if sep == "-":
                return m.group(0)
            raise ValueError(f"Rango al revés: {pref}{a}..{b} (el fin {fin_n} es menor que el inicio {ini_n}).")
        n = fin_n - ini_n + 1
        if n > maximo:
            raise ValueError(f"El rango {pref}{a}..{b} trae {n} números; el máximo es {maximo}. Acótalo.")
        return " ".join(pref + str(i).zfill(len(a)) for i in range(ini_n, fin_n + 1))
    return _RANGO.sub(sub, t)


def _like_escape(v: str) -> str:
    return v.replace("[", "[[]").replace("%", "[%]").replace("_", "[_]")


def modo_efectivo(modo: str, campo: str, valor: str) -> str:
    """En 'Automática': exacta, salvo número de comprobante sin guiones (ej. 000145098) -> termina en."""
    if modo not in ("Automática", "Automatica"):        # acepta el nombre viejo, sin tilde
        return modo
    return "Termina en" if campo == "numero_comprobante" and "-" not in valor else "Exacta"


def valor_coincide(valor_bd: str, buscado: str, modo: str) -> bool:
    a, b = _txt(valor_bd).lower(), buscado.lower()
    if modo == "Termina en":
        return a.endswith(b)
    if modo == "Contiene":
        return b in a
    return a == b


def construir_query(tabla: str, columnas: list, col_trama: str, top: int, f: dict):
    """SELECT parametrizado usando solo las columnas que existen en la tabla."""
    disp = {c.lower(): c for c in columnas}
    if col_trama.lower() not in disp:
        raise ValueError(f"La tabla no tiene la columna '{col_trama}'.")

    def col(nombre, filtro=""):
        if nombre not in disp:
            raise ValueError(f"La tabla no tiene la columna '{nombre}' (usada en el filtro {filtro}).")
        return _q(disp[nombre])

    sel = [_q(disp[c]) for c in CAMPOS if c in disp] + [_q(disp[col_trama.lower()])]
    where, params = [f"{_q(disp[col_trama.lower()])} IS NOT NULL"], []
    valores, campo = f.get("valores") or [], f.get("campo") or "numero_comprobante"
    if valores:
        c = col(campo, "Buscar por")
        exactos = [v for v in valores if modo_efectivo(f.get("modo", "Automática"), campo, v) == "Exacta"]
        otros = [v for v in valores if v not in exactos]
        partes = []
        if exactos:
            partes.append(f"CAST({c} AS nvarchar(200)) IN ({','.join('?' * len(exactos))})")
            params += exactos
        for v in otros:
            m = modo_efectivo(f.get("modo", "Automática"), campo, v)
            partes.append(f"CAST({c} AS nvarchar(200)) LIKE ?")
            params.append(("%" if m in ("Termina en", "Contiene") else "") + _like_escape(v) +
                          ("%" if m == "Contiene" else ""))
        where.append("(" + " OR ".join(partes) + ")")
    if f["desde"]:
        where.append(f"{col('fecha_in', 'Desde')} >= ?")
        params.append(f["desde"])
    if f["hasta"]:
        where.append(f"{col('fecha_in', 'Hasta')} < DATEADD(day, 1, CAST(? AS date))")
        params.append(f["hasta"])
    if f["emisor"]:
        where.append(f"{col('id_emisor', 'Emisor')} = ?")
        params.append(f["emisor"])
    if f["estado"] != ESTADOS_FILTRO[2] and "estado" in disp:
        e = _q(disp["estado"])
        where.append(f"({e} IS NULL OR LTRIM(RTRIM(CAST({e} AS varchar(50)))) = '')"
                     if f["estado"] == ESTADOS_FILTRO[0] else
                     f"NULLIF(LTRIM(RTRIM(CAST({e} AS varchar(50)))), '') IS NOT NULL")
    if len(params) > 2000:
        raise ValueError("Demasiados valores en los filtros (max. 2000).")
    orden = next((_q(disp[c]) for c in ("id", "fecha_in") if c in disp), None)
    sql = (f"SELECT TOP ({int(top)}) {', '.join(sel)}\nFROM {_qtabla(tabla)} WITH (NOLOCK)\n"
           f"WHERE " + "\n  AND ".join(where) + (f"\nORDER BY {orden} DESC" if orden else ""))
    return sql, params


# ======================================================================= decodificacion
def _descomprimir(raw: bytes):
    if len(raw) > 6 and raw[4:6] == b"\x1f\x8b":
        return gzip.decompress(raw[4:]), f"Prefijo .NET ({struct.unpack('<I', raw[:4])[0]} bytes) + GZip"
    if raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw), "GZip"
    for wbits, nombre in ((zlib.MAX_WBITS, "zlib"), (-zlib.MAX_WBITS, "deflate")):
        for off in (0, 4):
            try:
                return zlib.decompress(raw[off:], wbits), nombre + (" (+prefijo)" if off else "")
            except zlib.error:
                pass
    return raw, "Sin compresion"


def _bonito(texto: str):
    t = texto.strip()
    if t.startswith(("{", "[")):
        try:
            return json.dumps(json.loads(t), indent=2, ensure_ascii=False), "JSON"
        except ValueError:
            pass
    if t.startswith("<"):
        try:
            x = minidom.parseString(t.encode("utf-8")).toprettyxml(indent="  ")
            return "\n".join(l for l in x.splitlines() if l.strip()), "XML"
        except Exception:
            pass
    return texto, "Texto"


def _legible(t: str) -> bool:
    """True si el texto es mayormente imprimible (no bytes binarios mostrados como letras raras)."""
    if not t:
        return False
    malos = sum(1 for c in t if (ord(c) < 32 and c not in "\r\n\t") or 0x7f <= ord(c) < 0xa0 or c == "\ufffd")
    raros = sum(1 for c in t if 0xa0 <= ord(c) <= 0xff and c not in "áéíóúÁÉÍÓÚñÑüÜ¿¡°ºª·")
    return (malos + raros) / len(t) < 0.03


def decodificar(trama: str) -> dict:
    t0 = (trama or "").strip()
    if not t0:
        raise ValueError("La trama está vacía.")
    if t0.startswith(("{", "[", "<")):                   # pegaron el JSON/XML directo: no hay nada que desofuscar
        bonito, fmt = _bonito(t0)
        if fmt == "Texto":
            raise ValueError("Empieza como JSON/XML pero no es válido. Revisa que esté completo.")
        r = decodificar(codificar(t0))
        r["metodo"] = "Texto plano (no venía ofuscado)"
        return r
    limpia = re.sub(r"\s+", "", t0)
    if not re.fullmatch(r"[A-Za-z0-9+/=_-]+", limpia):
        raise ValueError("No es una trama Base64: tiene caracteres que no van (espacios raros, comillas, texto).")
    limpia += "=" * (-len(limpia) % 4)
    try:
        raw = base64.b64decode(limpia)
    except (binascii.Error, ValueError):
        raise ValueError("No es Base64 válido. Revisa que la copiaste completa.")
    try:
        data, metodo = _descomprimir(raw)
    except (EOFError, OSError, zlib.error) as ex:
        raise ValueError(f"La trama está cortada o dañada (no se pudo descomprimir: {ex}). "
                         "Cópiala completa, desde el primer hasta el último carácter.")
    texto = ""
    for enc in ("utf-8-sig", "latin-1"):
        try:
            texto = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    bonito, fmt = _bonito(texto)
    if fmt == "Texto" and (metodo == "Sin compresion" or not _legible(texto)):
        raise ValueError("No parece una trama de FLIP: al desofuscarla no sale JSON ni XML legible "
                         "(no viene comprimida con GZip). Revisa que copiaste la trama completa y correcta.")
    resumen = {}
    if fmt == "JSON" and texto.strip().startswith("{"):
        doc = json.loads(texto)
        info = doc.get("DocumentInfo", {})
        resumen = {k: info[k] for k in RESUMEN if k in info}
        total = doc.get("FolioInfo", {}).get("TotalInfo", {}).get("GrossAmount")
        if total is not None:
            resumen["Total"] = total
        payee = doc.get("FolioInfo", {}).get("PayeeInfo", {})
        if payee.get("LastName"):
            resumen["Cliente"] = payee["LastName"]
    return {"texto": bonito, "raw_texto": texto.strip(), "formato": fmt, "metodo": metodo,
            "bytes_b64": len(raw), "bytes_out": len(data), "resumen": resumen}


def codificar(texto: str) -> str:
    data = texto.encode("utf-8")
    return base64.b64encode(struct.pack("<I", len(data)) + gzip.compress(data)).decode()


def _txt(v) -> str:
    return "" if v is None or str(v) == "NULL" else str(v).strip()


def _fecha_corta(v) -> str:
    return _txt(v)[:19].replace("T", " ")


def datos_payload(p: dict) -> dict:
    """Lo que se muestra en la lista: folio, bill, reserva, cliente, total, fecha del documento."""
    p = p or {}
    di = p.get("DocumentInfo", {}) or {}
    fi = p.get("FolioInfo", {}) or {}
    fh = fi.get("FolioHeaderInfo", {}) or {}
    pay = fi.get("PayeeInfo", {}) or {}
    ri = p.get("ReservationInfo", {}) or {}
    gi = ri.get("GuestInfo", {}) or {}
    cliente = " ".join(x for x in (_txt(pay.get("FirstName")), _txt(pay.get("LastName"))) if x) or \
        " ".join(x for x in (_txt(gi.get("FirstName")), _txt(gi.get("LastName"))) if x)
    total = (fi.get("TotalInfo", {}) or {}).get("GrossAmount")
    tipo = _txt(di.get("FolioType"))
    comando = _txt(di.get("Command"))
    return {
        "folio": _txt(di.get("FiscalFolioId") or fh.get("FolioNo")),
        "bill": _txt(di.get("BillNo") or fh.get("BillNo")),
        "tipo": tipo + (f" [{comando}]" if comando and comando.upper() != "INVOICE" else ""),
        "reserva": _txt(ri.get("ConfirmationNo")),
        "cliente": cliente,
        "total": f"{total:,.2f}" if isinstance(total, (int, float)) else _txt(total),
        "fecha_doc": _fecha_corta(fh.get("LocalBillGenerationDate") or di.get("BusinessDateTime")),
        "hotel": _txt(di.get("HotelCode")),
        "terminal": _txt(di.get("TerminalId")),
        "id_fiscal": _txt(di.get("PropertyTaxNumber")),
    }


def aplicar_validacion(it: dict, filas_bd, est_ok=(), est_err=()):
    """Con TODAS las tramas que la BD tiene para el folio decide que mostrar:
       alguna OK -> posible duplicado; solo errores -> se puede reenviar; ninguna -> no esta en BD."""
    it["bd_filas"] = filas_bd
    if filas_bd is None:
        it.update(clase="", validacion="Sin comparar (sin BD)", comprobante=it.get("comprobante_propio", ""),
                  fecha_bd=it.get("fecha_propia", ""))
        return
    if not filas_bd:
        it.update(clase="", validacion="No esta en BD", comprobante="", fecha_bd="", estado="")
        return
    clasif = [(clasificar_estado(e, est_ok, est_err), e, n, f) for e, n, f in filas_bd]
    por_fecha = lambda x: x[3] or ""
    oks = sorted([c for c in clasif if c[0] == "ok"], key=por_fecha)
    errs = sorted([c for c in clasif if c[0] == "error"], key=por_fecha)
    pend = sorted([c for c in clasif if c[0] == ""], key=por_fecha)
    extra = f" ({len(filas_bd)} tramas)" if len(filas_bd) > 1 else ""
    if oks:
        _, e, n, f = oks[-1]
        it.update(clase="ok", estado=e, validacion=f"Posible duplicado · {e}{extra}", comprobante=n, fecha_bd=f)
    elif errs:
        _, e, n, f = errs[-1]
        it.update(clase="error", estado=e, validacion=f"Tuvo error, se puede reenviar · {e}{extra}", comprobante=n, fecha_bd=f)
    else:
        _, e, n, f = pend[-1]
        it.update(clase="", estado="", validacion=f"En BD sin procesar{extra}", comprobante=n, fecha_bd=f)


def construir_item(reg: dict, col_trama: str, idx: int, origen_bd: str = "") -> dict:
    r = {k.lower(): v for k, v in reg.items()}
    it = {"fuente": "BD", "id": _txt(r.get("id")) or str(idx),
          "numero_comprobante": _txt(r.get("numero_comprobante")) or f"Fila_{idx}",
          "id_externo": _txt(r.get("id_externo")),
          "id_emisor": _txt(r.get("id_emisor")),
          "fecha_in": _fecha_corta(r.get("fecha_in")),
          "estado": _txt(r.get("estado")),
          "detalle_proceso": _txt(r.get("detalle_proceso")),
          "trama": _txt(r.get(col_trama.lower())),
          "id_comprobante": _txt(r.get("id_comprobante")),
          "envio": "", "chk": False}
    it["clave"] = f"BD|{origen_bd}|{it['id']}"
    it["fuente_vis"] = "BD"
    it["origen_txt"] = origen_bd
    it["comprobante_propio"], it["fecha_propia"] = _txt(r.get("numero_comprobante")), it["fecha_in"]
    try:
        it.update(datos_payload(json.loads(decodificar(it["trama"])["raw_texto"])))
    except Exception:
        it.update(folio=it["id_externo"], bill="", tipo="", reserva="", cliente="", total="", fecha_doc="", hotel="")
    if not it["id_externo"]:
        it["id_externo"] = it.get("folio", "")
    # validacion inicial con su propia fila (se reemplaza al comparar con toda la tabla)
    aplicar_validacion(it, [(it["estado"], it["comprobante_propio"], it["fecha_propia"])])
    return it


def leer_archivo(ruta: str) -> list:
    """Respaldo sin BD: export de SSMS (TSV/CSV) o archivo con tramas sueltas."""
    with open(ruta, encoding="utf-8-sig", errors="replace") as f:
        lineas = f.read().splitlines()
    if not lineas:
        return []
    sep = "\t" if "\t" in lineas[0] else (";" if ";" in lineas[0] else ",")
    cab = [c.strip().lower() for c in lineas[0].split(sep)]
    filas = []
    if "trama" in cab:
        for ln in lineas[1:]:
            reg = dict(zip(cab, ln.split(sep)))
            if _txt(reg.get("trama")):
                filas.append(construir_item(reg, "trama", len(filas) + 1))
    else:
        for i, m in enumerate(B64_RE.findall("\n".join(lineas)), 1):
            filas.append(construir_item({"trama": m}, "trama", i))
    return filas


# ======================================================================= clasificacion de estados
# La columna 'estado' puede traer cualquier valor. Se clasifica en:
#   ""      -> sin estado (no procesado)
#   "ok"    -> ya procesado bien: reenviarlo puede DUPLICAR la factura
#   "error" -> quedo con error: es candidato normal a reprocesar
PATRON_ERROR = re.compile(r"ERR|FALL|FAIL|RECHAZ|DEVUEL|NO\s*AUTORIZ|INVALID|EXCEP|DENEG|ANULAD|TIMEOUT", re.I)   # cambio v2.5: FAIL (FAILURE del OFIS)


ESTADOS_ERROR_NUM = {"2", "3"}                      # nuevo v2.5: codigos numericos de error (boton Estados... los cambia)


def clasificar_estado(estado, estados_ok=(), estados_error=()) -> str:
    e = _txt(estado)
    if not e:
        return ""
    u = e.upper()
    if u in {x.upper() for x in estados_error}:
        return "error"
    if u in {x.upper() for x in estados_ok}:
        return "ok"
    if re.fullmatch(r"-?\d+", e):                       # nuevo v2.5: estado numerico de log_tramas_flip (smallint)
        return "error" if e in ESTADOS_ERROR_NUM else "ok"   # 1 procesado · 2 validacion · 3 secuencia (lab 26/11)
    return "error" if PATRON_ERROR.search(e) else "ok"


FILTRO_FUENTE = ["Todas", "BD", "LOG", "MANUAL", "Editados"]
FILTRO_VALID = ["Todas", "Posible duplicado", "Tuvo error", "Sin procesar", "No esta en BD", "Sin comparar"]
FILTRO_ENVIO = ["Todos", "Sin enviar", "Enviado OK", "Falló el envío", "Marcados", "Sin marcar"]


def pasa_filtros(it: dict, fuente: str, valid: str, envio: str, texto: str, campos) -> bool:
    if fuente == "Editados":
        if not it.get("editado"):
            return False
    elif fuente != "Todas" and it.get("fuente") != fuente:
        return False
    v = it.get("validacion", "")
    if valid == "Posible duplicado" and it.get("clase") != "ok":
        return False
    if valid == "Tuvo error" and it.get("clase") != "error":
        return False
    if valid == "Sin procesar" and not v.startswith("En BD sin procesar"):
        return False
    if valid == "No esta en BD" and not v.startswith("No esta"):
        return False
    if valid == "Sin comparar" and not v.startswith("Sin comparar"):
        return False
    e = it.get("envio", "")
    if (envio == "Sin enviar" and e) or (envio == "Enviado OK" and not e.startswith("OK")) or \
            (envio == "Falló el envío" and (not e or e.startswith("OK"))) or \
            (envio == "Marcados" and not it.get("chk")) or (envio == "Sin marcar" and it.get("chk")):
        return False
    if texto:
        # "a,b,c" busca cualquiera de los valores; sin coma busca el texto tal cual
        tokens = [t.strip().lower() for t in texto.split(",") if t.strip()] if "," in texto \
            else [texto.strip().lower()]
        valores = [str(it.get(c, "")).lower() for c in campos]
        if not any(t in v for t in tokens for v in valores):
            return False
    return True


# ======================================================================= lectura de logs de OPERA
# Misma logica del "Extractor Universal": se limpia el prefijo de cada linea (fecha, nivel, '|:')
# y se buscan objetos JSON completos con el decodificador nativo (raw_decode).
def _limpiar_linea_log(linea: str) -> str:
    linea = linea.strip()
    if "|:" in linea:
        return linea.split("|:", 1)[1]
    i = linea.find("{")
    if i != -1:
        prefijo = linea[:i]
        if " - " in prefijo or re.search(r"\d{4}", prefijo):
            return linea[i:]
    return linea


def _leer_texto_log(ruta: str) -> list:
    with open(ruta, "rb") as f:
        inicio = f.read(4)
    if inicio.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc = "utf-16"
    elif inicio.startswith(b"\xef\xbb\xbf"):
        enc = "utf-8-sig"
    else:
        enc = "utf-8"
    with open(ruta, "r", encoding=enc, errors="replace") as f:
        return f.readlines()


def _payload_con_documentinfo(obj):
    """El payload a enviar: el objeto que trae DocumentInfo (aunque venga envuelto en otro)."""
    if isinstance(obj, dict):
        if "DocumentInfo" in obj:
            return obj
        for v in obj.values():
            if isinstance(v, dict) and "DocumentInfo" in v:
                return v
    return None


def extraer_jsons_log(ruta: str, progreso=None) -> list:
    lineas = _leer_texto_log(ruta)
    total = max(len(lineas), 1)
    partes = []
    for i, ln in enumerate(lineas):
        partes.append(_limpiar_linea_log(ln))
        if progreso and i % 5000 == 0:
            progreso(int(i / total * 40))
    texto = " ".join(partes)
    dec = json.JSONDecoder()
    encontrados, idx, largo = [], 0, len(texto)
    while idx < largo:
        idx = texto.find("{", idx)
        if idx == -1:
            break
        try:
            obj, fin = dec.raw_decode(texto, idx)
        except json.JSONDecodeError:
            idx += 1
            continue
        p = _payload_con_documentinfo(obj)
        if p is not None:
            encontrados.append(p)
        idx = fin
        if progreso and len(encontrados) % 50 == 0:
            progreso(40 + int(idx / largo * 60))
    return encontrados


def payloads_de_texto(texto: str):
    """JSON (uno o varios, sueltos o en lista) y/o tramas Base64 dentro de un texto.
    Devuelve (payloads, errores)."""
    payloads, errores = [], []
    t = (texto or "").strip()
    if not t:
        return payloads, errores
    try:                                                   # archivo / texto que es un JSON completo
        obj = json.loads(t)
        lista = obj if isinstance(obj, list) else [obj]
        for o in lista:
            p = _payload_con_documentinfo(o)
            if p is not None:
                payloads.append(p)
        if payloads:
            return payloads, errores
    except ValueError:
        pass
    dec, idx = json.JSONDecoder(), 0                        # varios JSON pegados uno tras otro
    resto = []
    while idx < len(t):
        i = t.find("{", idx)
        if i == -1:
            resto.append(t[idx:])
            break
        resto.append(t[idx:i])
        try:
            obj, fin = dec.raw_decode(t, i)
        except json.JSONDecodeError:
            resto.append("{")
            idx = i + 1
            continue
        p = _payload_con_documentinfo(obj)
        if p is not None:
            payloads.append(p)
        idx = fin
    for n, tr in enumerate(B64_RE.findall(" ".join(resto)), 1):   # tramas Base64
        try:
            r = decodificar(tr)
            obj = json.loads(r["raw_texto"]) if r["formato"] == "JSON" else None
            p = _payload_con_documentinfo(obj)
            if p is None:
                errores.append(f"Trama {n} ({tr[:14]}...): se desofusco pero no trae DocumentInfo")
            else:
                payloads.append(p)
        except Exception as ex:
            errores.append(f"Trama {n} ({tr[:14]}...): {ex}")
    return payloads, errores


def payloads_de_archivo(ruta: str):
    texto = "".join(_leer_texto_log(ruta))
    payloads, errores = payloads_de_texto(texto)
    if not payloads and not errores and "{" in texto:       # formato log (prefijos por linea)
        payloads = extraer_jsons_log(ruta)
    return payloads, errores


def archivos_json(rutas, subcarpetas=True) -> list:
    """Expande carpetas a sus .json / .txt (y archivos sueltos tal cual), sin repetir."""
    salida, vistos = [], set()
    for r in rutas:
        if os.path.isfile(r):
            cand = [r]
        elif os.path.isdir(r):
            cand = []
            if subcarpetas:
                for raiz, _, nombres in os.walk(r):
                    cand += [os.path.join(raiz, n) for n in sorted(nombres)]
            else:
                cand = [os.path.join(r, n) for n in sorted(os.listdir(r))]
            cand = [c for c in cand if os.path.isfile(c) and c.lower().endswith((".json", ".txt"))]
        else:
            continue
        for c in cand:
            k = os.path.normcase(os.path.abspath(c))
            if k not in vistos:
                vistos.add(k)
                salida.append(c)
    return salida


def items_desde_log(payloads: list, nombre_log: str, ruta_log: str = "", fuente: str = "LOG") -> list:
    """Cada JSON del log es una fila (todos, en el orden del log). Nada queda marcado."""
    total_folio = {}
    for p in payloads:
        f = _txt((p.get("DocumentInfo") or {}).get("FiscalFolioId"))
        total_folio[f] = total_folio.get(f, 0) + 1
    items = []
    for pos, p in enumerate(payloads, 1):
        d = datos_payload(p)
        veces = total_folio.get(d["folio"], 1)
        donde = "log" if fuente == "LOG" else "archivo"
        it = {
            "fuente": fuente, "id": d["folio"] or str(pos), "id_externo": d["folio"],
            "numero_comprobante": f"{fuente} {d['tipo'] or 'DOC'} bill {d['bill'] or '?'}",
            "fecha_in": d["fecha_doc"], "estado": "", "id_emisor": "",
            "detalle_proceso": (f"Desde {donde} {nombre_log} · JSON #{pos}"
                                + (f" · el folio {d['folio']} aparece {veces} veces" if veces > 1 and d["folio"] else "")),
            "trama": codificar(json.dumps(p, ensure_ascii=False, separators=(",", ":"))),
            "envio": "", "chk": False, "clave": f"{fuente}|{ruta_log or nombre_log}|{pos}", "origen_txt": nombre_log,
            "fuente_vis": fuente,
            "comprobante_propio": "", "fecha_propia": "",
        }
        it.update(d)
        aplicar_validacion(it, None)
        items.append(it)
    return items


# ======================================================================= cliente API
def _valor_por_ruta(obj, ruta: str):
    if isinstance(obj, str):
        return obj.strip().strip('"')
    for camino in [ruta, "token", "access_token", "Token", "AccessToken", "data.token"]:
        cur = obj
        for parte in camino.split("."):
            cur = cur.get(parte) if isinstance(cur, dict) else None
        if isinstance(cur, str) and cur:
            return cur
    return None


class ClienteAPI:
    def __init__(self, s: dict, usuario: str, clave: str):
        self.url_envio, self.modo = s["url_envio"], s["modo_auth"]
        self.usuario, self.clave = usuario, clave
        self.ofuscar = bool(s.get("ofuscar_api", True))   # nuevo v2.9
        self.url_login, self.plantilla, self.campo_token = s["url_login"], s["plantilla_login"], s["campo_token"]
        self.ctx = ssl._create_unverified_context() if s["ignorar_ssl"] else None
        self.token = None

    def firma(self):
        return (self.url_envio, self.modo, self.url_login)

    def _post(self, url, body: bytes, headers: dict, timeout=60):
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout, context=self.ctx) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace").strip()

    def login(self):
        if not self.url_login:
            raise RuntimeError("El modo Bearer necesita la URL de login (botón API).")
        if self.plantilla.lstrip().startswith("{"):
            esc = lambda x: json.dumps(x)[1:-1]
            cuerpo = self.plantilla.replace("{usuario}", esc(self.usuario)).replace("{clave}", esc(self.clave))
            ctype = "application/json; charset=utf-8"
        else:
            q = urllib.parse.quote
            cuerpo = self.plantilla.replace("{usuario}", q(self.usuario)).replace("{clave}", q(self.clave))
            ctype = "application/x-www-form-urlencoded"
        _, txt = self._post(self.url_login, cuerpo.encode("utf-8"), {"Content-Type": ctype}, 30)
        try:
            data = json.loads(txt)
        except ValueError:
            data = txt
        tok = _valor_por_ruta(data, self.campo_token)
        if not tok:
            raise RuntimeError(f"Login OK pero no se encontro el token en la respuesta:\n{txt[:300]}")
        self.token = tok
        return tok

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
        if self.modo == MODOS_AUTH[0]:
            if not self.token:
                self.login()
            h["Authorization"] = f"Bearer {self.token}"
        elif self.modo == MODOS_AUTH[1]:
            usr, cla = self._credenciales()
            h["Authorization"] = "Basic " + base64.b64encode(f"{usr}:{cla}".encode()).decode()
        elif self.modo == MODOS_AUTH[2]:
            h["UsuarioAPI"], h["ClaveAPI"] = self._credenciales()
        return h

    def _credenciales(self):
        """nuevo v2.9: FLIP (LogicaUsuarios.ValidarCredencialesBasicAuth) desofusca lo que recibe; en claro da 401."""
        if self.ofuscar:
            return ofuscar_config(self.usuario), ofuscar_config(self.clave)
        return self.usuario, self.clave

    def nemonico(self) -> str:
        """'serviciossat2&SCOL' -> 'SCOL': el API procesa con el emisor de ese usuario, no con el de la trama."""
        u = desofuscar_config(self.usuario or "")
        return u.split("&", 1)[1].strip() if "&" in u else ""

    def consultar_tramas(self, filtros: dict, timeout=90):
        """GET consultaTramasFiltro (ConsultarTramasFlipIntegracion) con la misma autenticacion del envio."""
        q = urllib.parse.urlencode({k: v for k, v in filtros.items() if str(v).strip()})
        url = url_consulta_tramas(self.url_envio) + ("?" + q if q else "")

        def get():
            req = urllib.request.Request(url, headers=self._headers(), method="GET")
            with urllib.request.urlopen(req, timeout=timeout, context=self.ctx) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace").strip()
        try:
            return url, get()
        except urllib.error.HTTPError as e:
            if e.code == 401 and self.modo == MODOS_AUTH[0]:
                self.token = None
                return url, get()
            raise

    def enviar(self, payload: str):
        _candado("enviar comprobantes al API")         # nuevo: candado de solo lectura
        body = payload.encode("utf-8")
        try:
            return self._post(self.url_envio, body, self._headers(), TIMEOUT_API_SEG)
        except urllib.error.HTTPError as e:
            if e.code == 401 and self.modo == MODOS_AUTH[0]:   # token vencido: login y reintento
                self.token = None
                return self._post(self.url_envio, body, self._headers(), TIMEOUT_API_SEG)
            raise


# ======================================================================= consulta de tramas por API
# GET /api/flip/integracion/consultaTramasFiltro: historial de tramas con el request_opera original.
# El contrato exacto puede variar por version: se toleran listas envueltas, request_opera como objeto,
# texto JSON o trama Base64, y nombres de campo en snake_case o CamelCase.
RUTA_CONSULTA_TRAMAS = "/api/flip/integracion/consultaTramasFiltro"
FILTROS_API = [("Identificación del emisor", "identificacion_emisor", "NIT / RUC / cédula jurídica del hotel"),
               ("Fecha de emisión", "fecha_emision", "Como la pida el API (normalmente aaaa-mm-dd)"),
               ("Bill No", "bill_no", "Número de bill de Opera"),
               ("Número de comprobante", "numero_comprobante", "Ej. 001-001-000145098")]


def url_consulta_tramas(url_envio: str) -> str:
    """Misma maquina y prefijo que la URL de envio; cambia solo el final por consultaTramasFiltro."""
    u = urllib.parse.urlsplit(url_envio or URL_DEFAULT)
    ruta = u.path or ""
    i = ruta.lower().find("/api/flip/integracion")
    prefijo = ruta[:i] if i >= 0 else ""
    return urllib.parse.urlunsplit((u.scheme or "http", u.netloc, prefijo + RUTA_CONSULTA_TRAMAS, "", ""))


def _ci(d: dict, *nombres, defecto=None):
    """Valor de un campo sin importar mayusculas ni guion bajo (request_opera = RequestOpera)."""
    if not isinstance(d, dict):
        return defecto
    norm = {re.sub(r"[_\s]", "", str(k)).lower(): v for k, v in d.items()}
    for n in nombres:
        v = norm.get(re.sub(r"[_\s]", "", n).lower())
        if v not in (None, ""):
            return v
    return defecto


def registros_de_respuesta(data) -> list:
    """La lista de tramas venga como venga: arreglo, {data: [...]}, {Resultado: [...]} o un solo objeto."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return []
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        if _ci(data, "request_opera", "trama") is not None:
            return [data]
        for k in ("data", "datos", "tramas", "resultado", "result", "items", "registros", "value", "lista"):
            v = _ci(data, k)
            if isinstance(v, list):
                return [r for r in v if isinstance(r, dict)]
            if isinstance(v, dict):
                sub = registros_de_respuesta(v)
                if sub:
                    return sub
        for v in data.values():
            if isinstance(v, list) and v and all(isinstance(r, dict) for r in v):
                return v
    return []


def payload_de_registro(r: dict):
    """El JSON de Opera del registro: request_opera (objeto, texto JSON o Base64) o la trama ofuscada."""
    for cand in (_ci(r, "request_opera", "requestopera", "request"), _ci(r, "trama")):
        if cand is None:
            continue
        if isinstance(cand, dict):
            return cand
        if isinstance(cand, str):
            t = cand.strip()
            try:
                obj = json.loads(t) if t.startswith("{") else json.loads(decodificar(t)["raw_texto"])
                if isinstance(obj, dict):
                    return obj
            except (ValueError, KeyError):
                continue
    return None


def items_desde_api(registros: list) -> tuple:
    """(items, sin_json). Van como MANUAL (se envian igual que una trama pegada) con la marca API."""
    payloads, metas, sin_json = [], [], 0
    for r in registros:
        p = payload_de_registro(r)
        if p is None:
            sin_json += 1
            continue
        payloads.append(_payload_con_documentinfo(p) or p)
        metas.append(r)
    items = items_desde_log(payloads, "API consultaTramasFiltro", f"API|{time.time():.3f}", fuente="MANUAL")
    for it, r, p in zip(items, metas, payloads):
        di = _ci(p, "document_info", "documentinfo") or {}
        num = _ci(r, "numero_comprobante", "numerocomprobante")
        bill = it.get("bill") or _txt(_ci(di, "bill_no", "billno", "BillNo"))
        it.update(fuente_vis="API", bill=bill,
                  numero_comprobante=_txt(num) or it["numero_comprobante"].replace("MANUAL", "API"),
                  estado=_txt(_ci(r, "estado", defecto="")), fecha_in=_txt(_ci(r, "fecha_in", "fecha_emision", defecto=it["fecha_in"])),
                  id_emisor=_txt(_ci(r, "identificacion_emisor", "id_emisor", defecto="")),
                  detalle_proceso=_txt(_ci(r, "detalle_proceso", "mensaje", defecto="")) or "Traída del API (consultaTramasFiltro)")
        if bill and not it.get("folio"):
            it["folio"] = _txt(_ci(di, "fiscal_folio_id", "FiscalFolioId", defecto=""))
    return items, sin_json


# ======================================================================= secuenciales
# Cada consumo del API sube ed_num_siguiente. Antes de enviar se saca una copia fisica de la
# tabla (<tabla>_BK_aaaammdd_hhmmss) y al final se devuelve ed_num_siguiente SOLO en las filas
# que cambiaron, tomando el valor de esa copia.
EXTRAS_SEC = ["ed_id_emisor", "ed_id_establecimiento", "ed_id_punto", "ed_tipo_documento"]


def listar_tablas_secuenciales(c, base):
    _, rows = consultar(c, base, """
        SELECT s.name + '.' + t.name FROM sys.tables t
        JOIN sys.schemas s ON s.schema_id = t.schema_id
        WHERE EXISTS (SELECT 1 FROM sys.columns c WHERE c.object_id = t.object_id
                      AND (c.name LIKE '%num_siguiente%' OR c.name LIKE '%secuencial_actual%'))
          AND t.name NOT LIKE '%[_]BK[_]%'
        ORDER BY 1""")
    return [r[0] for r in rows]


def info_tabla_sec(c, base, tabla) -> dict:
    """Detecta la llave (PK), la columna del secuencial y columnas descriptivas."""
    q = _qtabla(tabla)
    cols = listar_columnas(c, base, tabla)
    _, pk = consultar(c, base, """
        SELECT col.name FROM sys.indexes i
        JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
        JOIN sys.columns col ON col.object_id = ic.object_id AND col.column_id = ic.column_id
        WHERE i.is_primary_key = 1 AND i.object_id = OBJECT_ID(?)""", (q,))
    if len(pk) == 1:
        llave = pk[0][0]
    else:
        llave = next((x for x in cols if "id_emision" in x.lower()), cols[0])
    valor = next((x for x in cols if "num_siguiente" in x.lower()), None)
    desfase = 0                                      # num_siguiente = el proximo numero a usar
    if not valor:                                    # otras versiones: secuencial_actual = el ultimo usado
        valor = next((x for x in cols if "secuencial_actual" in x.lower()), None)
        desfase = 1
    if not valor:
        raise ValueError(f"La tabla {tabla} no tiene una columna de secuencial (num_siguiente / secuencial_actual).")
    _, cnt = consultar(c, base, f"SELECT COUNT(*), COUNT(DISTINCT {_q(llave)}) FROM {q} WITH (NOLOCK)")
    if cnt[0][0] != cnt[0][1]:
        raise ValueError(f"La columna {llave} no identifica cada fila de forma unica en {tabla}: "
                         "no es seguro restaurar con esa llave.")
    low = {x.lower(): x for x in cols}
    extras = [low[x] for x in EXTRAS_SEC if x in low]
    info_col = next((x for x in cols if "info_adicional" in x.lower()), None)
    return {"llave": llave, "valor": valor, "extras": extras, "info_col": info_col,
            "base": base, "tabla": tabla, "desfase": desfase}


def _a_siguiente(info, crudo):
    """Valor guardado -> 'siguiente número a usar' (con secuencial_actual se suma 1)."""
    d = info.get("desfase", 0)
    if not d or crudo is None:
        return crudo
    try:
        return int(crudo) + d
    except (TypeError, ValueError):
        return crudo


def _datos_info_adicional(xml_txt) -> dict:
    """Prefijo, resolucion y rango desde ed_info_adicional (DtoInfoAdicionalSecuenciales)."""
    out = {}
    if not xml_txt:
        return out
    try:
        root = ET.fromstring(str(xml_txt))
    except ET.ParseError:
        return out
    for tag in ("Prefijo", "Resolucion", "SecuenciaInicio", "SecuenciaFin", "FechaFin"):
        el = root.find(tag)
        if el is not None and el.text:
            out[tag] = el.text.strip()
    return out


# nuevo v2.7: en Metrotel el envío se quedaba colgado al poner el secuencial. pyodbc no tenía tiempo
# límite de consulta y SQL Server espera un bloqueo para siempre: si un servicio de mySatcom (o una
# ventana de SSMS con una transacción abierta) tenía tomada la fila, la herramienta esperaba sin fin.
# Ahora la espera de bloqueo es corta y, si se agota, se dice qué sesión tiene la tabla.
TIMEOUT_CONSULTA_SEG = 120
ESPERA_BLOQUEO_MS = 15000
TIMEOUT_API_SEG = 60


class BloqueoSQL(RuntimeError):
    """La tabla de secuenciales estaba bloqueada por otra sesión: no se cambió nada."""


def es_bloqueo(ex) -> bool:
    t = str(ex).lower()
    return ("1222" in t or "lock request time out" in t or "solicitud de bloqueo" in t
            or "hyt00" in t or "query timeout" in t or "timeout expired" in t
            or "tiempo de espera de la consulta" in t)


def quien_bloquea(c, base, tabla) -> list:
    """Sesiones que tienen bloqueos de escritura sobre la tabla (necesita VIEW SERVER STATE)."""
    _, rows = consultar(c, base, """
        SELECT DISTINCT l.request_session_id, ISNULL(s.program_name, ''), ISNULL(s.host_name, ''),
               ISNULL(s.login_name, ''), s.last_request_start_time, ISNULL(s.status, ''),
               (SELECT COUNT(*) FROM sys.dm_tran_session_transactions t WHERE t.session_id = l.request_session_id)
        FROM sys.dm_tran_locks l
        JOIN sys.dm_exec_sessions s ON s.session_id = l.request_session_id
        WHERE l.resource_database_id = DB_ID() AND l.request_status = 'GRANT'
          AND l.request_session_id <> @@SPID
          AND l.request_mode IN ('X', 'IX', 'U', 'IU', 'SIX', 'UIX', 'Sch-M')
          AND (l.resource_associated_entity_id = OBJECT_ID(?)
               OR l.resource_associated_entity_id IN (SELECT hobt_id FROM sys.partitions WHERE object_id = OBJECT_ID(?)))
        ORDER BY 1""", (tabla, tabla))
    return [{"sesion": r[0], "programa": r[1].strip(), "equipo": r[2].strip(), "usuario": r[3].strip(),
             "desde": r[4], "estado": r[5].strip(), "transacciones": r[6]} for r in rows]


def mensaje_bloqueo(c, base, tabla, accion, ex) -> str:
    seg = ESPERA_BLOQUEO_MS // 1000
    txt = (f"No se pudo {accion}: la tabla {tabla} estuvo bloqueada más de {seg} s por otra sesión. "
           "No se cambió nada.")
    try:
        sesiones = quien_bloquea(c, base, tabla)
    except Exception:
        sesiones = None
    if sesiones:
        partes = []
        for x in sesiones[:5]:
            desde = f", desde {x['desde']:%H:%M:%S}" if hasattr(x["desde"], "strftime") else ""
            partes.append(f"sesión {x['sesion']} ({x['programa'] or 'sin nombre'} en {x['equipo'] or '?'}, "
                          f"usuario {x['usuario'] or '?'}, {x['estado'] or '?'}"
                          f"{', con transacción abierta' if x['transacciones'] else ''}{desde})")
        txt += " La tienen: " + "; ".join(partes) + "."
        if any(not x["programa"] or "management studio" in x["programa"].lower() for x in sesiones):
            txt += " Si es una ventana de SSMS, haz COMMIT o ROLLBACK ahí (o ciérrala)."
        txt += (" Si es un servicio de mySatcom procesando, espera a que termine y vuelve a enviar. "
                f"Como último recurso, un DBA puede revisar KILL {sesiones[0]['sesion']}.")
    elif sesiones is not None:
        txt += " Ya no aparece ninguna sesión bloqueando: vuelve a intentar el envío."
    else:
        txt += (" No se pudo ver quién la tiene (falta permiso VIEW SERVER STATE). En SSMS: "
                "EXEC sp_who2 y busca la columna BlkBy.")
    if "1222" not in str(ex) and "bloqueo" not in str(ex).lower() and "lock" not in str(ex).lower():
        txt += f" Detalle: {str(ex)[:160]}"
    return txt


def leer_tabla_secuenciales(c, base, tabla, info) -> list:
    k, v = _q(info["llave"]), _q(info["valor"])
    cols = [k] + [_q(e) for e in info["extras"]] + [v]
    if info.get("info_col"):
        cols.append(f"CAST({_q(info['info_col'])} AS nvarchar(max))")
    orden = ", ".join([_q(e) for e in info["extras"][:1]] + [k])
    _, rows = consultar(c, base, f"SELECT {', '.join(cols)} FROM {_qtabla(tabla)} WITH (NOLOCK) ORDER BY {orden}")
    out = []
    for r in rows:
        d = dict(zip(["llave"] + info["extras"] + ["valor"], r))
        d["valor"] = _a_siguiente(info, d["valor"])
        d.update(_datos_info_adicional(r[-1]) if info.get("info_col") else {})
        out.append(d)
    return out


def crear_copia_secuenciales(c, base, tabla) -> str:
    _candado("crear la copia de secuenciales (antecede a un envio)")   # nuevo: candado de solo lectura
    esquema, _, nombre = tabla.partition(".")
    copia = f"{esquema}.{nombre}_BK_{datetime.now():%Y%m%d_%H%M%S}"
    cn = conectar_sql(c, base)
    try:
        cur = cn.cursor()
        cur.execute(f"SET LOCK_TIMEOUT {ESPERA_BLOQUEO_MS}")   # cambio v2.7: no esperar un bloqueo sin fin
        try:
            cur.execute(f"SELECT * INTO {_qtabla(copia)} FROM {_qtabla(tabla)}")
            cur.execute(f"SELECT (SELECT COUNT(*) FROM {_qtabla(tabla)}), (SELECT COUNT(*) FROM {_qtabla(copia)})")
            orig, bk = cur.fetchone()
        except Exception as ex:
            if es_bloqueo(ex):
                raise BloqueoSQL(mensaje_bloqueo(c, base, tabla, "crear la copia de secuenciales", ex)) from ex
            raise
        if orig != bk:
            raise RuntimeError(f"La copia {copia} quedo con {bk} filas y la tabla tiene {orig}. No se envia nada.")
    finally:
        cn.close()
    return copia


def listar_copias(c, base, tabla):
    esquema, _, nombre = tabla.partition(".")
    _, rows = consultar(c, base, """
        SELECT s.name + '.' + t.name, t.create_date FROM sys.tables t
        JOIN sys.schemas s ON s.schema_id = t.schema_id
        WHERE s.name = ? AND t.name LIKE ? ORDER BY t.create_date DESC""",
                        (esquema, nombre.replace("_", "[_]") + "[_]BK[_]%"))
    return [(r[0], f"{r[1]:%Y-%m-%d %H:%M:%S}") for r in rows]


def diferencias_secuenciales(c, base, tabla, copia, info) -> dict:
    """Filas cuyo secuencial actual es distinto al de la copia + filas nuevas que no estan en la copia."""
    k, v = _q(info["llave"]), _q(info["valor"])
    ex = "".join(f", t.{_q(e)}" for e in info["extras"])
    _, rows = consultar(c, base, f"""
        SELECT t.{k}, bk.{v} AS antes, t.{v} AS ahora{ex}
        FROM {_qtabla(tabla)} t JOIN {_qtabla(copia)} bk ON bk.{k} = t.{k}
        WHERE ISNULL(t.{v}, -1) <> ISNULL(bk.{v}, -1)
        ORDER BY t.{k}""")
    _, nuevas = consultar(c, base, f"""
        SELECT t.{k} FROM {_qtabla(tabla)} t
        WHERE NOT EXISTS (SELECT 1 FROM {_qtabla(copia)} bk WHERE bk.{k} = t.{k})""")
    return {"filas": [dict(zip(["llave", "antes", "ahora"] + info["extras"], r)) for r in rows],
            "nuevas": [r[0] for r in nuevas]}


def restaurar_secuenciales(c, base, tabla, copia, info, filas) -> tuple:
    """En UNA transaccion: devuelve el valor de la copia solo si la fila sigue con el valor que se
    mostro. Antes del COMMIT verifica que cada fila restaurada quedo igual a la copia; si algo no
    cuadra hace ROLLBACK y no se cambia nada."""
    k, v = _q(info["llave"]), _q(info["valor"])
    cn = conectar_sql(c, base)
    hechos, saltados = [], []
    try:
        cur = cn.cursor()
        cur.execute(f"SET LOCK_TIMEOUT {ESPERA_BLOQUEO_MS}")   # nuevo v2.9: igual que al asignar
        cn.autocommit = False
        cur.execute("SET NOCOUNT OFF")              # para que rowcount sea confiable
        for f in filas:
            cur.execute(f"""UPDATE t SET t.{v} = bk.{v}
                            FROM {_qtabla(tabla)} t JOIN {_qtabla(copia)} bk ON bk.{k} = t.{k}
                            WHERE t.{k} = ? AND t.{v} = ?""", (f["llave"], f["ahora"]))
            n = cur.rowcount
            if n == 1:
                hechos.append(f["llave"])
            elif n == 0:
                saltados.append(f["llave"])          # cambio otra vez despues de la revision: no se toca
            else:
                raise RuntimeError(f"La actualizacion de {info['llave']}={f['llave']} afecto {n} filas "
                                   "(se esperaba 1). Se deshizo todo.")
        for llave in hechos:                         # verificacion antes del COMMIT
            cur.execute(f"""SELECT COUNT(*) FROM {_qtabla(tabla)} t JOIN {_qtabla(copia)} bk ON bk.{k} = t.{k}
                            WHERE t.{k} = ? AND ISNULL(t.{v}, -1) = ISNULL(bk.{v}, -1)""", (llave,))
            if cur.fetchone()[0] != 1:
                raise RuntimeError(f"Verificacion fallida en {info['llave']}={llave}. Se deshizo todo.")
        cn.commit()
    except Exception as ex:
        try:
            cn.rollback()
        except Exception:
            pass
        if es_bloqueo(ex):                             # nuevo v2.9
            raise BloqueoSQL(mensaje_bloqueo(c, base, tabla, "restaurar los secuenciales", ex)) from ex
        raise
    finally:
        cn.close()
    return len(hechos), saltados


def leer_secuencial(c, base, tabla, info, llave):
    k, v = _q(info["llave"]), _q(info["valor"])
    _, rows = consultar(c, base, f"SELECT {v} FROM {_qtabla(tabla)} WITH (NOLOCK) WHERE {k} = ?", (llave,))
    if len(rows) != 1:
        raise RuntimeError(f"{info['llave']}={llave}: se esperaba 1 fila y hay {len(rows)}.")
    return _a_siguiente(info, rows[0][0])


def asignar_secuencial(c, base, tabla, info, llave, valor) -> object:
    """Pone el proximo secuencial de UNA fila (transaccion + verificacion). Devuelve el valor que tenía."""
    _candado("cambiar el secuencial %s" % llave)       # nuevo: candado de solo lectura
    k, v = _q(info["llave"]), _q(info["valor"])
    cn = conectar_sql(c, base)
    try:
        cur = cn.cursor()
        cur.execute(f"SET LOCK_TIMEOUT {ESPERA_BLOQUEO_MS}")   # cambio v2.7: antes esperaba el bloqueo sin fin
        cn.autocommit = False
        cur.execute("SET NOCOUNT OFF")
        cur.execute(f"SELECT {v} FROM {_qtabla(tabla)} WITH (UPDLOCK) WHERE {k} = ?", (llave,))
        filas = cur.fetchall()
        if len(filas) != 1:
            raise RuntimeError(f"{info['llave']}={llave}: se esperaba 1 fila y hay {len(filas)}.")
        antes = _a_siguiente(info, filas[0][0])
        guardar = int(valor) - info.get("desfase", 0)     # 'valor' siempre es el proximo numero a usar
        cur.execute(f"UPDATE {_qtabla(tabla)} SET {v} = ? WHERE {k} = ?", (guardar, llave))
        if cur.rowcount != 1:
            raise RuntimeError(f"La actualizacion de {info['llave']}={llave} afecto {cur.rowcount} filas. Se deshizo.")
        cur.execute(f"SELECT {v} FROM {_qtabla(tabla)} WHERE {k} = ?", (llave,))
        if int(cur.fetchone()[0]) != guardar:
            raise RuntimeError(f"Verificacion fallida en {info['llave']}={llave}. Se deshizo.")
        cn.commit()
        return antes
    except Exception as ex:
        try:
            cn.rollback()
        except Exception:
            pass
        if es_bloqueo(ex):                             # nuevo v2.7: decir quién tiene la fila
            raise BloqueoSQL(mensaje_bloqueo(c, base, tabla, f"poner el secuencial en {llave}", ex)) from ex
        raise
    finally:
        cn.close()


def listar_procedimientos(c, base) -> list:
    _, rows = consultar(c, base, """SELECT s.name + '.' + p.name FROM sys.procedures p
                                    JOIN sys.schemas s ON s.schema_id = p.schema_id ORDER BY 1""")
    return [r[0] for r in rows]


PARAMS_SP = [("id de la trama", "id"), ("id externo (folio)", "id_externo"),
             ("número de comprobante", "numero_comprobante")]


# Datos que salen del SP de info del comprobante. Cada cliente / pais tiene su propio SP: por defecto la columna se
# reconoce por el nombre, pero en 'Configurar SP' se puede elegir a mano cual columna es cada dato.
CAMPOS_SP = [("emisor", "Emisor", ("emisor", "ruc", "nit", "identificacion")),
             ("establecimiento", "Establecimiento", ("establec", "sucursal")),
             ("punto", "Punto", ("puntoemision", "punto", "terminal", "caja")),
             ("tipo", "Tipo de documento", ("codigotipodocumento", "tipodocumento", "tipodoc"))]
SP_AUTO, SP_NO = "(automatico)", "(no viene)"


def columna_sp(cols, campo, mapa=None) -> str:
    """Columna del resultado del SP que corresponde a 'campo' (la elegida a mano o la reconocida por nombre)."""
    elegida = (mapa or {}).get(campo, "")
    if elegida == SP_NO:
        return ""
    if elegida and elegida != SP_AUTO:
        return next((c for c in cols if c.lower() == elegida.lower()), "")
    claves = next(k for c, _, k in CAMPOS_SP if c == campo)
    for k in claves:                                           # en orden: la clave mas especifica primero
        for col in cols:
            if k in col.lower().replace("_", ""):
                return col
    return ""


def sp_info_comprobante(c, base, sp, valor, mapa=None) -> dict:
    """Ejecuta el SP de info del comprobante del cliente SOLO PARA LEER: todo va en una transaccion que se deshace.
    Del primer resultado que traiga filas toma emisor, establecimiento, punto y tipo (segun 'mapa' o por nombre;
    no se asume ningún país ni valor por defecto). Devuelve {campo: valor, 'fila': {...}, 'columnas': [...]}
    o {} si no trae nada."""
    if not re.fullmatch(r"[\w\.\[\]]+", sp or ""):
        raise ValueError(f"Nombre de SP no valido: {sp}")
    cn = conectar_sql(c, base)
    try:
        cn.autocommit = False
        cur = cn.cursor()
        valor = int(valor) if _txt(valor).isdigit() else valor      # parametros numericos (bigint / int)
        cur.execute(f"SET NOCOUNT ON; EXEC {_qtabla(sp)} ?", (valor,))
        cols, row = [], None
        while True:
            if cur.description is not None:
                cols = [d[0] for d in cur.description]
                row = cur.fetchone()
                if row:
                    break
            if not cur.nextset():
                break
        if not row:
            return {}
        fila = dict(zip(cols, row))
    finally:
        try:
            cn.rollback()                                # nada de lo que haga el SP queda guardado
        except Exception:
            pass
        cn.close()
    out = {campo: (_txt(fila[col]) if col else "") for campo, _, _ in CAMPOS_SP
           for col in [columna_sp(cols, campo, mapa)]}
    out.update(fila={k: _txt(v)[:60] for k, v in fila.items()}, columnas=cols)
    return out


def ubicacion(it: dict) -> dict:
    """Emisor / establecimiento / punto / tipo que se muestran en la lista: lo del SP si ya se consulto; si no,
    lo que traen la tabla de tramas (id_emisor) y el JSON (PropertyTaxNumber, TerminalId, FolioType). Nada se inventa."""
    sp = it.get("sp") or {}
    return {"emisor": sp.get("emisor") or _txt(it.get("id_emisor")) or _txt(it.get("id_fiscal")),
            "est": sp.get("establecimiento", ""),
            "punto": sp.get("punto") or _txt(it.get("terminal")),
            "tipo_doc": sp.get("tipo") or _txt(it.get("tipo")).split(" [")[0]}


def _norm_cod(v) -> str:
    v = _txt(v)
    return (v.lstrip("0") or "0") if v.isdigit() else v.upper()


def datos_fila_sec(f: dict) -> dict:
    """Lo que se muestra en las columnas Emisor / Est. / Punto / Tipo de una fila de secuenciales."""
    return {"emisor": _txt(f.get("emisor_nombre")) or _txt(f.get("ed_id_emisor")),
            "est": _txt(f.get("establecimiento_codigo")) or _txt(f.get("ed_id_establecimiento")),
            "punto": _txt(f.get("punto_codigo")) or _txt(f.get("ed_id_punto")),
            "tipo": _txt(f.get("ed_tipo_documento"))}


def candidatos_por_sp(res, it, filas_sec):
    """Filas que coinciden con lo que devolvio el SP del cliente (establecimiento, punto, tipo) y con el emisor
    de la trama (id_emisor de la tabla de tramas). Solo compara lo que existe en ambos lados."""
    cand = list(filas_sec)
    emisor = _txt(it.get("id_emisor"))
    if emisor:
        cand = [f for f in cand if _txt(f.get("ed_id_emisor")) == emisor] or cand
    e_sp = _txt(res.get("emisor"))
    if e_sp:                                     # el SP puede traer el id, el nemonico o la identificacion fiscal
        dig = re.sub(r"\D", "", e_sp)
        cand = [f for f in cand if e_sp in (_txt(f.get("ed_id_emisor")), _txt(f.get("emisor_nombre")))
                or (dig and re.sub(r"\D", "", _txt(f.get("emisor_fiscal"))) == dig)] or cand
    for clave, campo in (("establecimiento", "establecimiento_codigo"), ("punto", "punto_codigo"),
                         ("tipo", "ed_tipo_documento")):
        v = res.get(clave)
        if v and any(_txt(f.get(campo)) for f in cand):
            cand = [f for f in cand if _norm_cod(f.get(campo)) == _norm_cod(v)]
    return cand


def clave_mapa_sec(payload: dict) -> str:
    """Hotel + terminal + tipo: con eso se recuerda que fila de secuenciales usa el API."""
    di = (payload or {}).get("DocumentInfo") or {}
    return "|".join(_txt(di.get(x)) for x in ("HotelCode", "TerminalId", "FolioType"))


def _tabla_de_llave(c, base, sufijo, excluir):
    """Tabla cuya llave primaria termina en el sufijo (ej. 'id_punto' -> sc_punto_emision). Sin nombres fijos."""
    _, rows = consultar(c, base, """
        SELECT s.name + '.' + t.name, col.name FROM sys.tables t
        JOIN sys.schemas s ON s.schema_id = t.schema_id
        JOIN sys.indexes i ON i.object_id = t.object_id AND i.is_primary_key = 1
        JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
        JOIN sys.columns col ON col.object_id = ic.object_id AND col.column_id = ic.column_id
        WHERE col.name LIKE ? AND t.name NOT LIKE '%[_]BK[_]%'""", ("%" + sufijo,))
    cand = [(t, col) for t, col in rows if t.lower() != excluir.lower()]
    clave = sufijo.replace("id_", "")
    cand.sort(key=lambda x: (clave not in x[0].lower(), len(x[0])))
    return cand[0] if cand else (None, None)


def describir_secuenciales(c, base, info, filas):
    """Agrega a cada fila de secuenciales datos legibles de emisor, establecimiento y punto, buscando las tablas
    relacionadas en la misma base (por la llave primaria). Si algo no existe, queda con los ids."""
    for col_ext in info.get("extras", []):
        sufijo = re.sub(r"^[a-z]+_", "", col_ext.lower())            # ed_id_emisor -> id_emisor
        if not sufijo.startswith("id_"):
            continue
        try:
            tabla, pk = _tabla_de_llave(c, base, sufijo, info["tabla"])
            if not tabla:
                continue
            cols = listar_columnas(c, base, tabla)
            low = {x.lower(): x for x in cols}
            codigo = next((low[x] for x in low if "codigo" in x), None)
            nombre = next((low[x] for x in low if "nemonico" in x), None) or \
                next((low[x] for x in low if "nombre" in x), None)
            fiscal = next((low[x] for x in low if "identificacion_principal" in x), None) or \
                next((low[x] for x in low if x.endswith("_ruc") or x == "ruc"), None)
            sel = [_q(pk)] + [_q(x) for x in (codigo, nombre, fiscal) if x]
            _, rows = consultar(c, base, f"SELECT {', '.join(sel)} FROM {_qtabla(tabla)} WITH (NOLOCK)")
        except Exception:
            continue
        datos = {}
        for r in rows:
            vals, i = {}, 1
            for k, x in (("codigo", codigo), ("nombre", nombre), ("fiscal", fiscal)):
                if x:
                    vals[k] = _txt(r[i])
                    i += 1
            datos[str(r[0])] = vals
        clave = sufijo.replace("id_", "")                            # emisor / establecimiento / punto
        for f in filas:
            d = datos.get(_txt(f.get(col_ext)))
            if d:
                f[f"{clave}_codigo"] = d.get("codigo", "")
                f[f"{clave}_nombre"] = d.get("nombre", "")
                if d.get("fiscal"):
                    f[f"{clave}_fiscal"] = d["fiscal"]
    return filas


def etiqueta_fila_sec(f: dict) -> str:
    """'AHDB · Est 001 San Pedro · Punto 001 · Tipo 01 · siguiente 145112 · id 1011'. Usa lo que la base tenga:
    si no encontró las tablas de emisor/establecimiento/punto, muestra los ids. Sin reglas de país."""
    partes = []
    emi = _txt(f.get("emisor_nombre")) or (f"emisor {f['ed_id_emisor']}" if _txt(f.get("ed_id_emisor")) else "")
    if emi:
        partes.append(emi)
    if _txt(f.get("establecimiento_codigo")) or _txt(f.get("establecimiento_nombre")):
        partes.append(f"Est {_txt(f.get('establecimiento_codigo'))} {_txt(f.get('establecimiento_nombre'))[:28]}".strip())
    elif _txt(f.get("ed_id_establecimiento")):
        partes.append(f"est {f['ed_id_establecimiento']}")
    if _txt(f.get("punto_codigo")) or _txt(f.get("punto_nombre")):
        partes.append(f"Punto {_txt(f.get('punto_codigo')) or _txt(f.get('punto_nombre'))}")
    elif _txt(f.get("ed_id_punto")):
        partes.append(f"punto {f['ed_id_punto']}")
    if _txt(f.get("ed_tipo_documento")):
        partes.append(f"Tipo {_txt(f.get('ed_tipo_documento'))}")
    if _txt(f.get("Prefijo")):
        partes.append(f"prefijo {_txt(f.get('Prefijo'))}")
    partes.append(f"siguiente {f.get('valor')}")
    try:
        ini, fin = float(f.get("SecuenciaInicio") or 0), float(f.get("SecuenciaFin") or 0)
        if fin > 0:
            partes.append(f"rango {int(ini)}-{int(fin)}")
    except ValueError:
        pass
    partes.append(f"id {f.get('llave')}")
    return " · ".join(partes)


def _solo_digitos(v) -> str:
    return re.sub(r"\D", "", _txt(v))


def candidatos_fila_sec(payload, filas_sec, it=None):
    """Filas que coinciden con los DATOS del JSON (sin reglas de país): identificacion fiscal del emisor =
    PropertyTaxNumber y código del punto = TerminalId. Solo filtra por lo que la base tenga.
    cambio v2.9.2: con el comprobante de la BD (it) filtra también por emisor y por establecimiento / punto / tipo
    del número (001-FE-01-FE160001 o 001-001-000145090); el TerminalId de Opera suele ser el nombre de la estación,
    así que solo desempata."""
    di = (payload or {}).get("DocumentInfo") or {}
    nit, term = _solo_digitos(di.get("PropertyTaxNumber")), _txt(di.get("TerminalId"))
    norm = lambda x: _txt(x).lstrip("0").upper() or "0"
    cand = list(filas_sec)
    if nit and any(_solo_digitos(f.get("emisor_fiscal")) for f in cand):
        cand = [f for f in cand if _solo_digitos(f.get("emisor_fiscal"))
                and (nit.startswith(_solo_digitos(f.get("emisor_fiscal"))) or _solo_digitos(f.get("emisor_fiscal")).startswith(nit))]
    it = it or {}
    emisor = _txt(it.get("id_emisor"))
    if emisor and any(_txt(f.get("ed_id_emisor")) for f in cand):
        cand = [f for f in cand if _txt(f.get("ed_id_emisor")) == emisor]
    partes = [p for p in _txt(it.get("numero_comprobante")).split("-") if p.strip()]
    if len(partes) >= 3:
        pedidos = [("establecimiento_codigo", partes[0]), ("punto_codigo", partes[1])]
        if len(partes) >= 4:
            pedidos.append(("ed_tipo_documento", partes[2]))
        for campo, valor in pedidos:
            if any(_txt(f.get(campo)) for f in cand):
                cand = [f for f in cand if norm(f.get(campo)) == norm(valor)]
    if term and any(_txt(f.get("punto_codigo")) for f in cand):
        por_term = [f for f in cand if norm(f.get("punto_codigo")) == norm(term)]
        if por_term or len(partes) < 3:                # sin número de la BD, el terminal sigue mandando
            cand = por_term
    return cand


def sugerir_fila_sec(it, payload, filas_sec, mapa, fila_def=""):
    """Fila de secuenciales sugerida, sin reglas de ningún país:
    1) la que el API usó de verdad la última vez para ese hotel/terminal/tipo (se aprende al enviar),
    2) si los datos del JSON (NIT/RUC + terminal) dejan UNA sola fila posible, esa,
    3) nada (no se adivina). Devuelve (llave, por_que, n_posibles)."""
    llaves = {str(f["llave"]) for f in filas_sec}
    k = str((mapa or {}).get(clave_mapa_sec(payload), ""))
    if k in llaves:
        return k, "la que usó el API la última vez", 1
    cand = candidatos_fila_sec(payload, filas_sec, it)     # cambio v2.9.2: también con el número de la BD
    if len(cand) == 1 and len(cand) < len(filas_sec):
        return str(cand[0]["llave"]), "coincide el emisor y el punto del comprobante", 1
    return "", "", len(cand)


def numero_de_comprobante(txt) -> str:
    """Último grupo de dígitos del comprobante: '001-001-000145090' -> '145090'.
    cambio v2.9.2: un consecutivo de Costa Rica (20 dígitos: sucursal+terminal+tipo+número) -> los últimos 10."""
    m = re.findall(r"\d+", _txt(txt))
    if not m:
        return ""
    ultimo = m[-1][-10:] if len(m[-1]) == 20 else m[-1]
    return str(int(ultimo))


def ente_ya_lo_tiene(mensaje):
    """nuevo v2.9.3: (causa, accion) del catalogo del Doctor si el mensaje del ente dice que reenviar no sirve o duplica
    (ya autorizado, NC sin referencia valida, etc.); None si no aplica o no esta el Doctor."""
    try:
        import doctor_tramas
    except Exception:
        return None
    return doctor_tramas.no_reenviar(str(mensaje or ""))


def cr_consecutivo_usado(mensaje):
    """nuevo v2.9.2: regla de Costa Rica del Doctor (Hacienda: «la numeración consecutiva ... ya existe»).
    None si no aplica o si no está el Doctor; si aplica, el texto de los otros errores ("" si no hay)."""
    try:
        import doctor_tramas
    except Exception:
        return None
    return doctor_tramas.cr_consecutivo_usado(str(mensaje or ""))


# ======================================================================= kit remoto
# Para servidores a los que solo se entra por BeyondTrust / Zoho Assist / AnyDesk (sin pasar archivos):
# la herramienta arma en este equipo los scripts que hacen el reproceso alla, con lo que ya trae el
# servidor (SSMS + Windows PowerShell 5.1, sin Python). Se mandan por el portapapeles de la herramienta
# remota o se digitan, y el resultado vuelve por captura de pantalla.
KIT_CAMPOS = [("id", "ID"), ("numero_comprobante", "Comprobante"), ("id_externo", "Id externo")]
KIT_DEFECTO = {"servidor": "", "win_auth": True, "base": "", "tabla": "", "col_trama": "trama",
               "campo": "id", "solo_pendientes": True, "proteger": True,
               "sec_base": "sat_catalogo", "sec_tabla": "dbo.sc_emision_documento",
               "sec_llave": "ed_id_emision", "sec_valor": "ed_num_siguiente"}
MAX_KIT = 500


def _ascii(texto: str) -> str:
    """Sin tildes ni eñes: lo que se teclea por la sesión remota no depende del idioma del teclado."""
    import unicodedata
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")


def _ps(texto) -> str:
    """Texto literal de PowerShell entre comillas simples (no expande $ ni `)."""
    return "'" + str(texto).replace("'", "''") + "'"


def _lit_sql(valor: str) -> str:
    return valor if re.fullmatch(r"\d{1,18}", valor) else "N'" + valor.replace("'", "''") + "'"


def _obj(base: str, tabla: str) -> str:
    return f"{_q(base)}.{_qtabla(tabla)}" if base else _qtabla(tabla)


def _sin_ascii(texto: str) -> list:
    return sorted({c for c in texto if ord(c) > 126 or (ord(c) < 32 and c not in "\r\n\t")})


def kit_remoto(k: dict, ahora: datetime = None) -> dict:
    """Arma los 4 bloques del kit. k: ver KIT_DEFECTO + valores, url, modo_auth, url_login, plantilla_login,
    campo_token, pausa_ms, ignorar_ssl, cols (columnas conocidas de la tabla, opcional).
    Devuelve {"teclado", "sql_antes", "powershell", "sql_despues", "avisos", "copia"}; ValueError si falta algo."""
    k = dict(KIT_DEFECTO, **k)
    ahora = ahora or datetime.now()
    faltan = [n for c, n in (("servidor", "servidor"), ("base", "base de tramas"), ("tabla", "tabla de tramas"),
                             ("col_trama", "columna de la trama"), ("url", "URL del API")) if not str(k.get(c, "")).strip()]
    if faltan:
        raise ValueError("Falta: " + ", ".join(faltan) + ".")
    valores = list(dict.fromkeys(v.strip() for v in k.get("valores", []) if v.strip()))
    if not valores:
        raise ValueError("Escribe al menos un comprobante (uno por linea, o separados por coma).")
    if len(valores) > MAX_KIT:
        raise ValueError(f"Son {len(valores)} comprobantes: el kit admite hasta {MAX_KIT} por envio.")
    if not str(k["url"]).lower().startswith(("http://", "https://")):
        raise ValueError("La URL del API debe empezar por http:// o https://")
    if k["modo_auth"] == MODOS_AUTH[0]:
        if not k.get("url_login"):
            raise ValueError("El modo Bearer necesita la URL de login (API > Configurar endpoint).")
        if not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", k.get("campo_token") or ""):
            raise ValueError("El campo del token debe ser algo como token, access_token o data.token.")
    if k["proteger"] and not all(str(k.get(c, "")).strip() for c in ("sec_base", "sec_tabla", "sec_llave", "sec_valor")):
        raise ValueError("Completa base, tabla, llave y columna de los secuenciales (o desmarca protegerlos).")
    try:
        pausa = max(0, int(float(k.get("pausa_ms") or 300)))
    except ValueError:
        pausa = 300

    cols = {c.lower(): c for c in (k.get("cols") or [])}
    col = lambda nombre: cols.get(nombre.lower(), nombre)
    campo, trama = col(k["campo"]), col(k["col_trama"])
    etiqueta = col("numero_comprobante") if not cols or "numero_comprobante" in cols else campo
    tabla_tramas = _obj(k["base"], k["tabla"])
    en = f"{_q(campo)} IN ({', '.join(_lit_sql(v) for v in valores)})"
    pendiente = ""
    if k["solo_pendientes"] and (not cols or "estado" in cols):
        e = _q(col("estado"))
        pendiente = f" AND ({e} IS NULL OR LTRIM(RTRIM(CAST({e} AS varchar(50)))) = '')"

    # ---- 0. prueba de teclado
    teclado = ("Write-Host 'Teclado OK si esto se ve igual: {}[]|$@\\<>~^#%&*' -ForegroundColor Cyan\n"
               "-- en SSMS:\nSELECT '{}[]|$@\\<>~^#%&*' AS prueba_teclado")

    # ---- 1. SQL antes de enviar
    revisar = [c for c in ("id", "numero_comprobante", "id_externo", "estado", "fecha_in") if not cols or c in cols]
    copia = ""
    antes = [f"-- 1. Revisar: si un comprobante ya tiene estado, ya se proceso (reenviarlo lo DUPLICA)",
             f"SELECT {', '.join(_q(col(c)) for c in revisar) or '*'}",
             f"FROM {tabla_tramas} WITH (NOLOCK)",
             f"WHERE {en};"]
    if k["proteger"]:
        esquema, _, nombre = k["sec_tabla"].partition(".")
        copia = f"{esquema}.{nombre}_BK_{ahora:%Y%m%d_%H%M%S}" if nombre else f"{esquema}_BK_{ahora:%Y%m%d_%H%M%S}"
        antes += ["", "-- 2. Copia de los secuenciales, ANTES de correr el PowerShell",
                  f"SELECT * INTO {_obj(k['sec_base'], copia)}",
                  f"FROM {_obj(k['sec_base'], k['sec_tabla'])};"]

    # ---- 2. PowerShell
    ps = ["Write-Host 'Teclado: {}[]|$@\\<>~' -ForegroundColor Cyan"]
    if str(k["url"]).lower().startswith("https"):
        ps.append("[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12"
                  + (";[Net.ServicePointManager]::ServerCertificateValidationCallback={$true}" if k.get("ignorar_ssl") else ""))
    if k["modo_auth"] != MODOS_AUTH[3]:
        ps.append("$c=Get-Credential -Message 'Usuario y clave del API'")
    if not k["win_auth"]:
        ps.append("$d=Get-Credential -Message 'Usuario y clave de SQL Server'")
    ps.append("$k=New-Object Data.SqlClient.SqlConnectionStringBuilder;$k['Data Source']=" + _ps(k["servidor"])
              + ";$k['Initial Catalog']=" + _ps(k["base"]))
    ps.append("$k['Integrated Security']=$true" if k["win_auth"]
              else "$k['User ID']=$d.UserName;$k['Password']=$d.GetNetworkCredential().Password")
    ps.append("$cn=New-Object Data.SqlClient.SqlConnection $k.ConnectionString;$cn.Open();$q=$cn.CreateCommand()")
    consulta = f"SELECT {_q(etiqueta)}, {_q(trama)} FROM {_qtabla(k['tabla'])} WITH (NOLOCK) WHERE {en}{pendiente}"
    ps.append("$q.CommandText=" + _ps(consulta))
    ps.append("$r=$q.ExecuteReader();$t=@();while($r.Read()){$t+=,@([string]$r[0],[string]$r[1])};$cn.Close()")
    ps.append('Write-Host "Encontrados: $($t.Count) de ' + str(len(valores)) + '"')
    modo = k["modo_auth"]
    if modo in (MODOS_AUTH[1], MODOS_AUTH[2]):          # cambio v2.9: usuario&NEMONICO en claro -> se ofusca (FLIP lo exige)
        ps.append("function Of($s){$r='';for($i=0;$i -lt $s.Length;$i++){$r+=[string]$s[$i]+($i%2)};"
                  "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($r))}")
        ps.append("$au=$c.UserName;$ac=$c.GetNetworkCredential().Password;if($au -like '*&*'){$au=Of $au;$ac=Of $ac}")
    if modo == MODOS_AUTH[1]:
        ps.append("$h=@{Authorization='Basic '+[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($au+':'+$ac))}")
    elif modo == MODOS_AUTH[2]:
        ps.append("$h=@{UsuarioAPI=$au;ClaveAPI=$ac}")
    elif modo == MODOS_AUTH[0]:
        plantilla = k.get("plantilla_login") or '{"usuario": "{usuario}", "clave": "{clave}"}'
        tipo = "application/json; charset=utf-8" if plantilla.lstrip().startswith("{") else "application/x-www-form-urlencoded"
        ps.append("$lb=" + _ps(plantilla) + ".Replace('{usuario}',$c.UserName).Replace('{clave}',$c.GetNetworkCredential().Password)")
        ps.append("$tk=(Invoke-RestMethod " + _ps(k["url_login"]) + " -Method Post -ContentType " + _ps(tipo)
                  + " -Body $lb)." + k["campo_token"])
        ps.append("$h=@{Authorization='Bearer '+$tk}")
    else:
        ps.append("$h=@{}")
    ps.append("$u=" + _ps(k["url"]) + ";$n=0;$e=0")
    ps.append("foreach($x in $t){try{$b=[Convert]::FromBase64String($x[1]);$o=4;if($b[0] -eq 31 -and $b[1] -eq 139){$o=0}")
    ps.append("$z=New-Object IO.Compression.GZipStream((New-Object IO.MemoryStream($b,$o,($b.Length-$o))),'Decompress')")
    ps.append("$j=(New-Object IO.StreamReader($z,[Text.Encoding]::UTF8)).ReadToEnd()")
    ps.append("$s=Invoke-RestMethod $u -Method Post -Headers $h -ContentType 'application/json; charset=utf-8' "
              "-Body ([Text.Encoding]::UTF8.GetBytes($j))")
    ps.append("$m=($s|ConvertTo-Json -Compress -Depth 4)+'';if($m.Length -gt 160){$m=$m.Substring(0,160)};$n++"
              ';Write-Host "$($x[0]) OK $m" -ForegroundColor Green')
    ps.append('}catch{$e++;Write-Host "$($x[0]) ERROR $($_.Exception.Message) $($_.ErrorDetails.Message)" -ForegroundColor Red}')
    ps.append(f"Start-Sleep -Milliseconds {pausa}}}")
    ps.append('Write-Host "TOTAL OK $n ERROR $e" -ForegroundColor Yellow')

    # ---- 3. SQL despues de enviar
    despues = []
    if k["proteger"]:
        t_sec, t_bk = _obj(k["sec_base"], k["sec_tabla"]), _obj(k["sec_base"], copia)
        ll, v = _q(k["sec_llave"]), _q(k["sec_valor"])
        dif = f"WHERE ISNULL(t.{v}, -1) <> ISNULL(bk.{v}, -1)"
        despues = ["-- 1. Secuenciales que cambiaron con el envio (deberian ser solo los de estos emisores)",
                   f"SELECT t.{ll}, bk.{v} AS antes, t.{v} AS ahora",
                   f"FROM {t_sec} t JOIN {t_bk} bk ON bk.{ll} = t.{ll}",
                   dif + ";",
                   "",
                   "-- 2. Si cuadra (y nadie mas facturo mientras tanto), devolverlos a como estaban:",
                   f"UPDATE t SET t.{v} = bk.{v}",
                   f"FROM {t_sec} t JOIN {t_bk} bk ON bk.{ll} = t.{ll}",
                   dif + ";",
                   "",
                   "-- 3. Comprobar: debe salir vacio",
                   f"SELECT t.{ll} FROM {t_sec} t JOIN {t_bk} bk ON bk.{ll} = t.{ll}",
                   dif + ";"]
    else:
        despues = ["-- Secuenciales sin proteccion: quedan como los deje el API."]

    out = {"teclado": _ascii(teclado), "sql_antes": _ascii("\n".join(antes)), "powershell": _ascii("\n".join(ps)),
           "sql_despues": _ascii("\n".join(despues)), "copia": copia, "avisos": []}
    originales = "\n".join(antes + ps + despues)
    raros = _sin_ascii(originales)
    if raros:
        out["avisos"].append("Se quitaron tildes o simbolos no ASCII (" + " ".join(raros) + "): revisa que los "
                             "nombres de servidor, tabla o valores sigan siendo correctos.")
    if k["solo_pendientes"] and cols and "estado" not in cols:
        out["avisos"].append("La tabla no tiene columna 'estado': no se pueden excluir los ya procesados.")
    return out


# ======================================================================= pruebas de conexion
def _ms(t0):
    return f"{(time.perf_counter() - t0) * 1000:.0f} ms"


def _err_sql(ex) -> str:
    txt = str(ex)
    m = re.findall(r"\]([^\[\]]+?)\s*\(\d+\)", txt)   # mensaje limpio del driver ODBC
    return (m[-1] if m else txt).strip()[:220]


def probar_bd(conn: dict, base: str = "", tabla: str = "", col_trama: str = "") -> list:
    """Retorna lista de (nivel, texto) con nivel en ok / warn / err."""
    pasos = []
    t0 = time.perf_counter()
    try:
        cn = conectar_sql(conn, base or "master")
    except Exception as ex:
        pasos.append(("err", f"No conecta a {conn['servidor']}: {mensaje_sql(ex)}"))
        pasos.append(("warn", f"{arquitectura()} · drivers ODBC visibles: {', '.join(drivers_odbc()) or 'ninguno'} · "
                              f"python-tds: {'instalado' if pytds else 'no instalado (pip install python-tds)'}"))
        if "login failed" in str(ex).lower() or "18456" in str(ex):
            pasos.append(("warn", "Usuario o clave incorrectos, o el login no tiene acceso a esa base."))
        elif _es_error_de_red(ex) and not _error_de_atributo(ex):
            pasos.append(("warn", "Revisa el nombre de la instancia, que el servicio este iniciado y el firewall."))
        return pasos
    try:
        pasos.append(("ok", f"Conexion abierta en {_ms(t0)} · {driver_en_uso(conn['servidor'])}"))
        if ruta_usada(conn["servidor"]):
            pasos.append(("warn", f"El SQL Browser no respondio; se conecto por {ruta_usada(conn['servidor'])}. "
                                  "Conviene encender el servicio 'SQL Server Browser' o usar SERVIDOR,PUERTO."))
        cur = cn.cursor()
        cur.execute("SELECT @@SERVERNAME, SUSER_SNAME(), DB_NAME(), "
                    "CAST(SERVERPROPERTY('ProductVersion') AS varchar(30)), "
                    "CAST(SERVERPROPERTY('Edition') AS varchar(80))")
        srv, usr, db, ver, ed = cur.fetchone()
        pasos.append(("ok", f"Servidor {srv} · SQL Server {ver} ({ed})"))
        pasos.append(("ok", f"Usuario {usr} · base {db}"))
        if tabla:
            q = _qtabla(tabla)
            cur.execute("SELECT OBJECT_ID(?), HAS_PERMS_BY_NAME(?, 'OBJECT', 'SELECT')", (q, q))
            oid, perm = cur.fetchone()
            if oid is None:
                pasos.append(("err", f"La tabla {tabla} no existe en {db}"))
                return pasos
            if not perm:
                pasos.append(("err", f"Sin permiso SELECT sobre {tabla}"))
                return pasos
            t1 = time.perf_counter()
            cur.execute(f"SELECT TOP (1) 1 FROM {q} WITH (NOLOCK)")
            cur.fetchall()
            pasos.append(("ok", f"Lectura de {tabla} OK ({_ms(t1)})"))
            if col_trama:
                cur.execute("SELECT COL_LENGTH(?, ?)", (q, col_trama))
                pasos.append(("ok", f"Columna '{col_trama}' encontrada") if cur.fetchone()[0] is not None
                             else ("err", f"La columna '{col_trama}' no existe en {tabla}"))
    except Exception as ex:
        pasos.append(("err", _err_sql(ex)))
    finally:
        cn.close()
    return pasos


def ubicar_flip(url_envio: str, extra_urls=()) -> tuple:
    """nuevo v2.6: (url_sugerida, detalle). Mira con el Swagger si la URL de envío está en un API con las rutas de FLIP
    y, si no, la busca en los puertos de siempre del mismo equipo y en las URLs del config. url_sugerida = '' si la
    actual ya es FLIP o si no se encontró otra. Caso real (lab, 27/11/2026): el 9011 era 'Servicio Web Api' (ApiV5)
    sin FLIP y FLIP respondía en el 9040 (ApiClientUrl)."""
    try:
        import diagnostico_mysatcom as DG
    except ImportError:
        return "", ""
    u = urllib.parse.urlparse(url_envio or URL_DEFAULT)
    if not u.hostname:
        return "", ""
    esq, puerto = u.scheme or "http", u.port or (443 if u.scheme == "https" else 80)
    actual = DG.sondear_api(esq, u.hostname, puerto, espera=4)
    if actual["flip"]:
        return "", "El %d responde FLIP (%s)" % (puerto, actual["titulo"] or actual["tipo"])
    detalle = "El %d %s" % (puerto, "es '%s' sin rutas de FLIP" % actual["titulo"] if actual["swagger"] else
                            ("no tiene Swagger ni la ruta de FLIP" if actual["abierto"] else "no responde"))
    candidatos = []
    for x in extra_urls:
        m = urllib.parse.urlparse(x or "")
        if m.hostname:
            candidatos.append((m.scheme or "http", m.hostname, m.port or (443 if m.scheme == "https" else 80)))
    for p in DG.PUERTOS_API:
        candidatos.append(("https" if p in (442, 444) else "http", u.hostname, p))
    vistos = {(u.hostname.lower(), puerto)}
    for e, h, p in candidatos:
        if (h.lower(), p) in vistos:
            continue
        vistos.add((h.lower(), p))
        d = DG.sondear_api(e, h, p, espera=4)
        if d["flip"]:
            return "%s://%s:%d%s" % (e, h, p, u.path or urllib.parse.urlparse(URL_DEFAULT).path), \
                detalle + "; FLIP responde en %s:%d (%s)" % (h, p, d["titulo"] or d["tipo"])
    return "", detalle + "; no encontré otro puerto con FLIP en %s" % u.hostname


def probar_api(s: dict, cliente=None) -> list:
    """Alcance del servidor, existencia de la ruta y login (Bearer). No hace POST: no procesa nada."""
    pasos = []
    u = urllib.parse.urlparse(s["url_envio"])
    if u.scheme not in ("http", "https") or not u.hostname:
        return [("err", f"URL no valida: {s['url_envio']}")]
    puerto = u.port or (443 if u.scheme == "https" else 80)
    t0 = time.perf_counter()
    try:
        socket.create_connection((u.hostname, puerto), timeout=5).close()
        pasos.append(("ok", f"Servidor {u.hostname}:{puerto} responde ({_ms(t0)})"))
    except OSError as ex:
        pasos.append(("err", f"No hay conexion a {u.hostname}:{puerto} ({ex.strerror or ex})"))
        pasos.append(("warn", "Revisa que el servicio del API este iniciado y el puerto / firewall."))
        return pasos

    headers = {"Accept": "application/json"}
    modo = s["modo_auth"]
    if cliente and modo == MODOS_AUTH[0]:
        t1 = time.perf_counter()
        try:
            cliente.token = None
            cliente.login()
            pasos.append(("ok", f"Login correcto como '{cliente.usuario}', token recibido ({_ms(t1)})"))
        except urllib.error.HTTPError as e:
            pasos.append(("err", f"Login rechazado: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:150]}"))
            return pasos
        except Exception as ex:
            pasos.append(("err", f"Login fallido: {ex}"))
            return pasos
    if cliente:
        try:
            headers.update({k: v for k, v in cliente._headers().items() if k != "Content-Type"})
        except Exception:
            pass

    ctx = ssl._create_unverified_context() if s["ignorar_ssl"] else None
    req = urllib.request.Request(s["url_envio"], headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10, context=ctx) as r:
            codigo = r.status
    except urllib.error.HTTPError as e:
        codigo = e.code
    except Exception as ex:
        pasos.append(("err", f"El servidor no respondio HTTP: {ex}"))
        return pasos
    if codigo == 404:
        pasos.append(("err", "Ruta no encontrada (404): revisa la URL de envío."))
    elif codigo == 405 or codigo < 300:
        pasos.append(("ok", f"Ruta del endpoint existe (GET -> {codigo}; acepta POST)"))
    elif codigo in (401, 403):
        pasos.append(("err" if cliente else "warn",
                      f"El API pide autenticacion (HTTP {codigo})" + (": credenciales rechazadas." if cliente else ".")))
    else:
        pasos.append(("warn", f"Respuesta inesperada HTTP {codigo}"))

    if modo in (MODOS_AUTH[1], MODOS_AUTH[2]) and codigo not in (401, 403):
        pasos.append(("warn", "En Basic/Headers el API solo valida usuario y clave al enviar (POST); "
                              "envia un comprobante de prueba para confirmarlas."))
    try:                                                 # nuevo v2.6: ¿es de verdad el API de FLIP?
        extra = [leer_mysatcom_config(s["config_path"])["api"]["url"]] if s.get("config_path") and \
            os.path.isfile(s["config_path"]) else []
    except Exception:
        extra = []
    sugerida, detalle = ubicar_flip(s["url_envio"], extra)
    if sugerida:
        pasos.append(("err", detalle + ". Cambia la URL de envío a " + sugerida))
        pasos.append(("sugerida", sugerida))
    elif detalle:
        pasos.append(("ok" if "responde FLIP" in detalle else "warn", detalle))
    return pasos



# ======================================================================= interfaz (PySide6)
try:
    from PySide6.QtCore import Qt, QRect, QSize, QTimer, QUrl
    from PySide6.QtGui import (QAction, QBrush, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter, QShortcut,
                               QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextFormat, QTextOption)
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
        QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox,
        QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSplitter, QStackedWidget, QTableWidget,
        QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout, QWidget, QStyle, QStyledItemDelegate, QRadioButton,
        QBoxLayout, QScrollArea, QLayout, QCompleter, QTreeWidget, QTreeWidgetItem)
except ImportError:
    sys.exit("Falta la libreria de la interfaz. Instalala una vez con:\n    pip install PySide6-Essentials")

# Tema compartido El Diablo: si satcom_theme.py esta junto a este archivo, se usa ese (mismos tokens,
# fuentes y animaciones que el dashboard). Si no, quedan estos mismos colores.
try:
    import satcom_theme as ST
except ImportError:
    ST = None

OSCURO = dict(
    canvas="#07080B", surface="#0E1016", surface2="#13161E", line="#1D2128", line_fuerte="#323A44",
    ink_alto="#E8F1FC", ink="#D3E2F7", muted="#9BA8BE", ayuda="#76839A", eyebrow="#9BA8BE",
    accent="#1373E7", accent_hover="#4A97F2", accent_soft="#08172A", on_accent="#FFFFFF",
    cta="#E52521", cta_hover="#D21F1B", cta_pressed="#B51915", on_cta="#FFFFFF",
    titulo_arriba="#F4F8FF", titulo_abajo="#85BCFA", titulo_destello="#FFFFFF", dato="#7AB8FF",
    ok="#B8E600", ok_soft="#1A200A", warn="#F5B53D", warn_soft="#2A1D07", bad="#F2555A", bad_soft="#2A0E10")
CLARO = dict(
    canvas="#F2F5FA", surface="#FFFFFF", surface2="#F6F8FC", line="#D7DEEA", line_fuerte="#B7C3D6",
    ink_alto="#0A0F1A", ink="#141B28", muted="#4B5568", ayuda="#5A6478", eyebrow="#4B5568",
    accent="#0B5FC0", accent_hover="#094C9A", accent_soft="#DDE8F8", on_accent="#FFFFFF",
    cta="#C8201C", cta_hover="#A91B17", cta_pressed="#8E1512", on_cta="#FFFFFF",
    titulo_arriba="#0A1222", titulo_abajo="#0B5FC0", titulo_destello="#4A97F2", dato="#0B4A94",
    ok="#3F6200", ok_soft="#EAF5C8", warn="#8A5A00", warn_soft="#FBEBC8", bad="#B42A24", bad_soft="#FADBD9")
F_DISPLAY = ["Space Grotesk", "Bahnschrift", "Segoe UI"]
F_TEXTO = ["Inter", "Segoe UI Variable Text", "Segoe UI", "Arial"]
F_MONO = ["JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono"]
if ST:
    OSCURO, CLARO = ST.OSCURO, ST.CLARO
    F_DISPLAY, F_TEXTO, F_MONO = ST.F_DISPLAY, ST.F_TEXTO, ST.F_MONO

_TEMA = [OSCURO]          # tema activo (lo cambia el boton Tema claro / oscuro)


def T():
    return _TEMA[0]


# Lo que el tema compartido no trae (combos, casillas, pestañas, barras...) y las pildoras de estado.
QSS_PROPIO = """
QTreeWidget { background: @surface; color: @ink; border: 1px solid @line; border-radius: 12px; outline: none; }
QTreeWidget::item { padding: 4px 4px; border-bottom: 1px solid @line; }
QTreeWidget::item:selected { background: @accent_soft; color: @ink_alto; }
#tarjeta { background: @surface; border: 1px solid @line; border-radius: 16px; }
#cabecera { background: transparent; }
#etiqueta { color: @muted; }
#dimension { color: @ayuda; font-family: @f_mono; font-size: 11px; letter-spacing: 1px; }
#estado { color: @muted; font-size: 12px; }
#conteo { color: @ink_alto; font-weight: 600; }
#dialogoTitulo { font-family: @f_display; font-size: 20px; font-weight: 500; color: @ink_alto; }
#nombreFirma { font-family: @f_display; font-size: 19px; font-weight: 600; color: @accent_hover; }
#vacio { color: @muted; font-size: 14px; background: @surface; border: 1px solid @line; border-radius: 12px; }

QComboBox { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
QComboBox:hover { border-color: @line_fuerte; }
QComboBox:focus, QComboBox:on { border-color: @accent; }
QComboBox:disabled { color: @ayuda; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: @surface2; border: 1px solid @line_fuerte; outline: none;
                              selection-background-color: @accent_soft; selection-color: @ink_alto; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator, QTableWidget::indicator { width: 16px; height: 16px; border: 1px solid @line_fuerte;
                                               border-radius: 4px; background: @surface2; }
QCheckBox::indicator:hover { border-color: @accent; }
QCheckBox::indicator:checked, QTableWidget::indicator:checked { background: @accent; border-color: @accent_hover; }
QCheckBox:disabled { color: @ayuda; }
QRadioButton { spacing: 8px; }
QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid @line_fuerte; border-radius: 8px; background: @surface2; }
QRadioButton::indicator:hover { border-color: @accent; }
QRadioButton::indicator:checked { background: @accent; border-color: @accent_hover; }
QRadioButton:disabled { color: @ayuda; }
QPlainTextEdit#editorGrande { font-size: 14px; }
QPushButton#plegar { background: transparent; border: none; padding: 2px 0; text-align: left; font-family: @f_mono;
                     font-size: 11px; font-weight: 600; color: @eyebrow; letter-spacing: 1.6px; }
QPushButton#plegar:hover { color: @accent_hover; }
QScrollArea#raiz { background: @canvas; border: none; }
#marco { background: @surface2; border: 1px solid @line; border-radius: 10px; }

QPlainTextEdit, QTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px;
                            font-family: @f_mono; font-size: 12px; color: @ink;
                            selection-background-color: @accent; selection-color: @on_accent; }
QPlainTextEdit:focus, QTextEdit:focus { border-color: @accent; }
QListWidget { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 4px;
              font-family: @f_mono; font-size: 12px; outline: none; }
QListWidget::item { padding: 6px 8px; border-radius: 6px; }
QListWidget::item:selected { background: @accent_soft; color: @ink_alto; }

QTabWidget::pane { border: 1px solid @line; border-radius: 12px; background: @surface; top: -1px; }
QTabBar::tab { background: transparent; color: @muted; border: 1px solid transparent; border-radius: 14px;
               padding: 6px 14px; margin: 0 6px 6px 0; font-weight: 500; }
QTabBar::tab:hover { color: @ink; }
QTabBar::tab:selected { background: @accent_soft; color: @accent_hover; border-color: @accent; font-weight: 600; }

QProgressBar { background: @surface2; border: 1px solid @line; border-radius: 4px; max-height: 8px; text-align: center; }
QProgressBar::chunk { background: @accent; border-radius: 3px; }

QMenuBar { background: @canvas; color: @muted; padding: 2px 6px; }
QMenuBar::item { padding: 5px 10px; border-radius: 6px; background: transparent; }
QMenuBar::item:selected { background: @accent_soft; color: @accent_hover; }

QPushButton#pildora, QPushButton#pildoraOk, QPushButton#pildoraMal {
    border-radius: 13px; padding: 4px 12px; min-height: 16px; font-size: 12px; font-weight: 600; }
QPushButton#pildora { background: @surface2; color: @muted; border: 1px solid @line_fuerte; }
QPushButton#pildoraOk { background: @ok_soft; color: @ok; border: 1px solid @ok; }
QPushButton#pildoraMal { background: @bad_soft; color: @bad; border: 1px solid @bad; }
QPushButton#pildora:hover, QPushButton#pildoraOk:hover, QPushButton#pildoraMal:hover { border-color: @accent_hover; }
QPushButton#peligro { background: transparent; border: 1px solid @bad; color: @bad; border-radius: 16px;
                      padding: 7px 16px; font-weight: 600; }
QPushButton#peligro:hover { background: @bad_soft; }
QPushButton#peligro:disabled { color: @ayuda; border-color: @line; }
QPushButton::menu-indicator { subcontrol-position: right center; right: 8px; }
"""

# Copia corta del QSS del tema, para cuando satcom_theme.py no esta junto al script.
QSS_BASE = """
QWidget { color: @ink; font-family: @f_texto; font-size: 13px; }
QMainWindow, #raiz, QDialog { background: @canvas; }
#titulo { font-family: @f_display; font-size: 26px; font-weight: 500; color: @ink_alto; }
#seccion { font-family: @f_mono; font-size: 11px; font-weight: 500; color: @eyebrow; letter-spacing: 1.6px; }
#suave { color: @muted; }
#firma { color: @ayuda; font-size: 11px; }
#raya { background: @line; }
QLineEdit { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 7px 10px;
            selection-background-color: @accent; selection-color: @on_accent; }
QLineEdit:focus { border-color: @accent; }
QPushButton { border-radius: 8px; padding: 8px 14px; font-weight: 600; }
QPushButton#primario { background: @cta; color: @on_cta; border: 1px solid @cta_hover; min-height: 22px;
                       padding: 9px 22px; border-radius: 6px; font-size: 14px; }
QPushButton#primario:hover { background: @cta_hover; }
QPushButton#primario:disabled { background: @surface2; border-color: @line; color: @ayuda; }
QPushButton#secundario { background: @surface2; color: @ink_alto; border: 1px solid @line_fuerte; min-height: 18px;
                         padding: 7px 18px; border-radius: 16px; font-weight: 500; }
QPushButton#secundario:hover { border-color: @accent; color: @accent_hover; }
QPushButton#secundario:disabled { color: @ayuda; border-color: @line; }
QPushButton#plano { background: transparent; border: 1px solid transparent; color: @accent_hover; padding: 4px 8px; }
QPushButton#plano:hover { background: @accent_soft; }
QPushButton#opcion { background: transparent; border: 1px solid @line; color: @muted; padding: 7px 14px;
                     border-radius: 14px; font-weight: 500; }
QPushButton#opcion:checked { background: @accent_soft; border-color: @accent; color: @accent_hover; font-weight: 600; }
QTableWidget { background: @surface; border: 1px solid @line; border-radius: 12px; gridline-color: transparent; outline: none; }
QTableWidget::item { padding: 0 8px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @accent_soft; color: @ink_alto; }
QHeaderView::section { background: @surface2; color: @eyebrow; border: none; border-bottom: 1px solid @line;
                       padding: 8px 8px; font-family: @f_mono; font-size: 11px; font-weight: 600; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar:horizontal { background: transparent; height: 8px; }
QScrollBar::handle { background: @line_fuerte; border-radius: 4px; min-height: 28px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { height: 0; width: 0; }
QSplitter::handle { background: transparent; }
QToolTip { background: @surface2; color: @ink; border: 1px solid @line_fuerte; padding: 6px 9px; }
QMenu { background: @surface2; border: 1px solid @line; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 12px; border-radius: 6px; }
QMenu::item:selected { background: @accent_soft; color: @accent_hover; }
"""


def hoja_estilos(tema):
    if ST:
        return ST.hoja(QSS_PROPIO, tema)
    valores = dict(tema, f_display=", ".join('"%s"' % f for f in F_DISPLAY),
                   f_texto=", ".join('"%s"' % f for f in F_TEXTO), f_mono=", ".join('"%s"' % f for f in F_MONO))
    texto = QSS_BASE + QSS_PROPIO
    for clave in sorted(valores, key=len, reverse=True):
        texto = texto.replace("@" + clave, valores[clave])
    return texto


def fuente_mono(px=12):
    f = QFont()
    f.setFamilies(F_MONO)
    f.setPixelSize(px)
    return f


def color(tono):
    """'ok' / 'warn' / 'bad' / 'muted' / 'ink' -> color del tema activo."""
    return T().get({"err": "bad", "error": "bad", "aviso": "warn"}.get(tono, tono), T()["ink"])


# ----------------------------------------------------------------------- hilos
# Los hilos de trabajo NUNCA tocan la interfaz: dejan lo que hay que hacer en esta cola y la
# ventana principal la procesa cada 30 ms (Ventana._bombear_ui), tambien con dialogos abiertos.
_COLA_UI = queue.Queue()


def en_ui(fn, *args):
    _COLA_UI.put((fn, args))


def registrar_error(contexto: str, ex: BaseException = None):
    try:
        with open(os.path.join(_datos_dir(), "reprocesador_errores.log"), "a", encoding="utf-8") as f:   # cambio: _datos_dir()
            f.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] {contexto}\n")
            f.write("".join(traceback.format_exception(type(ex), ex, ex.__traceback__)) if ex else "")
    except OSError:
        pass


def correr_en_hilo(_widget, trabajo, al_terminar):
    """Ejecuta trabajo() en un hilo y llama al_terminar(resultado, error) en el hilo de la UI."""
    def w():
        try:
            res, err = trabajo(), None
        except Exception as ex:
            res, err = None, ex
        en_ui(al_terminar, res, err)
    threading.Thread(target=w, daemon=True).start()


# ----------------------------------------------------------------------- piezas de interfaz
def boton(texto, tipo="secundario", al_clic=None, ayuda=""):
    b = QPushButton(texto, objectName=tipo)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if al_clic:
        b.clicked.connect(lambda _=False: al_clic())
    if ayuda:
        b.setToolTip(ayuda)
    return b


def etiqueta(texto="", nombre="etiqueta", ajustar=False):
    l = QLabel(texto, objectName=nombre)
    l.setWordWrap(ajustar)
    l.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return l


def seccion(texto):
    return QLabel(texto, objectName="seccion")


def pintar(lbl, texto, tono="muted"):
    """Pone texto en una etiqueta con el color de un tono del tema."""
    lbl.setText(texto)
    lbl.setStyleSheet(f"color: {color(tono)};")
    lbl._tono = tono


def combo(ancho=None, editable=False, valores=(), ayuda=""):
    c = QComboBox()
    c.setEditable(editable)
    c.addItems(list(valores))
    if ancho:
        c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(ancho)
    else:
        c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    if ayuda:
        c.setToolTip(ayuda)
    return c


def poner_items(cb, valores, preferido=""):
    cb.blockSignals(True)
    cb.clear()
    cb.addItems([str(v) for v in valores])
    if preferido and preferido in valores:
        cb.setCurrentText(preferido)
    elif valores:
        cb.setCurrentIndex(0)
    cb.blockSignals(False)


def campo(texto="", ancho=None, ayuda="", clave=False):
    e = QLineEdit(texto)
    if ancho:
        e.setFixedWidth(ancho)
    if ayuda:
        e.setToolTip(ayuda)
    if clave:
        e.setEchoMode(QLineEdit.EchoMode.Password)
    return e


def editor(solo_lectura=False, ajustar=False, alto=None):
    t = QPlainTextEdit()
    t.setReadOnly(solo_lectura)
    t.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth if ajustar else QPlainTextEdit.LineWrapMode.NoWrap)
    if ajustar:
        t.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
    if alto:
        t.setFixedHeight(alto)
    return t


def tarjeta():
    f = QFrame(objectName="tarjeta")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 12, 16, 14)
    lay.setSpacing(8)
    return f, lay


def fila(*widgets, espacio=8, estirar=None):
    h = QHBoxLayout()
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(espacio)
    for w in widgets:
        if w is None:
            h.addStretch(1)
        elif isinstance(w, int):
            h.addSpacing(w)
        elif hasattr(w, "addWidget") and not isinstance(w, QWidget):
            h.addLayout(w)
        else:
            h.addWidget(w, 1 if w is estirar else 0)
    return h


class Flujo(QLayout):
    """Fila que se parte en varias líneas cuando no cabe (responsive): nunca corta ni esconde controles."""

    def __init__(self, padre=None, h=8, v=8):
        super().__init__(padre)
        self._items, self.h, self.v = [], h, v
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, it):
        self._items.append(it)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._acomodar(QRect(0, 0, w, 0), True)

    def setGeometry(self, r):
        super().setGeometry(r)
        self._acomodar(r, False)

    def sizeHint(self):
        """Ancho preferido = todo en una sola línea (así usa el espacio cuando lo hay)."""
        vis = [it for it in self._items if not it.isEmpty()]
        if not vis:
            return QSize(0, 0)
        m = self.contentsMargins()
        w = sum(it.sizeHint().width() for it in vis) + self.h * (len(vis) - 1) + m.left() + m.right()
        h = max(it.sizeHint().height() for it in vis) + m.top() + m.bottom()
        return QSize(w, h)

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            if not it.isEmpty():
                s = s.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _acomodar(self, r, prueba):
        m = self.contentsMargins()
        izq, der = r.x() + m.left(), r.right() - m.right()
        y, lineas, linea, ancho = r.y() + m.top(), [], [], 0
        for it in self._items:
            if it.isEmpty():
                continue
            w = min(it.sizeHint().width(), max(der - izq + 1, 1))
            if linea and ancho + self.h + w > der - izq + 1:
                lineas.append(linea)
                linea, ancho = [], 0
            ancho += (self.h if linea else 0) + w
            linea.append((it, w))
        if linea:
            lineas.append(linea)
        for n, linea in enumerate(lineas):
            alto = max(it.sizeHint().height() for it, _ in linea)
            x = izq
            for it, w in linea:
                h = it.sizeHint().height()
                if not prueba:
                    it.setGeometry(QRect(x, y + (alto - h) // 2, w, h))
                x += w + self.h
            y += alto + (self.v if n < len(lineas) - 1 else 0)
        return y - r.y() + m.bottom()


def flujo(*widgets, h=8, v=8):
    """Contenedor responsive: los controles van en línea y bajan a la siguiente si no caben."""
    caja = QWidget()
    lay = Flujo(caja, h, v)
    for w in widgets:
        if w is None:
            continue
        if isinstance(w, int):
            sep = QWidget()
            sep.setFixedSize(w, 1)
            w = sep
        lay.addWidget(w)
    pol = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    pol.setHeightForWidth(True)
    caja.setSizePolicy(pol)
    return caja


def fila_w(*widgets, espacio=4):
    """Varios controles juntos como un solo bloque (no se separan al acomodarse)."""
    caja = QWidget()
    caja.setLayout(fila(*widgets, espacio=espacio))
    return caja


def par(texto, widget, ayuda=""):
    """Etiqueta + control que nunca se separan al acomodarse."""
    caja = QWidget()
    h = QHBoxLayout(caja)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(6)
    l = etiqueta(texto)
    if ayuda:
        l.setToolTip(ayuda)
    h.addWidget(l)
    h.addWidget(widget)
    return caja


class _Fondo(QStyledItemDelegate):
    """Con hoja de estilos en ::item Qt ignora el color de fondo de cada celda: aquí se pinta a mano."""

    def paint(self, p, op, idx):
        fondo = idx.data(Qt.ItemDataRole.BackgroundRole)
        if fondo is not None and not (op.state & QStyle.StateFlag.State_Selected):
            p.fillRect(op.rect, fondo)
        super().paint(p, op, idx)


def tabla(titulos, anchos=None, filas_alto=30):
    t = QTableWidget(0, len(titulos))
    t.setItemDelegate(_Fondo(t))
    t.setHorizontalHeaderLabels(list(titulos))
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(filas_alto)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setShowGrid(False)
    t.setWordWrap(False)
    t.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    h = t.horizontalHeader()
    h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    h.setHighlightSections(False)
    for i, w in enumerate(anchos or []):
        t.setColumnWidth(i, w)
    h.setStretchLastSection(True)
    return t


def celda(texto, mono=False, derecha=False):
    it = QTableWidgetItem("" if texto is None else str(texto))
    if mono:
        it.setFont(fuente_mono(12))
    if derecha:
        it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
    return it


def _mensaje(padre, icono, titulo, texto, botones, por_defecto=0):
    caja = QMessageBox(padre)
    caja.setIcon(icono)
    caja.setWindowTitle(titulo)
    caja.setText(texto)
    hechos = []
    for i, (txt, rol) in enumerate(botones):
        b = caja.addButton(txt, rol)
        hechos.append(b)
        if i == por_defecto:
            caja.setDefaultButton(b)
    caja.exec()
    return hechos.index(caja.clickedButton()) if caja.clickedButton() in hechos else None


def info(padre, titulo, texto):
    _mensaje(padre, QMessageBox.Icon.Information, titulo, texto, [("Aceptar", QMessageBox.ButtonRole.AcceptRole)])


def advertir(padre, titulo, texto):
    _mensaje(padre, QMessageBox.Icon.Warning, titulo, texto, [("Aceptar", QMessageBox.ButtonRole.AcceptRole)])


def error(padre, titulo, texto):
    _mensaje(padre, QMessageBox.Icon.Critical, titulo, texto, [("Aceptar", QMessageBox.ButtonRole.AcceptRole)])


def preguntar(padre, titulo, texto, alerta=False) -> bool:
    r = _mensaje(padre, QMessageBox.Icon.Warning if alerta else QMessageBox.Icon.Question, titulo, texto,
                 [("Sí", QMessageBox.ButtonRole.YesRole), ("No", QMessageBox.ButtonRole.NoRole)], 1 if alerta else 0)
    return r == 0


def preguntar3(padre, titulo, texto):
    """True (Sí) / False (No) / None (Cancelar)."""
    r = _mensaje(padre, QMessageBox.Icon.Question, titulo, texto,
                 [("Sí", QMessageBox.ButtonRole.YesRole), ("No", QMessageBox.ButtonRole.NoRole),
                  ("Cancelar", QMessageBox.ButtonRole.RejectRole)], 2)
    return {0: True, 1: False}.get(r)


class Dialogo(QDialog):
    """Ventana de dialogo con titulo grande y pie de botones, del mismo estilo que el resto."""

    def __init__(self, padre, titulo, subtitulo="", modal=True):
        super().__init__(padre)
        self.setWindowTitle(titulo)
        self.setModal(modal)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(22, 18, 22, 18)
        self.lay.setSpacing(8)
        self.lay.addWidget(QLabel(titulo, objectName="dialogoTitulo"))
        self.sub = etiqueta(subtitulo, "suave", ajustar=True)
        self.sub.setVisible(bool(subtitulo))
        self.lay.addWidget(self.sub)
        self.pie = QHBoxLayout()
        self.pie.setSpacing(8)

    def cerrar_pie(self):
        self.lay.addSpacing(8)
        self.lay.addLayout(self.pie)


def elegir_config(padre, s: dict) -> str:
    """Explorador para buscar el mySatcom.config en cualquier carpeta (arranca en la última usada)."""
    previa = s.get("config_path", "")
    inicial = os.path.dirname(previa) if previa and os.path.isdir(os.path.dirname(previa)) else \
        next((d for d in (r"C:\MySatcom", r"C:\DatosAPP", _base_dir()) if os.path.isdir(d)), _base_dir())
    ruta, _ = QFileDialog.getOpenFileName(padre, "Seleccionar mySatcom.config", inicial,
                                          "Archivos .config (*.config);;XML (*.xml);;Todos los archivos (*)")
    return ruta


# ======================================================================= ventana de pruebas
class VentanaPrueba(Dialogo):
    """Muestra 'Probando...' y luego la lista de pasos con su insignia."""
    INSIGNIAS = {"ok": ("OK", "ok"), "warn": ("AVISO", "warn"), "err": ("ERROR", "bad")}

    def __init__(self, padre, titulo):
        super().__init__(padre, titulo)
        self.setMinimumWidth(560)
        self.cuerpo = QVBoxLayout()
        self.cuerpo.setSpacing(6)
        self.lay.addLayout(self.cuerpo)
        self.barra = QProgressBar()
        self.barra.setRange(0, 0)
        self.cuerpo.addWidget(self.barra)
        self.cuerpo.addWidget(etiqueta("Probando...", "suave"))
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cerrar", "secundario", self.close))
        self.cerrar_pie()
        self.show()

    def mostrar(self, pasos: list):
        if not self.isVisible():
            return
        while self.cuerpo.count():
            w = self.cuerpo.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        for nivel, texto in pasos:
            if nivel not in self.INSIGNIAS:               # nuevo v2.6: ("sugerida", url) es un dato, no una línea
                continue
            ins, tono = self.INSIGNIAS[nivel]
            f = QWidget()
            h = QHBoxLayout(f)
            h.setContentsMargins(0, 2, 0, 2)
            b = QLabel(ins)
            b.setAlignment(Qt.AlignmentFlag.AlignCenter)
            b.setFixedWidth(58)
            b.setStyleSheet(f"background: {T()[tono + '_soft']}; color: {T()[tono]}; border: 1px solid {T()[tono]};"
                            "border-radius: 6px; padding: 2px 0; font-size: 11px; font-weight: 700;")
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
            l = etiqueta(texto, ajustar=True)
            l.setStyleSheet(f"color: {T()['bad'] if nivel == 'err' else T()['ink']};")
            h.addWidget(l, 1)
            self.cuerpo.addWidget(f)
        ok = all(n != "err" for n, _ in pasos)
        fin = etiqueta("Todo en orden" if ok else "Hay errores: revisa los puntos en rojo")
        fin.setStyleSheet(f"color: {T()['ok'] if ok else T()['bad']}; font-weight: 700; margin-top: 8px;")
        self.cuerpo.addWidget(fin)
        self.adjustSize()


def ejecutar_prueba(padre, titulo, trabajo, al_terminar=None):
    v = VentanaPrueba(padre, titulo)

    def fin(pasos, err):
        pasos = pasos if pasos is not None else [("err", str(err))]
        v.mostrar(pasos)
        if al_terminar:
            al_terminar(pasos)
    correr_en_hilo(padre, trabajo, fin)


# ======================================================================= dialogo revisar envio
class DialogoConfirmarEnvio(Dialogo):
    """Una sola ventana para revisar lo que se va a enviar. self.resultado = items a enviar o None.
    Al aceptar quedan self.proteger (restaurar al final) y self.manual (asignar el secuencial a mano)."""

    def __init__(self, padre, items, cli, proteger, tabla_sec, es_duplicado, sec_ok=True, manual=False):
        u = urllib.parse.urlparse(cli.url_envio)
        cuenta_f = {}
        for it in items:
            cuenta_f[it.get("fuente", "?")] = cuenta_f.get(it.get("fuente", "?"), 0) + 1
        super().__init__(padre, "Revisar antes de enviar",
                         f"Destino: {u.netloc}{u.path}  ·  {cli.modo}  ·  "
                         + ", ".join(f"{n} desde {f}" for f, n in cuenta_f.items()))
        self.resize(820, 600)
        self.resultado = None
        self.proteger, self.manual = bool(proteger and sec_ok), bool(manual and sec_ok)
        self.items, self.es_dup = items, es_duplicado
        dups = [it for it in items if es_duplicado(it)]

        marco = QFrame(objectName="marco")
        ms = QVBoxLayout(marco)
        ms.setContentsMargins(14, 10, 14, 10)
        ms.setSpacing(6)
        ms.addWidget(seccion("Secuenciales"))
        self.r_restaurar = QRadioButton("Dejarlos como estaban (restaurar)")
        self.r_aumento = QRadioButton("Dejar el aumento del API")
        self.chk_manual = QCheckBox("Asignar el secuencial a mano (armar grupos por establecimiento / punto / tipo y "
                                    "numerarlos)")
        if not sec_ok:
            l = etiqueta("", ajustar=True)
            pintar(l, "No hay tabla de secuenciales elegida: quedaran como los deje el API y no se puede asignar a mano. "
                      "Para elegirla: 1 · Conexión y tablas > 'Proteger secuenciales' > Cambiar (sat_catalogo · "
                      "dbo.sc_emision_documento).", "warn")
            ms.addWidget(l)
        else:
            self.r_restaurar.setToolTip(f"Copia {tabla_sec} antes de enviar y al final restaura las filas que cambiaron")
            self.r_aumento.setToolTip("No restaura: los secuenciales quedan como los deje el API (igual se saca una "
                                      "copia de respaldo si asignas a mano)")
            grupo = QButtonGroup(self)
            grupo.addButton(self.r_restaurar)
            grupo.addButton(self.r_aumento)
            (self.r_restaurar if self.proteger else self.r_aumento).setChecked(True)
            self.f_al_terminar = fila_w(etiqueta("Al terminar:"), self.r_restaurar, 14, self.r_aumento, espacio=8)
            ms.addWidget(self.f_al_terminar)
            self.chk_manual.setToolTip("Paso 1: armas grupos y eliges su consecutivo. Paso 2: numeras cada grupo. Al final "
                                       "del envío te pregunto si restaurar los secuenciales o dejar lo que sumó el API")
            self.chk_manual.setChecked(self.manual)
            self.chk_manual.toggled.connect(self._contar)
            ms.addWidget(self.chk_manual)
            self.lbl_manual = etiqueta("", ajustar=True)
            pintar(self.lbl_manual, "Al terminar el envío te pregunto si restaurar los secuenciales como estaban o "
                                    "dejarlos con lo que sumó el API.", "ok")
            ms.addWidget(self.lbl_manual)
        self.lay.addWidget(marco)
        self.sec_ok = sec_ok

        editados = sum(1 for it in items if it.get("editado"))
        if editados:
            l = etiqueta()
            pintar(l, f"{editados} comprobante(s) editado(s) a mano: se envia la version editada.", "accent_hover")
            self.lay.addWidget(l)
        cols = ("fuente_vis", "folio", "bill", "validacion", "comprobante")
        tv = tabla(("Fuente", "Folio", "Bill", "Validación BD", "Comprobante en BD"), (110, 90, 80, 280))
        cuenta = {}
        for it in items:
            if it.get("folio"):
                cuenta[it["folio"]] = cuenta.get(it["folio"], 0) + 1
        repetidos = sorted(f for f, n in cuenta.items() if n > 1)
        tv.setRowCount(len(items))
        for r, it in enumerate(items):
            for c, k in enumerate(cols):
                cel = celda(it.get(k, "") or (it.get("fuente", "") if k == "fuente_vis" else ""),
                            mono=k in ("folio", "bill", "comprobante"))
                if es_duplicado(it):
                    cel.setBackground(QColor(T()["warn_soft"]))
                if it.get("folio") in repetidos:
                    cel.setForeground(QColor(T()["bad"]))
                tv.setItem(r, c, cel)
        self.lay.addWidget(tv, 1)

        self.excluir = QCheckBox(f"Excluir los {len(dups)} posible(s) duplicado(s) (en amarillo): ya tienen una "
                                 "trama procesada sin error en la BD")
        self.excluir.setChecked(bool(dups))
        self.excluir.setVisible(bool(dups))
        self.excluir.toggled.connect(self._contar)
        self.lay.addWidget(self.excluir)
        self.uno_por_folio = QCheckBox(f"Enviar solo uno por folio (el primero de la lista). Repetidos: "
                                       f"{', '.join(repetidos[:8])}{'...' if len(repetidos) > 8 else ''}")
        self.uno_por_folio.setChecked(bool(repetidos))
        self.uno_por_folio.setVisible(bool(repetidos))
        self.uno_por_folio.toggled.connect(self._contar)
        self.lay.addWidget(self.uno_por_folio)

        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        self.btn = boton("", "primario", self._ok)
        self.btn.setDefault(True)
        self.pie.addWidget(self.btn)
        self.cerrar_pie()
        self._contar()

    def _a_enviar(self):
        out, vistos = [], set()
        for it in self.items:
            if self.excluir.isChecked() and self.es_dup(it):
                continue
            f = it.get("folio")
            if self.uno_por_folio.isChecked() and f:
                if f in vistos:
                    continue
                vistos.add(f)
            out.append(it)
        return out

    def _contar(self, *_):
        n = len(self._a_enviar())
        manual = self.sec_ok and self.chk_manual.isChecked()
        if self.sec_ok:                                  # con asignación manual la decisión se toma al final
            self.f_al_terminar.setVisible(not manual)
            self.lbl_manual.setVisible(manual)
        self.btn.setText(f"Siguiente: asignar secuenciales ({n})" if manual else f"Enviar {n} comprobante(s)")
        self.btn.setEnabled(bool(n))

    def _ok(self):
        self.resultado = self._a_enviar()
        self.proteger = bool(self.sec_ok and self.r_restaurar.isChecked())
        self.manual = bool(self.sec_ok and self.chk_manual.isChecked())
        self.accept()


# ======================================================================= secuenciales
class VentanaSecuenciales(Dialogo):
    """Muestra donde va cada secuencial (solo lectura) para revisarlo antes de enviar."""

    def __init__(self, padre, conn, base, tabla_sec, info, emisores: set, copia: str = ""):
        super().__init__(padre, "Secuenciales actuales", modal=False)
        self.setWindowTitle(f"Secuenciales · {base}.{tabla_sec}")
        self.resize(980, 520)
        self.setMinimumSize(640, 360)
        self.conn, self.base, self.tabla, self.info, self.emisores, self.copia = conn, base, tabla_sec, info, emisores, copia
        self.filas, self.antes = [], {}
        self.lbl = etiqueta("", "suave")
        self.lay.addWidget(self.lbl)
        self.solo = QCheckBox(f"Solo emisores de los comprobantes a enviar ({', '.join(sorted(emisores))})"
                              if emisores else "Solo emisores de los comprobantes (no hay comprobantes cargados)")
        self.solo.setChecked(bool(emisores))
        self.solo.setEnabled(bool(emisores))
        self.solo.toggled.connect(self._pintar)
        self.lay.addLayout(fila(self.solo, None, boton("Refrescar", "secundario", self.cargar)))
        self.ex = info["extras"]
        self.cols = ["llave"] + self.ex + ["valor", "Prefijo", "SecuenciaFin", "copia"]
        tit = {"llave": info["llave"], "valor": f"{info['valor']} (siguiente)", "Prefijo": "Prefijo",
               "SecuenciaFin": "Fin rango", "copia": "En copia"}
        self.tv = tabla([tit.get(c, c) for c in self.cols])
        for i, c in enumerate(self.cols):
            self.tv.setColumnWidth(i, 170 if c == "valor" else 110)
        self.tv.setColumnHidden(len(self.cols) - 1, not copia)
        self.lay.addWidget(self.tv, 1)
        ley = etiqueta("Azul = emisor de los comprobantes a enviar · Amarillo = distinto a la copia · "
                       "Rojo = siguiente fuera del rango", "suave")
        self.pie.addWidget(ley)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cerrar", "secundario", self.close))
        self.cerrar_pie()
        self.show()
        self.cargar()

    def cargar(self):
        pintar(self.lbl, "Leyendo...")

        def trabajo():
            filas = leer_tabla_secuenciales(self.conn, self.base, self.tabla, self.info)
            antes = {}
            if self.copia:
                k, v = _q(self.info["llave"]), _q(self.info["valor"])
                _, rows = consultar(self.conn, self.base, f"SELECT {k}, {v} FROM {_qtabla(self.copia)}")
                antes = {r[0]: _a_siguiente(self.info, r[1]) for r in rows}
            return filas, antes

        def fin(res, err):
            if not self.isVisible():
                return
            if err:
                pintar(self.lbl, mensaje_sql(err), "bad")
                return
            self.filas, self.antes = res
            self._pintar()
        correr_en_hilo(self, trabajo, fin)

    def _emisor(self, f):
        for e in self.ex:
            if "emisor" in e.lower():
                return _txt(f.get(e))
        return ""

    def _pintar(self, *_):
        solo = self.solo.isChecked() and self.emisores
        visibles = [f for f in self.filas if not (solo and self._emisor(f) not in self.emisores)]
        self.tv.setRowCount(len(visibles))
        for r, f in enumerate(visibles):
            rel = self._emisor(f) in self.emisores
            en_copia = self.antes.get(f["llave"], "")
            fondo = None
            if self.copia and en_copia != "" and en_copia != f["valor"]:
                fondo = T()["warn_soft"]
            elif rel:
                fondo = T()["accent_soft"]
            fuera = False
            try:
                fin_r = float(f.get("SecuenciaFin") or 0)
                fuera = fin_r > 0 and float(f["valor"]) > fin_r
            except (TypeError, ValueError):
                pass
            fin_txt = f.get("SecuenciaFin", "")
            fin_txt = fin_txt[:-2] if fin_txt.endswith(".0") else fin_txt
            valores = [f["llave"]] + [_txt(f.get(e)) for e in self.ex] + \
                [f["valor"], f.get("Prefijo", ""), "" if fin_txt in ("0", "") else fin_txt, en_copia]
            for c, v in enumerate(valores):
                cel = celda(v, mono=True, derecha=self.cols[c] in ("valor", "copia"))
                if fondo:
                    cel.setBackground(QColor(fondo))
                if fuera:
                    cel.setForeground(QColor(T()["bad"]))
                if rel or fondo == T()["warn_soft"]:
                    fnt = cel.font()
                    fnt.setBold(True)
                    cel.setFont(fnt)
                self.tv.setItem(r, c, cel)
        pintar(self.lbl, f"{self.base}.{self.tabla} · {len(visibles)} de {len(self.filas)} fila(s) · leido a las "
                         f"{datetime.now():%H:%M:%S}" + (f" · comparado con {self.copia}" if self.copia else ""))


class DialogoRestaurar(Dialogo):
    """Antes/ahora de los secuenciales que cambiaron.
    self.decision: 'restaurar' | 'después' (queda pendiente) | 'descartar' (no restaurar nunca)."""

    def __init__(self, padre, tabla_sec, copia, info, filas, intro="", aviso="", pregunta=False):
        super().__init__(padre, "Envío terminado: ¿qué hago con los secuenciales?" if pregunta else "Restaurar secuenciales",
                         (intro + "\n" if intro else "") + f"Tabla: {tabla_sec}\nCopia: {copia}\n"
                         f"Se devolvera '{info['valor']}' al valor de la copia solo en estas {len(filas)} fila(s):")
        self.resize(820, 460)
        self.pregunta = pregunta
        self.decision = "despues"
        if aviso:
            l = etiqueta("", ajustar=True)
            pintar(l, aviso, "bad")
            self.lay.addWidget(l)
        cols = ["llave"] + info["extras"] + ["antes", "ahora", "dif"]
        titulos = [info["llave"]] + info["extras"] + ["Copia (queda)", "Actual", "Diferencia"]
        tv = tabla(titulos, [110] * len(titulos))
        tv.setRowCount(len(filas))
        for r, f in enumerate(filas):
            try:
                dif = f"{int(f['ahora']) - int(f['antes']):+d}"
            except (TypeError, ValueError):
                dif = "?"
            for c, v in enumerate([f.get(x, "") for x in cols[:-1]] + [dif]):
                tv.setItem(r, c, celda(v, mono=True))
        self.lay.addWidget(tv, 1)
        self.bajan = [f for f in filas if _txt(f.get("ahora")).lstrip("-").isdigit() and _txt(f.get("antes")).isdigit()
                      and int(f["ahora"]) < int(f["antes"])]
        if pregunta:
            if self.bajan:
                l = etiqueta("", ajustar=True)
                pintar(l, f"Ojo: {len(self.bajan)} fila(s) quedarían MENOR que antes si las dejas así (asignaste números "
                          "viejos): la facturación normal repetiría números. Lo normal ahí es restaurar.", "bad")
                self.lay.addWidget(l)
            self.pie.addWidget(boton("Dejar con lo que sumó el API", "secundario", self._descartar))
            self.pie.addWidget(etiqueta("(la copia de respaldo se conserva en la BD)", "suave"))
            self.pie.addStretch(1)
            self.pie.addWidget(boton("Decidir después", "secundario", self.reject))
            b = boton("Restaurar como estaban antes", "primario", self._ok)
            b.setDefault(True)
            self.pie.addWidget(b)
            self.cerrar_pie()
            return
        self.pie.addWidget(boton("No restaurar...", "peligro", self._descartar))
        self.pie.addWidget(etiqueta("La copia se conserva en la BD.", "suave"))
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Después", "secundario", self.reject))
        b = boton(f"Restaurar {len(filas)} fila(s)", "primario", self._ok)
        b.setDefault(True)
        self.pie.addWidget(b)
        self.cerrar_pie()

    def _ok(self):
        self.decision = "restaurar"
        self.accept()

    def _descartar(self):
        if self.pregunta:
            titulo = "Dejar con lo que sumó el API"
            txt = ("Los secuenciales quedan con lo que sumó el API" + (f"; {len(self.bajan)} fila(s) quedan MENOR que "
                   "antes" if self.bajan else "") + ".\n\n¿Seguro?")
        else:
            titulo = "No restaurar"
            txt = ("Los secuenciales quedarán como los dejó el API (con el salto de numeración) y ya no se te "
                   "recordará esta copia.\n\n¿Seguro?")
        if preguntar(self, titulo, txt, alerta=True):
            self.decision = "descartar"
            self.accept()


# ======================================================================= dialogo conexion
class DialogoConexion(Dialogo):
    """Conectar a SQL Server, al estilo de SSMS. self.resultado = (conexión, bases)."""

    def __init__(self, padre, s: dict, prellenado: dict = None, aviso: str = ""):
        super().__init__(padre, "Conectar a SQL Server",
                         aviso or "No se encontró mySatcom.config. Usa 'Usar mySatcom.config...' para buscarlo en "
                                  "otra carpeta, o ingresa los datos de la instancia.")
        self.setMinimumWidth(560)
        self.s, self.resultado = s, None
        pre = prellenado or {}
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.cb_srv = combo(30, editable=True, valores=s["servidores_recientes"] or instancias_locales())
        self.cb_srv.setCurrentText(pre.get("servidor") or s["servidor"])
        self.btn_det = boton("Detectar", "secundario", self.detectar,
                             "Busca instancias en este equipo y en la red (SQL Browser)")
        self.cb_auth = combo(valores=AUTH_SQL)
        self.cb_auth.setCurrentText(AUTH_SQL[1] if pre.get("win_auth") else s["auth_sql"])
        self.cb_auth.currentTextChanged.connect(lambda _: self._toggle())
        self.e_usr = campo(pre.get("usuario") or s["usuario_sql"])
        self.e_pwd = campo(pre.get("clave", ""), clave=True)
        for r, (txt, w) in enumerate((("Servidor / instancia", self.cb_srv), ("Autenticación", self.cb_auth),
                                      ("Usuario", self.e_usr), ("Clave", self.e_pwd))):
            g.addWidget(etiqueta(txt), r, 0)
            g.addWidget(w, r, 1)
        g.addWidget(self.btn_det, 0, 2)
        self.lay.addLayout(g)
        self.lbl = etiqueta("", ajustar=True)
        pintar(self.lbl, "Ejemplos: localhost\\SQLEXPRESS  ·  SRV-HOTEL\\MICROS  ·  10.0.0.5,1433")
        self.lay.addWidget(self.lbl)
        self.pie.addWidget(boton("Usar mySatcom.config...", "secundario", self.desde_config))
        self.pie.addWidget(boton("Probar", "secundario", self.probar))
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        self.btn_ok = boton("Conectar", "primario", self.conectar)
        self.btn_ok.setDefault(True)
        self.pie.addWidget(self.btn_ok)
        self.cerrar_pie()
        self._toggle()
        (self.e_pwd if self.cb_srv.currentText() else self.cb_srv).setFocus()

    def _toggle(self):
        sql = self.cb_auth.currentText() != AUTH_SQL[1]
        self.e_usr.setEnabled(sql)
        self.e_pwd.setEnabled(sql)

    def detectar(self):
        self.btn_det.setEnabled(False)
        pintar(self.lbl, "Buscando instancias en este equipo y en la red (SQL Browser)...")

        def fin(res, err):
            self.btn_det.setEnabled(True)
            vistos = list(dict.fromkeys((res or []) + list(self.s["servidores_recientes"])))
            actual = self.cb_srv.currentText()
            self.cb_srv.clear()
            self.cb_srv.addItems(vistos)
            self.cb_srv.setCurrentText(actual or (res[0] if res else ""))
            if res:
                pintar(self.lbl, f"{len(res)} instancia(s) detectada(s). Despliega la lista.", "ok")
            else:
                pintar(self.lbl, "No se detectaron instancias (SQL Browser apagado o firewall). Escribela a mano.", "warn")
        correr_en_hilo(self, lambda: list(dict.fromkeys(instancias_locales() + instancias_red())), fin)

    def desde_config(self):
        ruta = elegir_config(self, self.s)
        if not ruta:
            return
        try:
            cfg = leer_mysatcom_config(ruta)
        except Exception as ex:
            pintar(self.lbl, f"No se pudo leer el archivo: {ex}", "bad")
            return
        c = cfg["conn"]
        if not c.get("servidor"):
            pintar(self.lbl, "El archivo no tiene una cadena de conexión valida.", "bad")
            return
        self.cb_srv.setCurrentText(c["servidor"])
        self.cb_auth.setCurrentText(AUTH_SQL[1] if c["win_auth"] else AUTH_SQL[0])
        self.e_usr.setText(c["usuario"])
        self.e_pwd.setText("" if cfg["encriptado"] else c["clave"])
        self._toggle()
        self.base_config = c.get("base", "")
        self.s["config_path"] = ruta
        guardar_settings(self.s)
        if cfg["encriptado"]:
            pintar(self.lbl, "Cadena encriptada en el config: escribe la clave a mano.", "warn")
            self.e_pwd.setFocus()
        else:
            pintar(self.lbl, f"Datos cargados de {ruta} [{cfg['key_usada']}]. Conectando...", "ok")
            self.conectar()

    def _datos(self):
        conn = {"servidor": self.cb_srv.currentText().strip(), "win_auth": self.cb_auth.currentText() == AUTH_SQL[1],
                "usuario": self.e_usr.text().strip(), "clave": self.e_pwd.text()}
        if not conn["servidor"]:
            pintar(self.lbl, "Escribe o detecta el servidor.", "bad")
            return None
        if not conn["win_auth"] and not conn["usuario"]:
            pintar(self.lbl, "Escribe el usuario SQL.", "bad")
            return None
        return conn

    def probar(self):
        conn = self._datos()
        if conn:
            ejecutar_prueba(self, "Prueba de conexión a SQL Server", lambda: probar_bd(conn))

    def conectar(self):
        conn = self._datos()
        if not conn:
            return
        self.btn_ok.setEnabled(False)
        pintar(self.lbl, f"Conectando a {conn['servidor']}...")

        def fin(bases, err):
            if not self.isVisible():
                return
            self.btn_ok.setEnabled(True)
            if err:
                pintar(self.lbl, mensaje_sql(err), "bad")
                return
            conn["base_config"] = getattr(self, "base_config", "")
            self.resultado = (conn, bases)
            self.accept()
        correr_en_hilo(self, lambda: listar_bases(conn), fin)


# ======================================================================= dialogos del API
class DialogoConsultaAPI(Dialogo):
    """Trae tramas del historial de mySatcom (consultaTramasFiltro) sin entrar a SQL."""

    def __init__(self, ventana):
        super().__init__(ventana, "Traer tramas desde el API",
                         "Busca en el historial de tramas de mySatcom y agrega las que elijas a la lista, para revisarlas "
                         "y reenviarlas como cualquier otra. Llena al menos un filtro y pulsa Buscar (Enter).", modal=False)
        self.v, self.items = ventana, []
        self.setMinimumSize(640, 480)
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        self.campos = {}
        for i, (tit, clave, ayuda) in enumerate(FILTROS_API):
            e = campo(ayuda=ayuda)
            e.setPlaceholderText(ayuda)
            e.returnPressed.connect(self.buscar)
            g.addWidget(etiqueta(tit), i, 0)
            g.addWidget(e, i, 1)
            self.campos[clave] = e
        self.lay.addLayout(g)
        self.lbl = etiqueta("", ajustar=True)
        self.lay.addWidget(self.lbl)
        self.tv = tabla(("Comprobante", "Bill", "Estado", "Fecha", "Emisor"), (190, 100, 130, 150))
        self.tv.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tv.doubleClicked.connect(lambda *_: self.agregar())
        self.lay.addWidget(self.tv, 1)
        self.lbl_url = etiqueta("", "suave", ajustar=True)
        self.lay.addWidget(self.lbl_url)
        self.b_agregar = boton("Agregar a la lista", "secundario", self.agregar,
                               "Agrega las filas seleccionadas (o todas si no seleccionas ninguna)")
        self.b_agregar.setEnabled(False)
        self.b_buscar = boton("Buscar", "primario", self.buscar)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cerrar", "plano", self.close))
        self.pie.addWidget(self.b_agregar)
        self.pie.addWidget(self.b_buscar)
        self.cerrar_pie()
        self.resize(820, 620)
        pintar(self.lbl_url, "Consulta: " + url_consulta_tramas(ventana.s.get("url_envio", "")) +
               "  (misma máquina y credenciales que el envío; se cambia en Configuración > API)")
        pintar(self.lbl, "Sin consultar todavía.")
        self.show()
        self.campos["bill_no"].setFocus()

    def buscar(self):
        filtros = {k: e.text().strip() for k, e in self.campos.items()}
        if not any(filtros.values()):
            pintar(self.lbl, "Llena al menos un filtro: traer todo el historial puede tardar mucho.", "warn")
            return
        cli = self.v._obtener_cliente()
        if not cli:
            pintar(self.lbl, "Sin credenciales del API: no se consultó.", "warn")
            return
        self.b_buscar.setEnabled(False)
        pintar(self.lbl, "Consultando el API...")

        def trabajo():
            url, (status, txt) = cli.consultar_tramas(filtros)
            regs = registros_de_respuesta(txt)
            items, sin_json = items_desde_api(regs)
            return url, status, txt, regs, items, sin_json

        def fin(res, err):
            self.b_buscar.setEnabled(True)
            if err:
                msg = str(err)
                if isinstance(err, urllib.error.HTTPError):
                    msg = {401: "401: usuario o clave del API no válidos.",
                           404: "404: este mySatcom no tiene consultaTramasFiltro (versión anterior) o la URL de envío "
                                "no es la de FLIP."}.get(err.code, f"HTTP {err.code}: {err.reason}")
                pintar(self.lbl, "No se pudo consultar. " + msg, "bad")
                return
            url, status, txt, regs, items, sin_json = res
            self.items = items
            self.tv.setRowCount(len(items))
            for r, it in enumerate(items):
                for c, k in enumerate(("numero_comprobante", "bill", "estado", "fecha_in", "id_emisor")):
                    self.tv.setItem(r, c, celda(it.get(k, ""), mono=k in ("numero_comprobante", "bill")))
            self.b_agregar.setEnabled(bool(items))
            if items:
                pintar(self.lbl, f"{len(items)} trama(s) encontradas" + (f" · {sin_json} sin JSON de Opera (no se pueden "
                       "reenviar)" if sin_json else "") + ". Selecciona las que quieras (o ninguna = todas) y pulsa "
                       "Agregar a la lista.", "ok")
            elif regs:
                pintar(self.lbl, f"El API devolvió {len(regs)} registro(s) pero ninguno trae el request_opera.", "warn")
            else:
                pintar(self.lbl, "Sin resultados para esos filtros. Respuesta: " + (txt[:160] or "(vacía)"), "warn")
        correr_en_hilo(self, trabajo, fin)

    def agregar(self):
        if not self.items:
            return
        filas = sorted({i.row() for i in self.tv.selectedIndexes()})
        elegidos = [self.items[r] for r in filas] if filas else list(self.items)
        self.v.agregar_items_externos(elegidos, "el API")
        pintar(self.lbl, f"{len(elegidos)} trama(s) agregadas a la lista. Puedes buscar otras o cerrar.", "ok")


class DialogoCredencialesAPI(Dialogo):
    """Pide usuario y clave del API. self.resultado = (usuario, clave, guardar) o None."""

    def __init__(self, padre, s: dict):
        super().__init__(padre, "Autenticarse en el API", f"{s['url_envio']}\nModo: {s['modo_auth']}")
        self.setMinimumWidth(480)
        self.resultado = None
        g = QGridLayout()
        self.e_usr = campo(usuario_api_guardado(s))   # cambio v2.9.2: va cifrado
        self.e_pwd = campo(clave=True)
        g.addWidget(etiqueta("Usuario API"), 0, 0)
        g.addWidget(self.e_usr, 0, 1)
        g.addWidget(etiqueta("Clave API"), 1, 0)
        g.addWidget(self.e_pwd, 1, 1)
        self.lay.addLayout(g)
        ver = QCheckBox("Mostrar clave")
        ver.toggled.connect(lambda v: self.e_pwd.setEchoMode(QLineEdit.EchoMode.Normal if v else QLineEdit.EchoMode.Password))
        self.guardar = QCheckBox("Guardar en este equipo (no volver a preguntar)")
        self.guardar.setChecked(True)
        self.lay.addWidget(ver)
        self.lay.addWidget(self.guardar)
        self.lbl = etiqueta()
        self.lay.addWidget(self.lbl)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        b = boton("Aceptar", "primario", self.aceptar)
        b.setDefault(True)
        self.pie.addWidget(b)
        self.cerrar_pie()
        self.e_usr.setFocus()

    def aceptar(self):
        if not self.e_usr.text().strip() or not self.e_pwd.text():
            pintar(self.lbl, "Escribe usuario y clave.", "bad")
            return
        self.resultado = (self.e_usr.text().strip(), self.e_pwd.text(), self.guardar.isChecked())
        self.accept()


class DialogoAPI(Dialogo):
    def __init__(self, padre, s: dict, cred_config=None):
        super().__init__(padre, "Endpoint de reproceso",
                         "Usuario y clave quedan guardados en este equipo (la clave cifrada). Solo se cambian desde aquí.")
        self.setMinimumWidth(720)
        self.s, self.guardado = s, False
        g = QGridLayout()
        g.setVerticalSpacing(8)
        self.e_url = campo(s["url_envio"])
        self.cb_modo = combo(valores=MODOS_AUTH)
        self.cb_modo.setCurrentText(s["modo_auth"])
        self.cb_modo.currentTextChanged.connect(lambda _: self._toggle())
        self.e_usr = campo(usuario_api_guardado(s))   # cambio v2.9.2: va cifrado
        self.e_pwd = campo(descifrar_clave(s.get("clave_api", "")), clave=True)
        self.ver = QCheckBox("Mostrar")
        self.ver.toggled.connect(lambda v: self.e_pwd.setEchoMode(QLineEdit.EchoMode.Normal if v else QLineEdit.EchoMode.Password))
        g.addWidget(etiqueta("URL de envío (POST)"), 0, 0)
        g.addWidget(self.e_url, 0, 1)
        g.addWidget(boton("URL por defecto", "plano", lambda: self.e_url.setText(URL_DEFAULT)), 0, 2)
        g.addWidget(etiqueta("Autenticación"), 1, 0)
        g.addWidget(self.cb_modo, 1, 1)
        g.addWidget(etiqueta("Usuario API"), 2, 0)
        g.addWidget(self.e_usr, 2, 1)
        g.addWidget(etiqueta("Clave API"), 3, 0)
        g.addWidget(self.e_pwd, 3, 1)
        g.addWidget(self.ver, 3, 2)
        self.lay.addLayout(g)
        # nuevo v2.8: llenar desde el mySatcom.config (UsuarioAPI = usuario&NEMONICO, tipo 5 'Servicios' en 6.5.3, ofuscado)
        self.lbl_cfg = etiqueta("", ajustar=True)
        b_cfg = boton("Tomar del mySatcom.config", "plano", self.tomar_config)
        b_cfg.setEnabled(bool(s.get("config_path")))
        b_cfg.setToolTip(s.get("config_path") or "Carga primero un mySatcom.config (Archivo → Cargar mySatcom.config…)")
        self.lay.addLayout(fila(b_cfg, self.lbl_cfg, estirar=self.lbl_cfg))
        if cred_config and not s.get("usuario_api") and not s.get("clave_api"):
            self.e_usr.setText(cred_config[0])
            self.e_pwd.setText(cred_config[1])
            pintar(self.lbl_cfg, f"Llenado con el usuario del {cred_config[2]}. Dale Guardar para dejarlo fijo.", "ok")

        self.lay.addSpacing(6)
        self.lay.addWidget(seccion("Login para obtener el token (solo Bearer)"))
        self.f_bearer = QWidget()
        gb = QGridLayout(self.f_bearer)
        gb.setContentsMargins(0, 0, 0, 0)
        self.e_login = campo(s["url_login"])
        self.e_plantilla = campo(s["plantilla_login"], ayuda="Usa {usuario} y {clave}. JSON o usuario={usuario}&clave={clave}")
        self.e_token = campo(s["campo_token"], 200, "Ruta en la respuesta, ej: token, access_token, data.token")
        for r, (txt, w) in enumerate((("URL de login", self.e_login), ("Body del login", self.e_plantilla),
                                      ("Campo del token", self.e_token))):
            gb.addWidget(etiqueta(txt), r, 0)
            gb.addWidget(w, r, 1)
        self.lay.addWidget(self.f_bearer)

        self.lay.addSpacing(6)
        self.e_pausa = campo(s["pausa_ms"], 70)
        self.ssl = QCheckBox("Ignorar certificado SSL")
        self.ssl.setChecked(bool(s["ignorar_ssl"]))
        self.log = QCheckBox("Guardar request/response de cada envío")
        self.log.setChecked(bool(s["guardar_log"]))
        self.lay.addLayout(fila(etiqueta("Pausa entre envios (ms)"), self.e_pausa, None))
        self.ofus = QCheckBox("Mandar usuario y clave ofuscados (FLIP)")      # nuevo v2.9
        self.ofus.setChecked(bool(s.get("ofuscar_api", True)))
        self.ofus.setToolTip("FLIP valida el Basic con UsuarioAPI / ClaveAPI ofuscados, como en el mySatcom.config.\n"
                             "Puedes escribirlos en claro (usuario&NEMONICO): se ofuscan al enviar.")
        self.lay.addLayout(fila(self.ssl, 16, self.log, 16, self.ofus, None))

        self.pie.addWidget(boton("Probar conexión", "secundario", self.probar))
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        b = boton("Guardar", "primario", self.guardar)
        b.setDefault(True)
        self.pie.addWidget(b)
        self.cerrar_pie()
        self._toggle()

    def tomar_config(self):                            # nuevo v2.8
        ruta = self.s.get("config_path", "")
        try:
            api = leer_mysatcom_config(ruta)["api"]
        except Exception as ex:
            pintar(self.lbl_cfg, f"No se pudo leer {ruta}: {ex}", "bad")
            return
        cambios = []
        if api.get("usuario") and api.get("clave"):
            self.e_usr.setText(api["usuario"])
            self.e_pwd.setText(api["clave"])
            cambios.append(f"usuario {api['usuario']}")
            if self.cb_modo.currentText() in (MODOS_AUTH[0], MODOS_AUTH[3]):
                self.cb_modo.setCurrentText(MODOS_AUTH[1])   # FLIP usa Basic con UsuarioAPI / ClaveAPI
                cambios.append("Basic Auth")
        if api.get("url"):
            nueva = url_api_desde_config(api["url"], self.e_url.text().strip())
            if nueva != self.e_url.text().strip():
                self.e_url.setText(nueva)
                cambios.append(f"URL {urllib.parse.urlsplit(nueva).netloc}")
        if cambios:
            pintar(self.lbl_cfg, "Tomado de " + os.path.basename(ruta) + ": " + ", ".join(cambios)
                   + ". Prueba la conexión y dale Guardar.", "ok")
        else:
            pintar(self.lbl_cfg, "El config no trae UsuarioAPI / ClaveAPI ni ApiUrl.", "warn")

    def _toggle(self):
        self.f_bearer.setEnabled(self.cb_modo.currentText() == MODOS_AUTH[0])
        con_clave = self.cb_modo.currentText() != MODOS_AUTH[3]
        for w in (self.e_usr, self.e_pwd, self.ver):
            w.setEnabled(con_clave)

    def _valores(self) -> dict:
        tmp = dict(self.s)
        tmp.update(url_envio=self.e_url.text().strip(), modo_auth=self.cb_modo.currentText(),
                   url_login=self.e_login.text().strip(), plantilla_login=self.e_plantilla.text(),
                   campo_token=self.e_token.text().strip(), pausa_ms=self.e_pausa.text().strip(),
                   ignorar_ssl=self.ssl.isChecked(), guardar_log=self.log.isChecked(),
                   ofuscar_api=self.ofus.isChecked())
        return tmp

    def probar(self):
        tmp = self._valores()
        cli = None
        if tmp["modo_auth"] != MODOS_AUTH[3]:
            usr, pwd = self.e_usr.text().strip(), self.e_pwd.text()
            if not usr or not pwd:
                advertir(self, "Credenciales", "Escribe Usuario API y Clave API para probar.")
                return
            cli = ClienteAPI(tmp, usr, pwd)
        ejecutar_prueba(self, "Prueba de conexión al API", lambda: probar_api(tmp, cli))

    def guardar(self):
        if not self.e_url.text().strip().lower().startswith(("http://", "https://")):
            advertir(self, "URL", "La URL de envío debe empezar por http:// o https://")
            return
        if self.cb_modo.currentText() != MODOS_AUTH[3] and (not self.e_usr.text().strip() or not self.e_pwd.text()):
            if not preguntar(self, "Credenciales", "Falta usuario o clave del API.\n¿Guardar igual? (se pediran al enviar)"):
                return
        self.s.update(self._valores())
        self.s["usuario_api"] = cifrar_clave(self.e_usr.text().strip())   # cambio v2.9.2: cifrado (DPAPI)
        self.s["clave_api"] = cifrar_clave(self.e_pwd.text())
        self.guardado = True
        self.accept()

# ======================================================================= dialogo kit remoto
class DialogoKitRemoto(Dialogo):
    """Arma los scripts para reprocesar en un servidor remoto sin pasar archivos (BeyondTrust / Zoho / AnyDesk)."""
    BLOQUES = (("teclado", "0 · Teclado",
                "Pegalo primero en PowerShell (o el SELECT en SSMS). Si los simbolos salen iguales, el teclado "
                "remoto no los cambia y puedes seguir."),
               ("sql_antes", "1 · SQL antes",
                "En SSMS del servidor: revisa el estado de los comprobantes y saca la copia de los secuenciales."),
               ("powershell", "2 · PowerShell",
                "En PowerShell ISE del servidor (o Bloc de notas y luego pegar en PowerShell). Pide las claves "
                "en una ventana de Windows; ninguna va en el texto. Toma captura del resultado."),
               ("sql_despues", "3 · SQL después",
                "En SSMS, al terminar: compara con la copia y, si cuadra, devuelve los secuenciales."))

    def __init__(self, ventana):
        super().__init__(ventana, "Kit remoto",
                         "Para servidores donde no puedes pasar archivos: arma aquí los scripts, mándalos con el "
                         "portapapeles de BeyondTrust (Send clipboard), Zoho Assist (Send Clipboard Keystrokes) o "
                         "AnyDesk, y trae el resultado en una captura.", modal=False)
        self.v = ventana
        self.resize(1360, 860)
        s = ventana.s
        k = dict(KIT_DEFECTO, **(s.get("kit") or {}))
        conn = ventana.conn or {}
        info_sec = ventana.sec_info or {}

        cuerpo = QHBoxLayout()
        cuerpo.setSpacing(16)
        self.lay.addLayout(cuerpo, 1)
        form = QWidget()
        form.setFixedWidth(430)
        f = QVBoxLayout(form)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(6)
        cuerpo.addWidget(form)

        def rejilla(*filas):
            g = QGridLayout()
            g.setHorizontalSpacing(8)
            g.setVerticalSpacing(6)
            for r, (txt, w) in enumerate(filas):
                g.addWidget(etiqueta(txt), r, 0)
                g.addWidget(w, r, 1)
            g.setColumnStretch(1, 1)
            return g

        f.addWidget(seccion("Base de tramas (en el servidor)"))
        self.e_srv = campo(conn.get("servidor") or k["servidor"] or s["servidor"])
        self.e_srv.setPlaceholderText(r".\MYSATCOM  o  SRV-HOTEL\MICROS")
        self.cb_auth = combo(valores=["Windows", "Usuario SQL"])
        win = conn.get("win_auth") if conn else k["win_auth"]
        self.cb_auth.setCurrentIndex(0 if win else 1)
        self.e_base = campo(ventana.cb_db.currentText() or k["base"] or s["base"])
        self.e_tabla = campo(ventana.cb_tabla.currentText() or k["tabla"] or s["tabla"])
        self.e_col = campo(ventana.cb_col.currentText() or k["col_trama"])
        f.addLayout(rejilla(("Servidor", self.e_srv), ("Autenticación", self.cb_auth), ("Base", self.e_base),
                            ("Tabla", self.e_tabla), ("Columna trama", self.e_col)))

        f.addSpacing(4)
        f.addWidget(seccion("Comprobantes a reprocesar"))
        self.cb_campo = combo(valores=[n for _, n in KIT_CAMPOS])
        self.cb_campo.setCurrentIndex(next((i for i, (c, _) in enumerate(KIT_CAMPOS) if c == k["campo"]), 0))
        self.txt_valores = editor(alto=110)
        self.txt_valores.setPlaceholderText("Uno por línea o separados por coma")
        marcados = [it for it in ventana._items_marcados() if it.get("fuente") == "BD"]
        if marcados:
            self.cb_campo.setCurrentIndex(0)
            self.txt_valores.setPlainText("\n".join(it["id"] for it in marcados))
        else:
            self.txt_valores.setPlainText("\n".join(k.get("valores", [])))
        self.chk_pend = QCheckBox("Solo los que no tienen estado (evita duplicar facturas)")
        self.chk_pend.setChecked(bool(k["solo_pendientes"]))
        f.addLayout(rejilla(("Buscar por", self.cb_campo)))
        f.addWidget(self.txt_valores)
        f.addWidget(self.chk_pend)
        self.lbl_marcados = etiqueta("", "suave", ajustar=True)
        log_marcados = sum(1 for it in ventana._items_marcados() if it.get("fuente") == "LOG")
        if marcados or log_marcados:
            pintar(self.lbl_marcados, f"Se tomaron los {len(marcados)} marcados de la BD."
                   + (f" {log_marcados} marcados del LOG no van: el kit lee las tramas de la BD del servidor."
                      if log_marcados else ""), "warn" if log_marcados else "muted")
        f.addWidget(self.lbl_marcados)

        f.addSpacing(4)
        f.addWidget(seccion("API (en el servidor)"))
        self.e_url = campo(s["url_envio"])
        self.cb_modo = combo(valores=MODOS_AUTH)
        self.cb_modo.setCurrentText(s["modo_auth"])
        self.e_pausa = campo(s["pausa_ms"], 80)
        f.addLayout(rejilla(("URL", self.e_url), ("Autenticación", self.cb_modo), ("Pausa (ms)", self.e_pausa)))

        f.addSpacing(4)
        f.addWidget(seccion("Secuenciales"))
        self.chk_sec = QCheckBox("Proteger (copia antes y restauración después)")
        self.chk_sec.setChecked(bool(k["proteger"]))
        self.e_sbase = campo(info_sec.get("base") or k["sec_base"])
        self.e_stabla = campo(info_sec.get("tabla") or k["sec_tabla"])
        self.e_sllave = campo(info_sec.get("llave") or k["sec_llave"])
        self.e_svalor = campo(info_sec.get("valor") or k["sec_valor"])
        f.addWidget(self.chk_sec)
        f.addLayout(rejilla(("Base", self.e_sbase), ("Tabla", self.e_stabla), ("Llave", self.e_sllave),
                            ("Secuencial", self.e_svalor)))
        f.addStretch(1)

        der = QVBoxLayout()
        der.setSpacing(8)
        cuerpo.addLayout(der, 1)
        self.lbl_estado = etiqueta("", ajustar=True)
        der.addWidget(self.lbl_estado)
        self.tabs = QTabWidget()
        self.editores, self.pies = {}, {}
        for clave, titulo, ayuda in self.BLOQUES:
            p = QWidget()
            vl = QVBoxLayout(p)
            vl.setContentsMargins(12, 12, 12, 12)
            vl.addWidget(etiqueta(ayuda, "suave", ajustar=True))
            ed = editor(solo_lectura=True)
            ed.setFont(fuente_mono(14))
            ed.setStyleSheet("font-size: 14px;")
            vl.addWidget(ed, 1)
            pie = etiqueta("", "suave")
            vl.addLayout(fila(pie, None, boton("Copiar", "primario", lambda c=clave: self.copiar(c))))
            self.editores[clave], self.pies[clave] = ed, pie
            self.tabs.addTab(p, titulo)
        der.addWidget(self.tabs, 1)

        self.pie.addWidget(etiqueta("Luego pasame la captura del resultado y armo la nota del ticket.", "suave"))
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cerrar", "secundario", self.close))
        self.cerrar_pie()

        for w in (self.e_srv, self.e_base, self.e_tabla, self.e_col, self.e_url, self.e_pausa,
                  self.e_sbase, self.e_stabla, self.e_sllave, self.e_svalor):
            w.textChanged.connect(self.generar)
        for cb in (self.cb_auth, self.cb_campo, self.cb_modo):
            cb.currentIndexChanged.connect(self.generar)
        for chk in (self.chk_pend, self.chk_sec):
            chk.toggled.connect(self.generar)
        self.chk_sec.toggled.connect(lambda v: [w.setEnabled(v) for w in (self.e_sbase, self.e_stabla, self.e_sllave, self.e_svalor)])
        self.txt_valores.textChanged.connect(self.generar)
        self.generar()
        self.show()
        if ST:
            ST.pulir(self, tema=ventana.tema)

    def datos(self) -> dict:
        s = self.v.s
        cols = self.v.columnas if self.v._columnas_de == (self.e_base.text().strip(), self.e_tabla.text().strip()) else []
        return {"servidor": self.e_srv.text().strip(), "win_auth": self.cb_auth.currentIndex() == 0,
                "base": self.e_base.text().strip(), "tabla": self.e_tabla.text().strip(),
                "col_trama": self.e_col.text().strip(), "campo": KIT_CAMPOS[self.cb_campo.currentIndex()][0],
                "valores": _lista(self.txt_valores.toPlainText()), "solo_pendientes": self.chk_pend.isChecked(),
                "url": self.e_url.text().strip(), "modo_auth": self.cb_modo.currentText(),
                "url_login": s["url_login"], "plantilla_login": s["plantilla_login"], "campo_token": s["campo_token"],
                "pausa_ms": self.e_pausa.text().strip(), "ignorar_ssl": s["ignorar_ssl"],
                "proteger": self.chk_sec.isChecked(), "sec_base": self.e_sbase.text().strip(),
                "sec_tabla": self.e_stabla.text().strip(), "sec_llave": self.e_sllave.text().strip(),
                "sec_valor": self.e_svalor.text().strip(), "cols": cols}

    def generar(self, *_):
        k = self.datos()
        guardar = {c: k[c] for c in KIT_DEFECTO}
        guardar["valores"] = k["valores"][:MAX_KIT]
        self.v.s["kit"] = guardar
        try:
            r = kit_remoto(k)
        except ValueError as ex:
            pintar(self.lbl_estado, str(ex), "warn")
            for clave, ed in self.editores.items():
                ed.setPlainText("")
                self.pies[clave].setText("")
            return
        self.resultado = r
        for clave, ed in self.editores.items():
            ed.setPlainText(r[clave])
            lineas = r[clave].count("\n") + 1
            self.pies[clave].setText(f"{lineas} lineas · {len(r[clave])} caracteres")
        n = len(k["valores"])
        txt = (f"{n} comprobante(s) por {self.cb_campo.currentText().lower()}"
               + (f" · copia de secuenciales: {r['copia']}" if r["copia"] else " · sin proteger secuenciales"))
        if r["avisos"]:
            pintar(self.lbl_estado, txt + "\n" + "\n".join(r["avisos"]), "warn")
        else:
            pintar(self.lbl_estado, txt, "ok")

    def copiar(self, clave):
        texto = self.editores[clave].toPlainText()
        if not texto:
            return
        QApplication.clipboard().setText(texto)
        guardar_settings(self.v.s)
        nombre = dict((c, t) for c, t, _ in self.BLOQUES)[clave]
        self.v._avisar(f"{nombre} copiado: mandalo con el portapapeles de la sesion remota")
        self.v._status(f"{nombre} copiado al portapapeles ({len(texto)} caracteres)", "ok")

    def closeEvent(self, e):
        guardar_settings(self.v.s)
        super().closeEvent(e)

# ======================================================================= editor de JSON (colores y numeros de linea)
class _ResaltaJSON(QSyntaxHighlighter):
    """Colores del JSON con los tokens del tema: clave, "texto", número, true/false/null, llaves."""

    def __init__(self, doc):
        super().__init__(doc)
        self.recolorear()

    def recolorear(self):
        t = T()
        oscuro = QColor(t["canvas"]).lightness() < 128
        pal = {"clave": t["accent_hover"], "texto": "#F0A878" if oscuro else "#A0361A", "numero": t["ok"],
               "literal": t["warn"], "llave": t["muted"]}
        self.fmt = {}
        for k, c in pal.items():
            f = QTextCharFormat()
            f.setForeground(QColor(c))
            if k in ("literal", "llave"):
                f.setFontWeight(QFont.Weight.Bold)
            self.fmt[k] = f
        self.rehighlight()

    def highlightBlock(self, txt):
        if self.document().characterCount() > 3_000_000:   # textos gigantes: sin color para no congelar
            return
        for m in JSON_TOKEN_RE.finditer(txt):
            if m.group(1):
                k, a, b = ("clave" if m.group(2) else "texto"), m.start(1), m.end(1)
            elif m.group(3):
                k, a, b = "numero", m.start(3), m.end(3)
            elif m.group(4):
                k, a, b = "literal", m.start(4), m.end(4)
            else:
                k, a, b = "llave", m.start(5), m.end(5)
            self.setFormat(a, b - a, self.fmt[k])


class _Margen(QWidget):
    def __init__(self, ed):
        super().__init__(ed)
        self.ed = ed

    def sizeHint(self):
        return QSize(self.ed.ancho_margen(), 0)

    def paintEvent(self, e):
        self.ed.pintar_margen(e)


class EditorJSON(QPlainTextEdit):
    """Editor de JSON con colores, números de línea, línea del error marcada y coincidencias resaltadas."""

    def __init__(self, solo_lectura=False, grande=False):
        super().__init__(objectName="editorGrande" if grande else "")
        self.setReadOnly(solo_lectura)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.margen = _Margen(self)
        self.blockCountChanged.connect(self._ancho)
        self.updateRequest.connect(self._mover_margen)
        self._ancho()
        self.resaltador = _ResaltaJSON(self.document())
        self._sel_error, self._sel_hits = [], []

    # ---- numeros de linea
    def ancho_margen(self):
        return 16 + self.fontMetrics().horizontalAdvance("9") * max(3, len(str(max(1, self.blockCount()))))

    def _ancho(self, *_):
        self.setViewportMargins(self.ancho_margen(), 0, 0, 0)

    def _mover_margen(self, rect, dy):
        if dy:
            self.margen.scroll(0, dy)
        else:
            self.margen.update(0, rect.y(), self.margen.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._ancho()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cr = self.contentsRect()
        self.margen.setGeometry(QRect(cr.left(), cr.top(), self.ancho_margen(), cr.height()))

    def pintar_margen(self, e):
        p = QPainter(self.margen)
        t = T()
        p.fillRect(e.rect(), QColor(t["surface2"]))
        p.setPen(QColor(t["ayuda"]))
        p.setFont(self.font())
        b = self.firstVisibleBlock()
        n = b.blockNumber()
        top = round(self.blockBoundingGeometry(b).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(b).height())
        alto = self.fontMetrics().height()
        while b.isValid() and top <= e.rect().bottom():
            if b.isVisible() and bottom >= e.rect().top():
                p.drawText(0, top, self.margen.width() - 7, alto, Qt.AlignmentFlag.AlignRight, str(n + 1))
            b = b.next()
            top, n = bottom, n + 1
            bottom = top + round(self.blockBoundingRect(b).height())
        p.end()

    # ---- marcas
    def _aplicar_marcas(self):
        self.setExtraSelections(self._sel_error + self._sel_hits)

    def marcar_error(self, linea=None):
        self._sel_error = []
        if linea:
            b = self.document().findBlockByNumber(linea - 1)
            if b.isValid():
                fmt = QTextCharFormat()
                fmt.setBackground(QColor(T()["bad_soft"]))
                fmt.setProperty(QTextFormat.Property.FullWidthSelection, True)
                s = QTextEdit.ExtraSelection()
                s.cursor, s.format = QTextCursor(b), fmt
                self._sel_error = [s]
        self._aplicar_marcas()

    def marcar_hits(self, q):
        self._sel_hits = []
        if q:
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(T()["warn"]))
            fmt.setForeground(QColor(T()["canvas"]))
            cur = self.document().find(q)
            while not cur.isNull() and len(self._sel_hits) < 5000:
                s = QTextEdit.ExtraSelection()
                s.cursor, s.format = cur, fmt
                self._sel_hits.append(s)
                cur = self.document().find(q, cur)
        self._aplicar_marcas()
        return len(self._sel_hits)

    def ir_a(self, linea, col=1):
        b = self.document().findBlockByNumber(max(linea - 1, 0))
        cur = QTextCursor(b)
        cur.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.MoveAnchor,
                         max(0, min(col - 1, b.length() - 1)))
        self.setTextCursor(cur)
        self.centerCursor()

    def recolorear(self):
        self.resaltador.recolorear()
        self.margen.update()
        if self._sel_error:
            self.marcar_error(self._sel_error[0].cursor.blockNumber() + 1)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Tab and not self.isReadOnly():
            self.insertPlainText("  ")
            return
        super().keyPressEvent(e)


# ======================================================================= trama generada / pegar tramas
class DialogoTramaGenerada(Dialogo):
    """Muestra la trama Base64 generada desde el JSON del editor (y la deja copiada)."""

    def __init__(self, padre, app, trama, nombre=""):
        super().__init__(padre, "Trama ofuscada", f"Trama Base64 de {nombre} · {len(trama)} caracteres · "
                                                  "ya quedo copiada en el portapapeles", modal=False)
        self.resize(760, 420)
        self.app, self.trama = app, trama
        t = editor(solo_lectura=True, ajustar=True)
        t.setPlainText(trama)
        self.lay.addWidget(t, 1)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Copiar otra vez", "secundario", self._copiar))
        self.pie.addWidget(boton("Cerrar", "primario", self.close))
        self.cerrar_pie()
        self._copiar()
        self.show()

    def _copiar(self):
        QApplication.clipboard().setText(self.trama)
        self.app._status(f"Trama copiada al portapapeles ({len(self.trama)} caracteres)", "ok")
        self.app._avisar("Trama copiada al portapapeles")


class DialogoTramas(Dialogo):
    """Pegar una o varias tramas (o JSON): se desofuscan, se revisan y se cargan como MANUAL o se abren en el editor."""

    def __init__(self, padre, app, texto=""):
        super().__init__(padre, "Desofuscar tramas", "Pega una o varias tramas Base64 (o JSON), separadas por salto "
                                                     "de línea, espacio o coma. También sirve copiar líneas completas "
                                                     "del log.", modal=False)
        self.resize(1080, 720)
        self.app, self.payloads = app, []
        self.lay.addWidget(seccion("1 · Pegar"))
        self.txt = editor(ajustar=True, alto=130)
        self.lay.addWidget(self.txt)
        self.lay.addLayout(fila(boton("Pegar del portapapeles", "secundario", self._pegar),
                                boton("Abrir archivo...", "secundario", self._abrir),
                                boton("Limpiar", "plano", self._limpiar), None,
                                boton("Desofuscar  (Ctrl+Enter)", "primario", self.desofuscar,
                                      "Convierte las tramas en JSON y las lista abajo")))
        self.lay.addWidget(seccion("2 · Revisar"))
        self.lbl = etiqueta("", ajustar=True)
        pintar(self.lbl, "Todavia no hay nada desofuscado.")
        self.lay.addWidget(self.lbl)
        part = QSplitter(Qt.Orientation.Horizontal)
        part.setHandleWidth(10)
        self.tv = tabla(("#", "Folio", "Bill", "Tipo", "Total", "Cliente"), (40, 96, 84, 80, 90))
        self.tv.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tv.itemSelectionChanged.connect(self._ver)
        self.tv.cellDoubleClicked.connect(lambda *_: self.abrir_en_editor())
        part.addWidget(self.tv)
        self.ver = EditorJSON(solo_lectura=True)
        part.addWidget(self.ver)
        part.setSizes([440, 600])
        self.lay.addWidget(part, 1)
        self.lay.addWidget(etiqueta("Los comprobantes cargados entran a la lista como MANUAL (sin marcar). "
                                    "Nada se envía solo.", "suave"))
        self.btn_editor = boton("Abrir el seleccionado en el editor", "secundario", self.abrir_en_editor,
                                "Lo abre en 'Editar JSON' sin agregarlo; al Guardar entra a la lista como MANUAL")
        self.btn_cargar = boton("Cargar a la lista", "primario", self.cargar,
                                "Agrega todos los JSON de arriba a la lista como MANUAL y los compara con la BD")
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cerrar", "secundario", self.close))
        self.pie.addWidget(self.btn_editor)
        self.pie.addWidget(self.btn_cargar)
        self.cerrar_pie()
        QShortcut(QKeySequence("Ctrl+Return"), self.txt, self.desofuscar, context=Qt.ShortcutContext.WidgetShortcut)
        self._botones()
        if texto:
            self.txt.setPlainText(texto)
            self.desofuscar()
        self.show()
        self.txt.setFocus()

    def _botones(self):
        n = len(self.payloads)
        self.btn_cargar.setText(f"Cargar a la lista ({n})" if n else "Cargar a la lista")
        self.btn_cargar.setEnabled(bool(n))
        self.btn_editor.setEnabled(bool(n))

    def _pegar(self):
        t = QApplication.clipboard().text().strip()
        if t:
            actual = self.txt.toPlainText().strip()
            self.txt.setPlainText((actual + "\n" if actual else "") + t)
            self.desofuscar()

    def _abrir(self):
        ruta, _ = QFileDialog.getOpenFileName(self, "Archivo con tramas o JSON", self.app._inicial_json(),
                                              "Texto / JSON (*.txt *.json *.log);;Todos (*)")
        if ruta:
            self.txt.setPlainText("".join(_leer_texto_log(ruta)))
            self.desofuscar()

    def _limpiar(self):
        self.txt.clear()
        self.payloads = []
        self.tv.setRowCount(0)
        self.ver.clear()
        pintar(self.lbl, "Todavia no hay nada desofuscado.")
        self._botones()

    def desofuscar(self):
        texto = self.txt.toPlainText().strip()
        if not texto:
            pintar(self.lbl, "Pega primero una o varias tramas.", "warn")
            return
        self.payloads, errores = payloads_de_texto(texto)
        self.tv.setRowCount(len(self.payloads))
        for r, p in enumerate(self.payloads):
            d = datos_payload(p)
            for c, v in enumerate((r + 1, d["folio"], d["bill"], d["tipo"], d["total"], d["cliente"])):
                self.tv.setItem(r, c, celda(v, mono=c in (1, 2, 4), derecha=c == 4))
        if self.payloads:
            txt = f"{len(self.payloads)} JSON listo(s) para cargar"
            if errores:
                txt += f" · {len(errores)} no se pudieron leer: " + " | ".join(errores[:2])
            pintar(self.lbl, txt, "warn" if errores else "ok")
            self.tv.selectRow(0)
        else:
            pintar(self.lbl, ("No se pudo desofuscar: " + " | ".join(errores[:3])) if errores else
                   "No se encontró ninguna trama ni JSON con DocumentInfo.", "bad")
            self.ver.clear()
        self._botones()

    def _sel(self):
        filas = sorted({i.row() for i in self.tv.selectedIndexes()})
        if filas:
            return self.payloads[filas[0]]
        return self.payloads[0] if self.payloads else None

    def _ver(self):
        p = self._sel()
        self.ver.setPlainText(json.dumps(p, indent=2, ensure_ascii=False) if p is not None else "")

    def cargar(self):
        if self.payloads:
            self.app.cargar_payloads_manuales(list(self.payloads), "trama pegada")
            self.close()

    def abrir_en_editor(self):
        p = self._sel()
        if p is None:
            return
        app = self.app
        if app._edicion_sucia() and not preguntar(self, "Abrir en el editor",
                                                  "El editor tiene cambios sin guardar. ¿Reemplazarlos?"):
            return
        self.close()
        app._mostrar(codificar(json.dumps(p, ensure_ascii=False, separators=(",", ":"))))
        app.nb.setCurrentIndex(1)
        if app._ed_win is not None:
            app._ed_win.raise_()
            app._ed_win.activateWindow()


class DialogoEspera(Dialogo):
    """'Leyendo...' mientras corre un trabajo en un hilo (no se puede cerrar a mano)."""

    def __init__(self, padre, titulo):
        super().__init__(padre, titulo, f"{titulo}...")
        self.setMinimumWidth(420)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        pb = QProgressBar()
        pb.setRange(0, 0)
        self.lay.addWidget(pb)
        self.listo = False

    def terminar(self):
        self.listo = True
        self.accept()

    def reject(self):
        if self.listo:
            super().reject()


# ======================================================================= asignar secuenciales a mano
class DialogoEditarJSON(Dialogo):
    """Editar el JSON de UN comprobante desde el resumen: colores, validar, formatear, volver al original y guardar.
    Usa la misma lógica que la pestaña 'Editar JSON'. self.guardado = True si se guardó."""

    def __init__(self, padre, app, it):
        super().__init__(padre, f"Editar JSON · {app._nombre_item(it)}")
        self.app, self.it, self.guardado = app, it, False
        p = QApplication.primaryScreen()
        libre = p.availableGeometry() if p else None
        self.resize(min(1100, libre.width() - 60) if libre else 1000, min(720, libre.height() - 60) if libre else 680)
        self.setMinimumSize(640, 420)
        self.lbl = etiqueta("", "suave")
        self.btn_orig = boton("Volver al original", "plano", self.original,
                              "Carga el JSON como venía antes de cualquier edición")
        self.btn_orig.setEnabled(bool(it.get("trama_original")))
        self.lay.addWidget(flujo(boton("Validar", "plano", self.validar, "Revisa el JSON (te dice línea y columna del "
                                                                         "error)"),
                                 boton("Formatear", "plano", self.formatear, "Ordena la indentación (Ctrl+Shift+F)"),
                                 self.btn_orig, 10, self.lbl, h=6))
        self.t = EditorJSON()
        self.inicial = json.dumps(json.loads(decodificar(it["trama"])["raw_texto"]), indent=2, ensure_ascii=False)
        self.t.setPlainText(self.inicial)
        self.t.textChanged.connect(self._cambio)
        self.lay.addWidget(self.t, 1)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        b = boton("Guardar (Ctrl+S)", "primario", self.guardar, "El comprobante se envía con este JSON")
        self.pie.addWidget(b)
        self.cerrar_pie()
        QShortcut(QKeySequence("Ctrl+S"), self, self.guardar)
        QShortcut(QKeySequence("Ctrl+Shift+F"), self, self.formatear)
        self._cambio()
        self.t.setFocus()

    def _texto(self):
        return self.t.toPlainText()

    def _cambio(self):
        sucio = self._texto() != self.inicial
        pintar(self.lbl, "Sin guardar (Ctrl+S)" if sucio else ("Editado: se envía esta versión"
                                                                if self.it.get("editado") else "Sin cambios"),
               "warn" if sucio else "muted")

    def _parsear(self):
        try:
            obj = json.loads(self._texto())
        except json.JSONDecodeError as ex:
            self.t.marcar_error(ex.lineno)
            self.t.ir_a(ex.lineno, ex.colno)
            error(self, "JSON con errores", f"Línea {ex.lineno}, columna {ex.colno}: {ex.msg}")
            return None
        self.t.marcar_error(None)
        return obj

    def _poner(self, obj):
        self.t.setPlainText(json.dumps(obj, indent=2, ensure_ascii=False))

    def validar(self):
        if self._parsear() is not None:
            info(self, "JSON", "El JSON está bien escrito.")

    def formatear(self):
        obj = self._parsear()
        if obj is not None:
            self._poner(obj)

    def original(self):
        if self.it.get("trama_original"):
            self._poner(json.loads(decodificar(self.it["trama_original"])["raw_texto"]))

    def guardar(self):
        obj = self._parsear()
        if obj is None:
            return
        if not isinstance(obj, dict) or "DocumentInfo" not in obj:
            if not preguntar(self, "Guardar", "El JSON no trae 'DocumentInfo' en la raíz y el API probablemente lo "
                             "rechace.\n¿Guardar igual?", alerta=True):
                return
        it = self.it
        if it.get("trama_original") and json.dumps(obj, sort_keys=True) == json.dumps(
                json.loads(decodificar(it["trama_original"])["raw_texto"]), sort_keys=True):
            it["trama"] = it["trama_original"]            # volvió exactamente al original
            it.pop("trama_original", None)
            it.pop("folio_editado", None)
            it["editado"] = False
            it.update(datos_payload(obj))
            it["fuente_vis"] = it["fuente"]
            cambio_folio = True
        else:
            cambio_folio = self.app.aplicar_json_a_item(it, obj)
        self.guardado = True
        self.app._refrescar_tree()
        if cambio_folio:
            self.app.revalidar_item(it)
        self.accept()

    def reject(self):
        if self._texto() != self.inicial and not preguntar(self, "Cambios sin guardar",
                                                           "Hay cambios sin guardar. ¿Cerrar y descartarlos?",
                                                           alerta=True):
            return
        super().reject()


def _di_de_item(it) -> dict:
    """DocumentInfo del JSON de un comprobante (vacío si no se puede leer)."""
    try:
        return json.loads(decodificar(it["trama"])["raw_texto"]).get("DocumentInfo") or {}
    except Exception:
        return {}


class DialogoResumenEnvio(Dialogo):
    """Último paso, en cualquier forma de envío: resumen con filtros; se puede editar el JSON de cualquier
    comprobante o quitarlo. self.resultado = lista final a enviar (en orden) o None si se cancela."""

    FILTROS = (("fuente", "Fuente", "fuente_vis"), ("tipo", "Tipo", "tipo"), ("terminal", "Terminal", "terminal"),
               ("valid", "Validación", "validacion"), ("cons", "Consecutivo", "consecutivo"), ("json", "JSON", "editado"))

    def __init__(self, padre, app, items, destino, plan=None, filas_sec=None, nota_sec=""):
        u = urllib.parse.urlparse(destino.url_envio)
        super().__init__(padre, "Último paso · Resumen antes de enviar",
                         f"Destino: {u.netloc}{u.path} · {destino.modo}" + (f"   ·   {nota_sec}" if nota_sec else ""))
        p = QApplication.primaryScreen()
        libre = p.availableGeometry() if p else None
        self.resize(min(1340, libre.width() - 60) if libre else 1240, min(760, libre.height() - 60) if libre else 700)
        self.setMinimumSize(760, 480)
        self.app, self.items, self.plan = app, list(items), plan or {}
        self.filas_sec = {str(f["llave"]): f for f in (filas_sec or [])}
        self.resultado = None
        self.cols = ["fuente_vis", "folio", "bill", "tipo", "terminal", "cliente", "total", "validacion"]
        tits = ["Fuente", "Folio", "Bill", "Tipo", "Terminal", "Cliente", "Total", "Validación BD"]
        anch = [96, 84, 74, 104, 70, 180, 84, 220]
        if self.plan:
            self.cols += ["consecutivo", "numero"]
            tits += ["Consecutivo (casilla)", "Número a asignar"]
            anch += [250, 120]
        self.cols.append("editado")
        tits.append("JSON")
        self.extra = {id(it): self._extra(it) for it in self.items}
        # filtros
        self.cbf = {}
        controles = []
        for k, t, _ in self.FILTROS:
            if k == "cons" and not self.plan:
                continue
            cb = combo(14 if k in ("tipo", "valid", "cons") else 8)
            cb.textActivated.connect(lambda _: self._pintar())
            self.cbf[k] = cb
            controles.append(par(t, cb))
        self.e_txt = campo(ayuda="Folio, bill, cliente, comprobante, id externo... varios separados por coma")
        self.e_txt.setPlaceholderText("Texto")
        self.e_txt.setMinimumWidth(160)
        self.e_txt.textChanged.connect(lambda _: self._pintar())
        self.lay.addWidget(flujo(*controles, self.e_txt, boton("Limpiar filtros", "plano", self._limpiar), h=10))
        self.lbl_vis = etiqueta("", "suave")
        self.lay.addWidget(flujo(boton("Editar JSON...", "secundario", self._editar,
                                       "Abre el JSON del comprobante seleccionado (también doble clic o Enter)"),
                                 boton("Quitar del envío", "secundario", self._quitar,
                                       "Los seleccionados no se envían (siguen en la lista principal) · Supr"),
                                 10, self.lbl_vis, h=6))
        self.tv = tabla(tits, anch)
        self.tv.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tv.doubleClicked.connect(lambda *_: self._editar())
        self.lay.addWidget(self.tv, 1)
        QShortcut(QKeySequence("Delete"), self.tv, self._quitar, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Return"), self.tv, self._editar, context=Qt.ShortcutContext.WidgetShortcut)
        self.lbl_res = etiqueta("", "conteo")
        self.btn = boton("", "primario", self._ok)
        self.pie.addWidget(self.lbl_res)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        self.pie.addWidget(self.btn)
        self.cerrar_pie()
        self._pintar()

    @staticmethod
    def _extra(it):
        di = _di_de_item(it)
        return {"tipo": _txt(di.get("FolioType")), "terminal": _txt(di.get("TerminalId"))}

    def _valor(self, it, col):
        x = self.extra.get(id(it), {})
        if col in ("tipo", "terminal"):
            return x.get(col, "")
        if col == "consecutivo":
            p = self.plan.get(id(it))
            f = self.filas_sec.get(str(p[0])) if p else None
            if not f:
                return f"id {p[0]}" if p else ""
            d = datos_fila_sec(f)
            return f"{d['emisor']} · est {d['est']} · punto {d['punto']} · tipo {d['tipo']} (id {f['llave']})"
        if col == "numero":
            p = self.plan.get(id(it))
            return p[1] if p else ""
        if col == "editado":
            return "editado" if it.get("editado") else "original"
        return it.get(col, "") if col != "fuente_vis" else (it.get("fuente_vis") or it.get("fuente", ""))

    def _elegido(self, k):
        t = self.cbf[k].currentText()
        return "" if t in ("", "Todos") else t

    def _visibles(self):
        txt = [t.strip().lower() for t in self.e_txt.text().split(",") if t.strip()]
        mapa = {k: c for k, _, c in self.FILTROS}
        out = []
        for it in self.items:
            if any(self._elegido(k) and _txt(self._valor(it, mapa[k])) != self._elegido(k) for k in self.cbf):
                continue
            if txt:
                hay = " ".join(_txt(it.get(x)) for x in ("folio", "bill", "cliente", "comprobante", "reserva",
                                                         "numero_comprobante", "id_externo", "id")).lower()
                if not any(t in hay for t in txt):
                    continue
            out.append(it)
        return out

    def _pintar(self):
        mapa = {k: c for k, _, c in self.FILTROS}
        for k, cb in self.cbf.items():
            vals = sorted({_txt(self._valor(it, mapa[k])) for it in self.items} - {""})
            poner_items(cb, ["Todos"] + vals, cb.currentText() if cb.currentText() in vals else "Todos")
        sel = {id(self.items[i]) for i in self._filas_sel() if i < len(self.items)}
        vis = self._visibles()
        t = T()
        self.tv.setRowCount(len(vis))
        for r, it in enumerate(vis):
            dup = "duplicado" in _txt(it.get("validacion")).lower()
            for c, col in enumerate(self.cols):
                cel = celda(self._valor(it, col), mono=col in ("folio", "bill", "total", "numero"))
                cel.setData(Qt.ItemDataRole.UserRole, self.items.index(it))
                if dup:
                    cel.setBackground(QColor(t["warn_soft"]))
                if it.get("editado"):
                    cel.setForeground(QColor(t["accent_hover"]))
                self.tv.setItem(r, c, cel)
        for r, it in enumerate(vis):
            if id(it) in sel:
                self.tv.selectRow(r)
        n_ed = sum(1 for it in self.items if it.get("editado"))
        n_dup = sum(1 for it in self.items if "duplicado" in _txt(it.get("validacion")).lower())
        self.lbl_vis.setText(f"{len(vis)} de {len(self.items)} a la vista")
        partes = [f"{len(self.items)} comprobante(s) a enviar"] + ([f"{n_ed} editado(s)"] if n_ed else []) + \
            ([f"{n_dup} posible(s) duplicado(s) (amarillo)"] if n_dup else [])
        pintar(self.lbl_res, " · ".join(partes), "warn" if n_dup else "ink")
        self.btn.setText(f"Enviar {len(self.items)} comprobante(s)")
        self.btn.setEnabled(bool(self.items))

    def _limpiar(self):
        for cb in self.cbf.values():
            cb.setCurrentIndex(0)
        self.e_txt.clear()
        self._pintar()

    def _filas_sel(self):
        """Índices (en self.items) de las filas seleccionadas."""
        out = []
        for r in sorted({i.row() for i in self.tv.selectedIndexes()}):
            cel = self.tv.item(r, 0)
            if cel is not None:
                out.append(cel.data(Qt.ItemDataRole.UserRole))
        return out

    def _editar(self):
        sel = self._filas_sel()
        if len(sel) != 1:
            info(self, "Editar JSON", "Selecciona un (1) comprobante.")
            return
        it = self.items[sel[0]]
        d = DialogoEditarJSON(self, self.app, it)
        d.exec()
        if d.guardado:
            self.extra[id(it)] = self._extra(it)
            self._pintar()

    def _quitar(self):
        sel = self._filas_sel()
        if not sel:
            return
        aviso = "\n\nSus números asignados quedan sin usar (hueco en el rango)." if self.plan else ""
        if preguntar(self, "Quitar del envío", f"¿Quitar {len(sel)} comprobante(s) de este envío?{aviso}"):
            quitar = {id(self.items[i]) for i in sel}
            self.items = [it for it in self.items if id(it) not in quitar]
            self.tv.clearSelection()
            self._pintar()

    def _ok(self):
        if self.items:
            self.resultado = list(self.items)
            self.accept()


class DialogoElegirConsecutivo(Dialogo):
    """¿A qué consecutivo van? Emisor -> Establecimiento -> Punto -> Tipo de documento (en cascada).
    Al quedar una sola fila muestra el 'siguiente a emitir'. self.resultado = llave elegida o None."""

    NIVELES = (("emisor", "Emisor"), ("est", "Establecimiento"), ("punto", "Punto"), ("tipo", "Tipo de documento"))
    VACIO = "— elige —"

    def __init__(self, padre, filas_sec, n_items, sugerida="", porque=""):
        super().__init__(padre, f"¿A qué consecutivo van los {n_items} comprobante(s) marcados?",
                         "Elige en orden: cada lista se filtra con lo de arriba.")
        self.setWindowTitle("Asignar a un consecutivo")
        self.setMinimumWidth(620)
        self.resultado, self.filas, self._elegida = None, list(filas_sec), None
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self.cbs = {}
        for i, (k, t) in enumerate(self.NIVELES):
            cb = combo(56)
            cb.textActivated.connect(lambda _, n=i: self._cambio(n))
            g.addWidget(etiqueta(t), i, 0)
            g.addWidget(cb, i, 1)
            self.cbs[k] = cb
        self.lbl_fila = etiqueta("Fila")
        self.cb_fila = combo(60)
        self.cb_fila.textActivated.connect(lambda _: self._mostrar())
        g.addWidget(self.lbl_fila, len(self.NIVELES), 0)
        g.addWidget(self.cb_fila, len(self.NIVELES), 1)
        g.setColumnStretch(1, 1)
        self.lay.addLayout(g)
        caja = QFrame(objectName="marco")
        cl = QVBoxLayout(caja)
        cl.setContentsMargins(14, 10, 14, 10)
        self.lbl_sig = QLabel("", objectName="conteo")
        self.lbl_det = etiqueta("", "suave", ajustar=True)
        cl.addWidget(self.lbl_sig)
        cl.addWidget(self.lbl_det)
        self.lay.addWidget(caja)
        if porque:
            l = etiqueta()
            pintar(l, f"Sugerido: {porque}", "ok")
            self.lay.addWidget(l)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        self.btn = boton("Guardar grupo", "primario", self._ok)
        self.btn.setDefault(True)
        self.pie.addWidget(self.btn)
        self.cerrar_pie()
        self._cargar(0)
        for j in range(1, len(self.NIVELES)):
            self._cargar(j)
        if sugerida:
            f = next((x for x in self.filas if str(x["llave"]) == str(sugerida)), None)
            if f:
                for i, (k, _) in enumerate(self.NIVELES):
                    lbl = self._lbl(k, f)
                    if self.cbs[k].findText(lbl) >= 0:
                        self.cbs[k].setCurrentText(lbl)
                        for j in range(i + 1, len(self.NIVELES)):
                            self._cargar(j)
        self._mostrar()

    @staticmethod
    def _lbl(k, f):
        if k == "emisor":
            n, i = _txt(f.get("emisor_nombre")), _txt(f.get("ed_id_emisor"))
            return f"{n}  (id {i})" if n else (f"id {i}" if i else "(sin dato)")
        if k in ("est", "punto"):
            pre = "establecimiento" if k == "est" else "punto"
            cod, nom = _txt(f.get(f"{pre}_codigo")), _txt(f.get(f"{pre}_nombre"))
            i = _txt(f.get("ed_id_establecimiento" if k == "est" else "ed_id_punto"))
            return (" - ".join(x for x in (cod, nom) if x) + (f"  (id {i})" if i else "")) if (cod or nom) else \
                (f"id {i}" if i else "(sin dato)")
        return _txt(f.get("ed_tipo_documento")) or "(sin dato)"

    def _val(self, k):
        t = self.cbs[k].currentText()
        return "" if t == self.VACIO else t

    def _filtradas(self, hasta):
        out = self.filas
        for k, _ in self.NIVELES[:hasta]:
            v = self._val(k)
            if v:
                out = [f for f in out if self._lbl(k, f) == v]
        return out

    def _cargar(self, n):
        k = self.NIVELES[n][0]
        ops = sorted({self._lbl(k, f) for f in self._filtradas(n)})
        previo = self._val(k)
        valores = ops if len(ops) == 1 else [self.VACIO] + ops
        poner_items(self.cbs[k], valores, previo if previo in ops else valores[0])

    def _cambio(self, n):
        for j in range(n + 1, len(self.NIVELES)):        # lo de abajo se vuelve a filtrar
            self._cargar(j)
        self._mostrar()

    def _mostrar(self):
        filas = self._filtradas(len(self.NIVELES))
        completo = all(self._val(k) for k, _ in self.NIVELES)
        self._elegida = None
        varias = completo and len(filas) > 1
        self.lbl_fila.setVisible(varias)
        self.cb_fila.setVisible(varias)
        if varias:
            ops = [etiqueta_fila_sec(f) for f in filas]
            previo = self.cb_fila.currentText()
            poner_items(self.cb_fila, [self.VACIO] + ops, previo if previo in ops else self.VACIO)
            if self.cb_fila.currentText() in ops:
                self._elegida = filas[ops.index(self.cb_fila.currentText())]
        elif completo and len(filas) == 1:
            self._elegida = filas[0]
        f = self._elegida
        if f:
            extra = ""
            try:
                ini, fin = float(f.get("SecuenciaInicio") or 0), float(f.get("SecuenciaFin") or 0)
                extra = f"  ·  rango autorizado {int(ini)}-{int(fin)}" if fin > 0 else ""
            except ValueError:
                pass
            pintar(self.lbl_sig, f"Siguiente a emitir: {f.get('valor')}", "ok")
            self.lbl_det.setText(f"Casilla id {f['llave']}{extra}\n{etiqueta_fila_sec(f)}")
            self.btn.setEnabled(True)
        else:
            falta = next((t for k, t in self.NIVELES if not self._val(k)), "la fila")
            pintar(self.lbl_sig, f"Elige {falta.lower()}", "muted")
            self.lbl_det.setText("")
            self.btn.setEnabled(False)

    def _ok(self):
        if self._elegida:
            self.resultado = str(self._elegida["llave"])
            self.accept()


class DialogoArmarGrupos(Dialogo):
    """Paso 1 de 2: con filtros y casillas, marcar comprobantes y asignarlos a un consecutivo (grupo).
    'Siguiente' se habilita cuando ya no quedan pendientes. self.resultado = [{fila, items}, ...] o None.
    self.estado sirve para volver a este paso sin perder lo armado."""

    COLS = ("chk", "fuente", "folio", "bill", "tipo", "terminal", "hotel", "cliente", "total", "comprobante", "sp")
    TIT = ("", "Fuente", "Folio", "Bill", "Tipo (JSON)", "Terminal", "Hotel", "Cliente", "Total",
           "Comprobante anterior", "Según SP (est/punto/tipo)")
    ANCH = (34, 70, 80, 70, 110, 74, 70, 170, 84, 160)
    FILTROS = (("fuente", "Fuente"), ("tipo", "Tipo"), ("terminal", "Terminal"), ("hotel", "Hotel"), ("sp", "Según SP"))

    def __init__(self, padre, items, filas_sec, por_sp, mapa, estado=None):
        super().__init__(padre, "Paso 1 de 2 · Armar grupos",
                         "Filtra, marca los comprobantes que van al mismo consecutivo y pulsa 'Asignar a un "
                         "consecutivo'. Se crea un grupo y salen de pendientes. Repite hasta que no quede ninguno; "
                         "después numeras cada grupo.")
        self.setWindowTitle("Asignar secuenciales · Paso 1 de 2")
        p = QApplication.primaryScreen()
        libre = p.availableGeometry() if p else None
        self.resize(min(1366, libre.width() - 40) if libre else 1280, min(780, libre.height() - 60) if libre else 720)
        self.setMinimumSize(760, 500)
        self.resultado, self.estado = None, None
        self.filas_sec, self.mapa = {str(f["llave"]): f for f in filas_sec}, mapa or {}
        self.lista_filas = list(filas_sec)
        if estado:                                       # volver desde el paso 2 sin perder nada
            self.info_, self.grupos, self.quitados = estado["info"], estado["grupos"], estado["quitados"]
        else:
            self.info_, self.grupos, self.quitados = [], [], set()
            for it in items:
                try:
                    p_ = json.loads(decodificar(it["trama"])["raw_texto"])
                except Exception:
                    p_ = {}
                di = p_.get("DocumentInfo") or {}
                sp = (por_sp or {}).get(id(it)) or {}
                self.info_.append({"it": it, "payload": p_, "tipo": _txt(di.get("FolioType")),
                                   "terminal": _txt(di.get("TerminalId")), "hotel": _txt(di.get("HotelCode")),
                                   "sp": sp, "sp_txt": " / ".join(_txt(sp.get(x)) or "?" for x in
                                                                  ("establecimiento", "punto", "tipo")) if sp else ""})
        self.marcados = set()
        self._pintando = False
        self._construir()
        self._refrescar()

    # ---------------------------------------------------------------- interfaz
    def _construir(self):
        self.div = QSplitter(Qt.Orientation.Horizontal)
        self.div.setChildrenCollapsible(False)
        # izquierda: pendientes
        izq = QFrame(objectName="marco")
        li = QVBoxLayout(izq)
        li.setContentsMargins(12, 10, 12, 10)
        self.tit_izq = seccion("Pendientes por asignar")
        li.addWidget(self.tit_izq)
        self.cbf = {}
        controles = []
        for k, t in self.FILTROS:
            cb = combo(12 if k in ("tipo", "sp") else 7)
            cb.textActivated.connect(lambda _: self._refrescar())
            self.cbf[k] = cb
            controles.append(par(t, cb))
        self.e_txt = campo(ayuda="Folio, bill, cliente, comprobante, id externo... varios separados por coma")
        self.e_txt.setPlaceholderText("Texto")
        self.e_txt.setMinimumWidth(140)
        self.e_txt.textChanged.connect(lambda _: self._refrescar())
        li.addWidget(flujo(*controles, self.e_txt, boton("Limpiar filtros", "plano", self._limpiar_filtros), h=8))
        self.lbl_marc = etiqueta("", "suave")
        self.btn_asig = boton("Asignar a un consecutivo...", "primario", self._asignar,
                              "Pregunta emisor, establecimiento, punto y tipo; crea (o amplía) el grupo")
        li.addWidget(flujo(boton("Marcar visibles", "plano", self._marcar_visibles,
                                 "Marca todos los que se ven con los filtros (Ctrl+A)"),
                           boton("Desmarcar todo", "plano", self._desmarcar), self.lbl_marc, 12,
                           boton("Quitar del envío", "secundario", self._quitar_envio,
                                 "Los marcados no se envían (no quedan en ningún grupo)"),
                           self.btn_asig, h=6))
        self.tv = tabla(self.TIT, self.ANCH)
        self.tv.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tv.cellClicked.connect(self._clic)
        self.tv.horizontalHeader().sectionClicked.connect(lambda c: self._marcar_visibles() if c == 0 else None)
        QShortcut(QKeySequence("Space"), self.tv, self._alternar_sel, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Ctrl+A"), self.tv, self._marcar_visibles, context=Qt.ShortcutContext.WidgetShortcut)
        li.addWidget(self.tv, 1)
        self.div.addWidget(izq)
        # derecha: grupos
        der = QFrame(objectName="marco")
        ld = QVBoxLayout(der)
        ld.setContentsMargins(12, 10, 12, 10)
        self.tit_der = seccion("Grupos")
        ld.addWidget(self.tit_der)
        self.tg = QTreeWidget()
        self.tg.setHeaderLabels(["Grupo / comprobante", "Consecutivo", "Siguiente", "Cant."])
        self.tg.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tg.setColumnWidth(0, 170)
        self.tg.setColumnWidth(1, 230)
        self.tg.setColumnWidth(2, 80)
        ld.addWidget(self.tg, 1)
        ld.addWidget(flujo(boton("Devolver a pendientes", "plano", self._devolver,
                                 "Lo seleccionado (comprobantes o grupos enteros) vuelve a pendientes"),
                           boton("Cambiar consecutivo...", "plano", self._cambiar_grupo,
                                 "Mueve el grupo seleccionado a otro consecutivo"), h=6))
        self.div.addWidget(der)
        self.div.setStretchFactor(0, 3)
        self.div.setStretchFactor(1, 2)
        self.lay.addWidget(self.div, 1)
        self.lbl_estado = etiqueta("", "conteo")
        self.btn_sig = boton("Siguiente: numerar grupos  >", "primario", self._siguiente,
                             "Se habilita cuando todos los comprobantes están en un grupo")
        self.pie.addWidget(self.lbl_estado)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        self.pie.addWidget(self.btn_sig)
        self.cerrar_pie()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "div"):                         # responsive: se apila si no cabe lado a lado
            o = Qt.Orientation.Vertical if self.width() < 1100 else Qt.Orientation.Horizontal
            if self.div.orientation() != o:
                self.div.setOrientation(o)

    # ---------------------------------------------------------------- datos
    def _pendientes(self):
        en_grupo = {i for g in self.grupos for i in g["idx"]}
        return [i for i in range(len(self.info_)) if i not in en_grupo and i not in self.quitados]

    def _filtro(self, k):
        t = self.cbf[k].currentText()
        return "" if t in ("", "Todos") else t

    def _campo(self, i, k):
        d = self.info_[i]
        if k == "fuente":
            return d["it"].get("fuente", "")
        return d["sp_txt"] if k == "sp" else d[k]

    def _visibles(self):
        txt = [t.strip().lower() for t in self.e_txt.text().split(",") if t.strip()]
        out = []
        for i in self._pendientes():
            if any(self._filtro(k) and self._campo(i, k) != self._filtro(k) for k, _ in self.FILTROS):
                continue
            if txt:
                it = self.info_[i]["it"]
                hay = " ".join(_txt(it.get(x)) for x in ("folio", "bill", "cliente", "comprobante", "reserva",
                                                         "numero_comprobante", "id_externo", "id")).lower()
                if not any(t in hay for t in txt):
                    continue
            out.append(i)
        return out

    def _refrescar(self):
        if self._pintando:
            return
        self._pintando = True
        try:
            pend = self._pendientes()
            for k, _ in self.FILTROS:
                vals = sorted({self._campo(i, k) for i in pend} - {""})
                cb = self.cbf[k]
                poner_items(cb, ["Todos"] + vals, cb.currentText() if cb.currentText() in vals else "Todos")
            vis = self._visibles()
            self.marcados &= set(pend)
            t = T()
            self.tv.setRowCount(len(vis))
            for r, i in enumerate(vis):
                d, it = self.info_[i], self.info_[i]["it"]
                m = i in self.marcados
                valores = ("☑" if m else "☐", it.get("fuente_vis", it.get("fuente", "")), it.get("folio", ""),
                           it.get("bill", ""), d["tipo"], d["terminal"], d["hotel"], it.get("cliente", ""),
                           it.get("total", ""), it.get("comprobante", ""), d["sp_txt"])
                for c, v in enumerate(valores):
                    cel = celda(v, mono=c in (2, 3, 8, 9))
                    cel.setData(Qt.ItemDataRole.UserRole, i)
                    if c == 0:
                        cel.setTextAlignment(int(Qt.AlignmentFlag.AlignCenter))
                    if m:
                        cel.setBackground(QColor(t["ok_soft"]))
                    self.tv.setItem(r, c, cel)
            self.tit_izq.setText(f"Pendientes por asignar ({len(pend)})" + (f" · {len(vis)} visibles"
                                                                            if len(vis) != len(pend) else ""))
            self.lbl_marc.setText(f"{len(self.marcados)} marcado(s)")
            self.btn_asig.setEnabled(bool(self.marcados))
            # grupos
            abiertos = {self.tg.topLevelItem(n).text(0) for n in range(self.tg.topLevelItemCount())
                        if self.tg.topLevelItem(n).isExpanded()}
            self.tg.clear()
            for n, g in enumerate(self.grupos):
                f = self.filas_sec.get(g["fila"], {})
                x = datos_fila_sec(f) if f else {}
                cons = " · ".join(v for v in (x.get("emisor"), f"est {x.get('est')}", f"punto {x.get('punto')}",
                                              f"tipo {x.get('tipo')}") if v)
                nombre = f"Grupo {n + 1}"
                gi = QTreeWidgetItem([nombre, cons, _txt(f.get("valor", "")), str(len(g["idx"]))])
                gi.setData(0, Qt.ItemDataRole.UserRole, ("g", n))
                for i in g["idx"]:
                    it = self.info_[i]["it"]
                    ci = QTreeWidgetItem([f"folio {it.get('folio', '')} · bill {it.get('bill', '')}",
                                          _txt(it.get("comprobante", "")), "", ""])
                    ci.setData(0, Qt.ItemDataRole.UserRole, ("i", i))
                    gi.addChild(ci)
                self.tg.addTopLevelItem(gi)
                gi.setExpanded(nombre in abiertos)
            self.tit_der.setText(f"Grupos ({len(self.grupos)})")
            listo = not pend and bool(self.grupos)
            if listo:
                pintar(self.lbl_estado, f"Todo asignado: {len(self.grupos)} grupo(s). Sigue con 'numerar'.", "ok")
            else:
                pintar(self.lbl_estado, f"Quedan {len(pend)} pendiente(s) por asignar" if pend else
                       "Asigna al menos un comprobante", "warn")
            self.btn_sig.setEnabled(listo)
        finally:
            self._pintando = False

    # ---------------------------------------------------------------- marcar
    def _idx_fila(self, r):
        cel = self.tv.item(r, 0)
        return cel.data(Qt.ItemDataRole.UserRole) if cel is not None else None

    def _clic(self, r, c):
        if c == 0:
            i = self._idx_fila(r)
            if i is not None:
                self.marcados.symmetric_difference_update({i})
                self._refrescar()

    def _alternar_sel(self):
        for r in sorted({x.row() for x in self.tv.selectedIndexes()}):
            i = self._idx_fila(r)
            if i is not None:
                self.marcados.symmetric_difference_update({i})
        self._refrescar()

    def _marcar_visibles(self):
        self.marcados |= set(self._visibles())
        self._refrescar()

    def _desmarcar(self):
        self.marcados.clear()
        self._refrescar()

    def _limpiar_filtros(self):
        for cb in self.cbf.values():
            cb.setCurrentIndex(0)
        self.e_txt.clear()
        self._refrescar()

    def _quitar_envio(self):
        if self.marcados and preguntar(self, "Quitar del envío", f"¿Quitar {len(self.marcados)} comprobante(s) de "
                                       "este envío? (siguen en la lista principal)"):
            self.quitados |= self.marcados
            self.marcados.clear()
            self._refrescar()

    # ---------------------------------------------------------------- grupos
    def _sugerencia(self, idx):
        """Si todos los marcados apuntan a la misma fila (por el SP o por lo aprendido), se sugiere."""
        votos, porque = set(), ""
        for i in idx:
            d = self.info_[i]
            if d["sp"]:
                cand = candidatos_por_sp(d["sp"], d["it"], self.lista_filas)
                if len(cand) == 1:
                    votos.add(str(cand[0]["llave"]))
                    porque = "según el SP del cliente"
                    continue
            k = str(self.mapa.get(clave_mapa_sec(d["payload"]), ""))
            if k in self.filas_sec:
                votos.add(k)
                porque = porque or "la que usó el API la última vez"
                continue
            votos.add("?")
        return (votos.pop(), porque) if len(votos) == 1 and "?" not in votos else ("", "")

    def _agregar(self, llave, idx):
        g = next((g for g in self.grupos if g["fila"] == llave), None)    # mismo consecutivo = mismo grupo
        if g:
            g["idx"] += [i for i in idx if i not in g["idx"]]
        else:
            self.grupos.append({"fila": llave, "idx": list(idx)})

    def _asignar(self):
        idx = sorted(self.marcados)
        if not idx:
            return
        sug, porque = self._sugerencia(idx)
        d = DialogoElegirConsecutivo(self, self.lista_filas, len(idx), sug, porque)
        d.exec()
        if not d.resultado:
            return
        self._agregar(d.resultado, idx)
        self.marcados.clear()
        self._refrescar()

    def _sel_tg(self):
        return [x.data(0, Qt.ItemDataRole.UserRole) for x in self.tg.selectedItems()]

    def _devolver(self):
        sel = self._sel_tg()
        if not sel:
            info(self, "Grupos", "Selecciona un grupo o comprobantes en la lista de la derecha.")
            return
        for tipo, n in sel:
            if tipo == "g":
                self.grupos[n]["idx"] = []
        for tipo, n in sel:
            if tipo == "i":
                for g in self.grupos:
                    g["idx"] = [i for i in g["idx"] if i != n]
        self.grupos = [g for g in self.grupos if g["idx"]]
        self._refrescar()

    def _cambiar_grupo(self):
        gs = set()
        for x in self.tg.selectedItems():
            gi = x if x.parent() is None else x.parent()
            gs.add(gi.data(0, Qt.ItemDataRole.UserRole)[1])
        if len(gs) != 1:
            info(self, "Grupos", "Selecciona un (1) grupo.")
            return
        n = gs.pop()
        g = self.grupos[n]
        d = DialogoElegirConsecutivo(self, self.lista_filas, len(g["idx"]), g["fila"])
        d.exec()
        if d.resultado and d.resultado != g["fila"]:
            idx = g["idx"]
            del self.grupos[n]
            self._agregar(d.resultado, idx)
            self._refrescar()

    def _siguiente(self):
        if self._pendientes() or not self.grupos:
            return
        self.resultado = [{"fila": g["fila"], "items": [self.info_[i]["it"] for i in g["idx"]]} for g in self.grupos]
        self.estado = {"info": self.info_, "grupos": [dict(g, idx=list(g["idx"])) for g in self.grupos],
                       "quitados": set(self.quitados)}
        self.accept()


class DialogoSecuencialManual(Dialogo):
    """Asignador de secuenciales en 2 pasos, por GRUPOS.
    Los comprobantes se agrupan por lo que decide que consecutivo usa el API (SP del cliente o hotel + terminal + tipo):
      1) a cada grupo se le elige el consecutivo (fila de secuenciales) y como numerar (desde N / el anterior / a mano),
      2) abajo se revisa (y si se quiere se corrige) el número de cada comprobante.
    self.resultado = [(item, llave, número, clave_mapa), ...] en el orden de envío, o None si se cancela."""

    TIT_G = ("Grupo (de donde sale)", "Cant.", "Emisor", "Est.", "Punto", "Tipo", "Consecutivo", "Números", "Estado")
    ANCH_G = (290, 56, 120, 56, 64, 56, 180, 160)
    COLS = ("n", "grupo", "folio", "bill", "emisor", "punto", "tipo", "comprobante", "num", "aviso")
    TIT = ("#", "Grupo", "Folio", "Bill", "Emisor", "Punto", "Tipo", "Comprobante anterior", "Numero a asignar", "Estado")
    ANCH = (40, 240, 86, 74, 110, 60, 52, 170, 130)
    C_NUM = 8

    def __init__(self, padre, items, filas_sec, info_, proteger, mapa, fila_def="", por_sp=None, grupos_def=None):
        super().__init__(padre, "Paso 2 de 2 · Numerar cada grupo" if grupos_def else "Asignar secuenciales")
        self.setWindowTitle("Asignar secuenciales · Paso 2 de 2" if grupos_def else "Asignar secuenciales")
        self.grupos_def = grupos_def
        p = QApplication.primaryScreen()
        libre = p.availableGeometry() if p else None
        self.resize(min(1320, libre.width() - 60) if libre else 1280, min(800, libre.height() - 60) if libre else 760)
        self.resultado, self.proteger, self.info = None, proteger, info_
        self.fila_def = ""
        self.filas_sec = {str(f["llave"]): f for f in filas_sec}
        self.etiquetas = {etiqueta_fila_sec(f): str(f["llave"])
                          for f in sorted(filas_sec, key=lambda f: etiqueta_fila_sec(f))}
        self.por_llave = {v: k for k, v in self.etiquetas.items()}
        self.datos, self.grupos = [], {}
        for n, gd in enumerate(grupos_def or [], 1):      # grupos armados en el paso 1: consecutivo fijo
            k = f"G{n}"
            self.grupos[k] = {"clave": "", "nombre": f"Grupo {n}", "fila": str(gd["fila"]), "porque": "",
                              "posibles": 1, "cands": [], "modo": "rango", "desde": "", "hasta": "", "fijo": True}
            for it in gd["items"]:
                try:
                    cj = clave_mapa_sec(json.loads(decodificar(it["trama"])["raw_texto"]))
                except Exception:
                    cj = ""
                self.datos.append({"it": it, "g": k, "num": "", "aviso": "", "nivel": "", "cj": cj, "exc": False})
        for it in ([] if grupos_def else items):
            try:
                payload = json.loads(decodificar(it["trama"])["raw_texto"])
            except Exception:
                payload = {}
            clave_json = clave_mapa_sec(payload)
            di = payload.get("DocumentInfo") or {}
            sp = (por_sp or {}).get(id(it))
            if sp:                                      # lo dice el SP del cliente: es lo mas exacto
                k = "SP|" + "|".join(_txt(x) for x in (it.get("id_emisor"), sp.get("establecimiento"),
                                                       sp.get("punto"), sp.get("tipo")))
            else:                                       # sin SP: lo que trae el JSON
                k = "JSON|" + clave_json
            if k not in self.grupos:
                if sp:
                    nombre = "SP: " + " · ".join(x for x in (
                        f"emisor {_txt(it.get('id_emisor'))}" if _txt(it.get("id_emisor")) else "",
                        f"est {sp.get('establecimiento') or '?'}", f"punto {sp.get('punto') or '?'}",
                        f"tipo {sp.get('tipo') or '?'}") if x)
                    cand = candidatos_por_sp(sp, it, filas_sec)
                    if len(cand) == 1:
                        fila_, porque, n_pos = str(cand[0]["llave"]), "segun el SP del cliente", 1
                    else:
                        fila_, porque, n_pos = sugerir_fila_sec(it, payload, filas_sec, mapa, fila_def)
                        n_pos = len(cand)
                else:
                    nombre = "JSON: " + " · ".join(x for x in (f"hotel {_txt(di.get('HotelCode')) or '?'}",
                                                               f"terminal {_txt(di.get('TerminalId')) or '?'}",
                                                               _txt(di.get("FolioType")) or "tipo ?"))
                    cand = candidatos_fila_sec(payload, filas_sec)
                    fila_, porque, n_pos = sugerir_fila_sec(it, payload, filas_sec, mapa, fila_def)
                cands = [str(f["llave"]) for f in cand]
                self.grupos[k] = {"clave": clave_json, "nombre": nombre, "fila": fila_, "porque": porque,
                                  "posibles": n_pos, "cands": cands if len(cands) < len(filas_sec) else [],
                                  "modo": "rango", "desde": "", "hasta": ""}
            self.datos.append({"it": it, "g": k, "num": "", "aviso": "", "nivel": "", "cj": clave_json, "exc": False})
        self._orden_ult, self._g_sel, self._pintando = None, None, False
        self._construir(bool(sum(1 for k in self.grupos if k.startswith("SP|"))))
        self._pintar()
        if self.grupos:
            self.tg.selectRow(0)

    # ------------------------------------------------------------------ interfaz
    def _construir(self, hay_sp):
        self.sub.setText("Cada grupo ya tiene su consecutivo. Numéralo automático dentro de un rango (desde / hasta) o a "
                         "mano, comprobante por comprobante. Al enviar se pone cada número en su consecutivo, se envía y "
                         "se verifica que el API lo haya usado; al final te pregunto si restaurar los secuenciales."
                         if self.grupos_def else "Los comprobantes se agrupan por lo que decide que consecutivo usa el API: "
                         + ("establecimiento, punto y tipo segun el SP de info del cliente (y emisor de la trama); los "
                            "que no se pudieron consultar, por hotel + terminal + tipo del JSON. " if hay_sp else
                            "hotel + terminal + tipo del JSON (configura el SP de info del cliente en 'Avanzado' para "
                            "que sea exacto). ")
                         + "Configura cada grupo una vez; abajo ves el número de cada comprobante. Al enviar se pone ese "
                           "número, se envía y se verifica que el API lo haya usado.")
        self.sub.show()
        # ---- 1 · grupos
        self.lay.addWidget(seccion("Grupos: elige uno y define sus números" if self.grupos_def else
                                   "1 · Grupos: a cada uno, su consecutivo y desde qué número"))
        self.tg = tabla(self.TIT_G, self.ANCH_G)
        self.tg.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tg.setFixedHeight(min(max(len(self.grupos), 2), 5) * 30 + 54)
        self.tg.itemSelectionChanged.connect(self._sel_grupo)
        self.lay.addWidget(self.tg)
        self.lbl_g = etiqueta("", "conteo")
        self.lay.addWidget(self.lbl_g)
        self.cb_cons = combo(70, ayuda="La fila de la tabla de secuenciales de este grupo: emisor, establecimiento, "
                                       "punto, tipo de documento y el siguiente número que usaría hoy")
        self.cb_cons.textActivated.connect(lambda _: self._cambiar_cons())
        self.lbl_sug = etiqueta()
        self.lay.addLayout(fila(etiqueta("Consecutivo"), self.cb_cons, self.lbl_sug, None))
        self.grupo_modo = QButtonGroup(self)
        self.r_rango = QRadioButton("Consecutivos desde")
        self.r_anterior = QRadioButton("Repetir el número anterior")
        self.r_anterior.setToolTip("Cada comprobante vuelve a salir con el número que ya tenía en la BD (últimos "
                                   "dígitos del comprobante anterior)")
        self.r_mano = QRadioButton("A mano (en la tabla de abajo)")
        self.r_mano.setToolTip("Escribes cada número en la columna 'Número a asignar' (o pegas una columna de Excel)")
        for i, r in enumerate((self.r_rango, self.r_anterior, self.r_mano)):
            self.grupo_modo.addButton(r, i)
        self.grupo_modo.idClicked.connect(lambda _: self._cambiar_modo())
        self.e_desde = campo(ancho=120, ayuda="Primer número de este grupo; los demás siguen en orden (N, N+1, N+2...)")
        self.e_desde.textEdited.connect(lambda _: self._desde_cambio())
        self.e_hasta = campo(ancho=120, ayuda="Último número permitido (opcional). Si no alcanza para todos, los que "
                                              "sobran quedan en rojo")
        self.e_hasta.setPlaceholderText("opcional")
        self.e_hasta.textEdited.connect(lambda _: self._desde_cambio())
        self.lbl_rango = etiqueta()
        self.lay.addWidget(flujo(etiqueta("Números"), fila_w(self.r_rango, self.e_desde, etiqueta("hasta"),
                                                             self.e_hasta, espacio=6),
                                 self.lbl_rango, 14, self.r_anterior, 14, self.r_mano, h=8))
        # ---- 2 · comprobantes
        self.lay.addWidget(seccion("2 · Comprobantes: revisa el número de cada uno (en este orden se envían)"))
        self.lay.addWidget(etiqueta("Doble clic o escribe sobre 'Número a asignar' para cambiarlo: en un grupo por rango "
                                    "queda como excepción (azul) y el rango sigue con los demás, saltando ese número · "
                                    "Supr devuelve la excepción al rango · Ctrl+V pega una columna de Excel · clic en "
                                    "Grupo / Folio / Bill / Comprobante ordena · Shift+Supr quita el comprobante de este "
                                    "envío", "suave", ajustar=True))
        self.tv = tabla(self.TIT, self.ANCH)
        self.tv.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tv.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
                                | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.tv.itemChanged.connect(self._celda_cambio)
        self.tv.horizontalHeader().sectionClicked.connect(self._clic_cabecera)
        self.lay.addWidget(self.tv, 1)
        QShortcut(QKeySequence.StandardKey.Paste, self.tv, self._pegar, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Delete"), self.tv, self._borrar, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Shift+Delete"), self.tv, self._quitar, context=Qt.ShortcutContext.WidgetShortcut)
        # ---- pie
        self.lbl_fin = etiqueta("", "suave", ajustar=True)
        self.lay.addWidget(self.lbl_fin)
        self.no_bajar = QCheckBox("Al terminar, no dejar ningún consecutivo por debajo de como estaba al empezar")
        self.no_bajar.setToolTip("Si asignas números viejos (huecos), el consecutivo vuelve a su valor inicial para que "
                                 "la facturación normal no repita números")
        self.no_bajar.setChecked(True)
        self.no_bajar.setVisible(not self.proteger and not self.grupos_def)
        self.lay.addWidget(self.no_bajar)
        self.lbl_res = etiqueta("", "conteo")
        self.btn = boton("", "primario", self._ok)
        if self.grupos_def:
            self.pie.addWidget(boton("<  Volver a grupos", "secundario", self._volver,
                                     "Vuelve al paso 1 sin perder los grupos armados"))
        self.pie.addWidget(self.lbl_res)
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        self.pie.addWidget(self.btn)
        self.cerrar_pie()

    # ------------------------------------------------------------------ grupos
    def _grupo_sel(self):
        filas = sorted({i.row() for i in self.tg.selectedIndexes()})
        if not filas or filas[0] >= len(self.grupos):
            return None
        return list(self.grupos)[filas[0]]

    def _sel_grupo(self):
        if self._pintando:
            return
        k = self._grupo_sel()
        if k is None:
            return
        self._g_sel = k
        g = self.grupos[k]
        n = sum(1 for d in self.datos if d["g"] == k)
        self.lbl_g.setText(f"Grupo seleccionado: {g['nombre']}  ({n} comprobante(s))")
        primero = [self.por_llave[x] for x in g.get("cands", []) if x in self.por_llave]   # los posibles, arriba
        valores = ["-- elige el consecutivo --"] + primero + [e for e in self.etiquetas if e not in primero]
        poner_items(self.cb_cons, valores, self.por_llave.get(g["fila"], valores[0]))
        {"rango": self.r_rango, "anterior": self.r_anterior, "mano": self.r_mano}[g["modo"]].setChecked(True)
        self.e_desde.setText(g["desde"])
        self.e_hasta.setText(g.get("hasta", ""))
        self.cb_cons.setEnabled(not g.get("fijo"))
        if g.get("fijo"):
            f = self.filas_sec.get(g["fila"], {})
            pintar(self.lbl_sug, f"elegido en el paso 1 · siguiente a emitir {f.get('valor', '?')}", "ok")
        elif g["fila"] and g["porque"]:
            pintar(self.lbl_sug, f"sugerido: {g['porque']}", "ok")
        elif not g["fila"]:
            pos = g.get("posibles", 0)
            pintar(self.lbl_sug, "elige el consecutivo" + (f" (los {pos} posibles segun los datos estan primero en la "
                                                            "lista)" if 1 < pos < len(self.filas_sec) else ""), "warn")
        else:
            pintar(self.lbl_sug, "")
        for e in (self.e_desde, self.e_hasta):
            e.setEnabled(g["modo"] == "rango")
        self._info_grupo()
        self._pintar(solo_tabla=True)

    def _info_grupo(self):
        """'-> 145090 a 145091' del grupo seleccionado."""
        g = self.grupos.get(self._g_sel)
        if not g:
            pintar(self.lbl_rango, "")
            return
        n = sum(1 for d in self.datos if d["g"] == self._g_sel and not d.get("exc"))   # las excepciones no usan rango
        v, h = g["desde"], g.get("hasta", "")
        if g["modo"] == "rango" and v.isdigit() and h.isdigit() and int(h) < int(v):
            pintar(self.lbl_rango, "'hasta' es menor que 'desde'", "bad")
        elif g["modo"] == "rango" and v.isdigit() and h.isdigit() and int(h) - int(v) + 1 < n:
            pintar(self.lbl_rango, f"el rango alcanza para {int(h) - int(v) + 1} de {n}: faltan "
                                   f"{n - (int(h) - int(v) + 1)} número(s)", "bad")
        elif g["modo"] == "rango" and v.isdigit():
            dd = [d for d in self.datos if d["g"] == self._g_sel]
            exc = sum(1 for d in dd if d.get("exc"))
            nums = [int(d["num"]) for d in dd if not d.get("exc") and d["num"].isdigit()]
            faltan = sum(1 for d in dd if not d.get("exc") and not d["num"])
            if faltan:
                pintar(self.lbl_rango, f"el rango no alcanza: faltan {faltan} número(s)", "bad")
            else:
                pintar(self.lbl_rango, (f"-> {min(nums)} a {max(nums)}" if nums else "->")
                       + (f"  · {exc} excepción(es) a mano" if exc else ""), "ok")
        elif g["modo"] == "rango" and v:
            pintar(self.lbl_rango, "solo números", "bad")
        else:
            pintar(self.lbl_rango, "")

    def _cambiar_cons(self):
        if self._g_sel is None:
            return
        g = self.grupos[self._g_sel]
        g["fila"], g["porque"] = self.etiquetas.get(self.cb_cons.currentText(), ""), ""
        pintar(self.lbl_sug, "")
        self._recalcular()

    def _cambiar_modo(self):
        if self._g_sel is None:
            return
        g = self.grupos[self._g_sel]
        g["modo"] = {0: "rango", 1: "anterior", 2: "mano"}[self.grupo_modo.checkedId()]
        if g["modo"] == "mano":
            for d in self.datos:
                if d["g"] == self._g_sel:
                    d["exc"] = False
        for e in (self.e_desde, self.e_hasta):
            e.setEnabled(g["modo"] == "rango")
        if g["modo"] == "rango":
            self.e_desde.setFocus()
        self._recalcular()

    def _desde_cambio(self):
        if self._g_sel is None:
            return
        g = self.grupos[self._g_sel]
        g["desde"], g["hasta"] = self.e_desde.text().strip(), self.e_hasta.text().strip()
        if g["modo"] != "rango":
            g["modo"] = "rango"
            self.r_rango.setChecked(True)
            self.e_hasta.setEnabled(True)
        self._recalcular()

    def _recalcular(self):
        """Aplica el modo de cada grupo a sus comprobantes (en el orden de la tabla)."""
        for k, g in self.grupos.items():
            dd = [d for d in self.datos if d["g"] == k]
            if g["modo"] == "rango":                     # excepciones a mano: se respetan y su número se salta
                v, h = g["desde"], g.get("hasta", "")
                tope = int(h) if h.isdigit() else None
                usados = {int(d["num"]) for d in dd if d.get("exc") and d["num"].isdigit()}
                num = int(v) if v.isdigit() else None
                for d in dd:
                    if d.get("exc"):
                        continue
                    if num is None:
                        d["num"] = ""
                        continue
                    while num in usados:
                        num += 1
                    d["num"] = str(num) if tope is None or num <= tope else ""
                    num += 1
            elif g["modo"] == "anterior":
                for d in dd:
                    if not d.get("exc"):
                        d["num"] = numero_de_comprobante(d["it"].get("comprobante"))
        self._pintar()

    # ------------------------------------------------------------------ validar y pintar
    def _validar(self):
        usados = {}
        for d in self.datos:
            f = self.grupos[d["g"]]["fila"]
            if f and d["num"].isdigit():
                usados.setdefault((f, int(d["num"])), []).append(d)
        cuenta = {"ok": 0, "warn": 0, "err": 0}
        for d in self.datos:
            avisos, nivel = [], ""
            fila_ = self.grupos[d["g"]]["fila"]
            f = self.filas_sec.get(fila_)
            if not f:
                avisos.append("el grupo no tiene consecutivo")
                nivel = "err"
            if not d["num"]:
                avisos.append("falta el número")
                nivel = "err"
            elif not d["num"].isdigit() or int(d["num"]) <= 0:
                avisos.append("no es un número valido")
                nivel = "err"
            if not nivel and d["num"] == numero_de_comprobante(d["it"].get("comprobante")) and \
                    cr_consecutivo_usado(d["it"].get("detalle_proceso")) is not None:   # nuevo v2.9.2: regla CR
                avisos.append("Costa Rica: Hacienda ya tiene este consecutivo; no se reusa: reemitir con uno nuevo "
                              "(Reemisión CR)")
                nivel = "err"
            if not nivel and ente_ya_lo_tiene(d["it"].get("detalle_proceso")):   # nuevo v2.9.3: catalogo no_reenviar
                avisos.append("el ente ya lo tiene o reenviar no sirve: " + ente_ya_lo_tiene(d["it"].get("detalle_proceso"))[0][:110])
                nivel = "warn"
            if not nivel:
                num = int(d["num"])
                if len(usados.get((fila_, num), [])) > 1:
                    avisos.append("número repetido en el mismo consecutivo")
                    nivel = "err"
                try:
                    ini, fin = float(f.get("SecuenciaInicio") or 0), float(f.get("SecuenciaFin") or 0)
                except ValueError:
                    ini = fin = 0
                if fin > 0 and not (ini <= num <= fin):
                    avisos.append(f"fuera del rango autorizado {int(ini)}-{int(fin)}")
                    nivel = nivel or "warn"
                try:
                    actual = int(f.get("valor"))
                except (TypeError, ValueError):
                    actual = None
                if actual is not None and self.proteger and num >= actual:
                    avisos.append(f"si al final restauras el consecutivo a {actual}, este número se volverá a emitir")
                    nivel = nivel or "warn"
            d["aviso"], d["nivel"] = "; ".join(avisos), nivel or "ok"
            cuenta[d["nivel"]] += 1
        return cuenta["ok"], cuenta["warn"], cuenta["err"]

    def _fondo(self, nivel):
        return QColor(T()[{"err": "bad_soft", "warn": "warn_soft", "ok": "ok_soft"}[nivel]])

    def _pintar(self, solo_tabla=False):
        ok, warn, err = self._validar()
        self._pintando = True
        try:
            if not solo_tabla:
                sel = self._g_sel
                self.tg.setRowCount(len(self.grupos))
                for r, (k, g) in enumerate(self.grupos.items()):
                    dd = [d for d in self.datos if d["g"] == k]
                    nums = [int(d["num"]) for d in dd if d["num"].isdigit()]
                    txt_n = (f"{min(nums)} a {max(nums)}" + ("" if max(nums) - min(nums) + 1 == len(nums) else " (saltos)")
                             if nums else {"rango": "escribe 'desde'", "anterior": "sin número anterior",
                                           "mano": "escribelos abajo"}[g["modo"]])
                    niveles = {d["nivel"] for d in dd}
                    nivel = "err" if "err" in niveles else ("warn" if "warn" in niveles else "ok")
                    estado = {"ok": "listo", "warn": "listo, con aviso",
                              "err": "falta el consecutivo" if not g["fila"] else "revisar (en rojo abajo)"}[nivel]
                    f = self.filas_sec.get(g["fila"])
                    x = datos_fila_sec(f) if f else {"emisor": "", "est": "", "punto": "", "tipo": ""}
                    valores = (g["nombre"], len(dd), x["emisor"], x["est"], x["punto"], x["tipo"],
                               f"id {f['llave']} · sig. {f.get('valor')}" if f else "-- elige abajo --", txt_n, estado)
                    for c, v in enumerate(valores):
                        cel = celda(v, mono=c in (1, 6, 7))
                        cel.setBackground(self._fondo(nivel))
                        self.tg.setItem(r, c, cel)
                if sel in self.grupos:
                    self.tg.selectRow(list(self.grupos).index(sel))
                self._info_grupo()
            # comprobantes
            fila_actual = self.tv.currentRow()
            self.tv.setRowCount(len(self.datos))
            for i, d in enumerate(self.datos):
                it = d["it"]
                f = self.filas_sec.get(self.grupos[d["g"]]["fila"])
                x = datos_fila_sec(f) if f else {"emisor": "", "punto": "", "tipo": ""}
                estado = (("excepción (a mano) · Supr la devuelve al rango" if d.get("exc") else "listo")
                          if d["nivel"] == "ok" else d["aviso"] + (" (excepción)" if d.get("exc") else ""))
                valores = (i + 1, self.grupos[d["g"]]["nombre"], it.get("folio", ""), it.get("bill", ""), x["emisor"],
                           x["punto"], x["tipo"], it.get("comprobante", ""), d["num"], estado)
                for c, v in enumerate(valores):
                    cel = celda(v, mono=c in (0, 2, 3, 7, 8))
                    cel.setBackground(self._fondo(d["nivel"]))
                    if d.get("exc"):
                        cel.setForeground(QColor(T()["accent_hover"]))
                    if c != self.C_NUM:
                        cel.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    if d["g"] == self._g_sel:
                        fnt = cel.font()
                        fnt.setBold(True)
                        cel.setFont(fnt)
                    self.tv.setItem(i, c, cel)
            if 0 <= fila_actual < len(self.datos):
                self.tv.setCurrentCell(fila_actual, self.C_NUM)
        finally:
            self._pintando = False
        partes = [f"{ok} listo(s)"] + ([f"{warn} con aviso"] if warn else []) + ([f"{err} por corregir"] if err else [])
        pintar(self.lbl_res, " · ".join(partes), "bad" if err else ("warn" if warn else "ok"))
        usados = sorted({self.grupos[d["g"]]["fila"] for d in self.datos if self.grupos[d["g"]]["fila"]})
        if self.grupos_def:
            fin = (f"Antes de enviar se saca una copia de los secuenciales. Al terminar te pregunto si los consecutivos "
                   f"usados (id {', '.join(usados) or '-'}) vuelven a como estaban o se quedan con lo que sumó el API.")
        elif self.proteger:
            fin = (f"Al terminar, los consecutivos usados (id {', '.join(usados) or '-'}) vuelven al valor que tenian "
                   "antes, con la revisión de siempre.")
        else:
            fin = ("Al terminar NO se restaura: cada consecutivo queda en el último número asignado + 1 (antes de "
                   "empezar se saca una copia de respaldo).")
        pintar(self.lbl_fin, fin)
        n = len(self.datos)
        self.btn.setText(f"Enviar {n} comprobante(s)")
        self.btn.setEnabled(bool(n) and not err)

    # ------------------------------------------------------------------ edicion de numeros (abajo)
    def _fijar(self, d, nuevo):
        """Número escrito a mano. En un grupo por rango (o 'anterior') queda como EXCEPCIÓN: el resto sigue con el
        rango y se salta ese número. En un grupo 'a mano' es un número más."""
        if nuevo == d["num"]:
            return
        d["num"] = nuevo
        d["exc"] = bool(nuevo) and self.grupos[d["g"]]["modo"] in ("rango", "anterior")

    def _volver(self):
        self.resultado = "volver"
        self.accept()

    def _pasar_a_mano(self, k):
        if self.grupos[k]["modo"] != "mano":
            self.grupos[k]["modo"] = "mano"
            if k == self._g_sel:
                self.r_mano.setChecked(True)
                self.e_desde.setEnabled(False)

    def _celda_cambio(self, cel):
        if self._pintando or cel.column() != self.C_NUM:
            return
        r = cel.row()
        if not 0 <= r < len(self.datos):
            return
        d = self.datos[r]
        valor = cel.text()
        nuevo = re.sub(r"\D", "", valor) if valor.strip() else ""
        if valor.strip() and not nuevo:
            nuevo = valor.strip()                         # queda marcado como invalido
        self._fijar(d, nuevo)
        sig = min(r + 1, len(self.datos) - 1)
        QTimer.singleShot(0, lambda: (self._recalcular(), self.tv.setCurrentCell(sig, self.C_NUM)))

    def _filas_sel(self):
        return sorted({i.row() for i in self.tv.selectedIndexes()})

    def _pegar(self):
        texto = QApplication.clipboard().text()
        valores = [ln.split("\t")[0].strip() for ln in texto.replace("\r", "").split("\n")]
        while valores and not valores[-1]:
            valores.pop()
        if not valores:
            return
        inicio = max(self.tv.currentRow(), 0)
        for k, v in enumerate(valores):
            if inicio + k >= len(self.datos):
                break
            self._fijar(self.datos[inicio + k], re.sub(r"\D", "", v) if v else "")
        self._recalcular()

    def _borrar(self):
        """Supr: una excepción vuelve al rango; en un grupo 'a mano' borra el número."""
        for r in self._filas_sel():
            d = self.datos[r]
            if d.get("exc"):
                d["exc"] = False
            elif self.grupos[d["g"]]["modo"] == "mano":
                d["num"] = ""
        self._recalcular()

    def _quitar(self):
        sel = set(self._filas_sel())
        if sel and preguntar(self, "Quitar", f"¿Quitar {len(sel)} comprobante(s) de este envio?"):
            self.datos = [d for i, d in enumerate(self.datos) if i not in sel]
            for k in [k for k in self.grupos if not any(d["g"] == k for d in self.datos)]:
                del self.grupos[k]                        # grupo vacio: se quita
            if self._g_sel not in self.grupos:
                self._g_sel = None
            self.tg.setFixedHeight(min(max(len(self.grupos), 2), 5) * 30 + 54)
            self._recalcular()

    def _clic_cabecera(self, c):
        col = self.COLS[c]
        if col in ("grupo", "folio", "bill", "comprobante"):
            self._ordenar_por(col)

    def _ordenar_por(self, col):
        asc = self._orden_ult != col
        self._orden_ult = col if asc else None

        def clave(d):
            v = self.grupos[d["g"]]["nombre"] if col == "grupo" else _txt(d["it"].get(col))
            return (0, int(v), "") if v.isdigit() else (1, 0, v.lower())
        self.datos.sort(key=clave, reverse=not asc)
        self._recalcular()                                # "desde" sigue el nuevo orden

    # ------------------------------------------------------------------ aceptar
    def _ok(self):
        ok, warn, err = self._validar()
        if err:
            self._pintar()
            return
        if warn and not preguntar(self, "Avisos", f"{warn} comprobante(s) tienen aviso (en amarillo).\n\n"
                                  "¿Enviar igual?", alerta=True):
            return
        self.resultado = [(d["it"], self.filas_sec[self.grupos[d["g"]]["fila"]]["llave"], int(d["num"]),
                           d.get("cj") or self.grupos[d["g"]]["clave"]) for d in self.datos]
        self.fila_def = next((g["fila"] for g in self.grupos.values() if g["fila"]), "")
        self.accept()


# ======================================================================= editor SQL (colores tipo SSMS, formato)
class _ResaltaSQL(QSyntaxHighlighter):
    """Colores de SQL con los mismos tokens que el formateador: reservadas, logicos, funciones, sys., textos..."""

    def __init__(self, doc):
        super().__init__(doc)
        self.recolorear()

    def recolorear(self):
        oscuro = QColor(T()["canvas"]).lightness() < 128
        pal = ({"kw": "#569CD6", "log": "#9AA4B2", "fn": "#D58BE0", "sis": "#4EC9B0", "str": "#E39A7A",
                "com": "#6A9955", "op": "#9AA4B2", "num": "#B5CEA8"} if oscuro else
               {"kw": "#0000FF", "log": "#808080", "fn": "#C000C0", "sis": "#008000", "str": "#D00000",
                "com": "#008000", "op": "#808080", "num": "#1F2A37"})
        self.fmt = {}
        for k, c in pal.items():
            f = QTextCharFormat()
            f.setForeground(QColor(c))
            if k == "com":
                f.setFontItalic(True)
            self.fmt[k] = f
        self.rehighlight()

    def highlightBlock(self, txt):
        self.setCurrentBlockState(0)
        ini = 0
        if self.previousBlockState() == 1:              # sigue un comentario /* ... */ de renglones anteriores
            fin = txt.find("*/")
            if fin < 0:
                self.setFormat(0, len(txt), self.fmt["com"])
                self.setCurrentBlockState(1)
                return
            ini = fin + 2
            self.setFormat(0, ini, self.fmt["com"])
        resto = txt[ini:]
        for m in SQL_TOKEN_RE.finditer(resto):
            c = _clase_sql(m, resto)
            if c:
                self.setFormat(ini + m.start(), m.end() - m.start(), self.fmt[c])
            if m.lastgroup == "com" and m.group().startswith("/*") and not m.group().endswith("*/"):
                self.setCurrentBlockState(1)


class EditorSQL(EditorJSON):
    """Editor de la consulta: números de línea, colores tipo SSMS, Tab = 4 espacios, Ctrl+Shift+F formatea."""

    def __init__(self):
        super().__init__()
        self.resaltador.setDocument(None)
        self.resaltador = _ResaltaSQL(self.document())
        QShortcut(QKeySequence("Ctrl+Shift+F"), self, self.formatear, context=Qt.ShortcutContext.WidgetShortcut)

    def formatear(self):
        """Formatea todo (o solo lo seleccionado). Un solo Ctrl+Z lo deshace; no cuenta como consulta del usuario."""
        cur = self.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.SelectionType.Document)
        original = cur.selection().toPlainText()
        if not original.strip():
            return
        nuevo = formatear_sql(original)
        if nuevo == original:
            return
        doc = self.document()
        modificado = doc.isModified()
        cur.beginEditBlock()
        cur.insertText(nuevo)
        cur.endEditBlock()
        doc.setModified(modificado)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Tab and not self.isReadOnly():
            self.insertPlainText("    ")
            return
        super().keyPressEvent(e)


# ======================================================================= seccion plegable
class Plegable(QFrame):
    """Tarjeta con titulo que se pliega: plegada muestra un resumen de una línea (clic para abrir)."""

    def __init__(self, titulo, resumen=None, al_cambiar=None):
        super().__init__(objectName="tarjeta")
        self.titulo, self.resumen, self.al_cambiar = titulo, resumen, al_cambiar
        self.abierta = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(8)
        self.b = QPushButton(objectName="plegar")
        self.b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b.setToolTip("Clic: plegar / desplegar esta seccion")
        self.b.clicked.connect(lambda _=False: self.alternar())
        self.lbl = QPushButton(objectName="plano")
        self.lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl.clicked.connect(lambda _=False: self.alternar(True))
        self.lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl.setStyleSheet("text-align: left;")
        cab = QHBoxLayout()
        cab.setSpacing(10)
        cab.addWidget(self.b)
        cab.addWidget(self.lbl, 1)
        lay.addLayout(cab)
        self.cuerpo = QWidget()
        self.cl = QVBoxLayout(self.cuerpo)
        self.cl.setContentsMargins(0, 0, 0, 0)
        self.cl.setSpacing(8)
        lay.addWidget(self.cuerpo)
        self._rotular()

    def _rotular(self):
        self.b.setText(("▾  " if self.abierta else "▸  ") + self.titulo.upper())
        self.lbl.setVisible(not self.abierta)
        self.refrescar_resumen()

    def refrescar_resumen(self):
        if not self.abierta and self.resumen:
            try:
                self.lbl.setText(self.resumen())
            except Exception:
                self.lbl.setText("")

    def alternar(self, abrir=None, auto=False):
        abrir = (not self.abierta) if abrir is None else abrir
        if abrir == self.abierta:
            return
        self.abierta = abrir
        self.cuerpo.setVisible(abrir)
        self._rotular()
        if abrir and ST:
            ST.fundir(self.cuerpo)
        if self.al_cambiar and not auto:
            self.al_cambiar(abrir)


# ======================================================================= configurar SP de info del comprobante
class DialogoSP(Dialogo):
    """Configura el SP de info del comprobante del cliente: base, SP, que dato recibe y que columna del resultado es
    el emisor, el establecimiento, el punto y el tipo. Sirve para cualquier país: nada viene fijo."""

    def __init__(self, app, valor_prueba=""):
        super().__init__(app, "SP de info del comprobante",
                         "Opcional. Es el SP del cliente que arma el comprobante; cada cliente y país tiene el suyo. "
                         "Se ejecuta solo para leer (todo se deshace) y de su resultado salen el emisor, el "
                         "establecimiento y el punto de cada comprobante: se ven en la lista y deciden el consecutivo "
                         "al asignar secuenciales.")
        self.setMinimumWidth(760)
        self.setMinimumHeight(660)
        self.app, self.guardado = app, False
        spc = app.s.get("sp_info") or {}
        self.cols = []
        bases = [app.cb_db.itemText(i) for i in range(app.cb_db.count())]
        self.cb_base = combo(24, ayuda="Base donde vive el SP")
        poner_items(self.cb_base, [""] + bases, spc.get("base", ""))
        self.cb_base.textActivated.connect(lambda _: self._listar())
        self.cb_sp = combo(36, editable=True, ayuda="Escribe para filtrar; los que parecen de info del comprobante "
                                                    "salen primero")
        self.cb_sp.setCurrentText(spc.get("sp", ""))
        self.cb_sp.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.cb_sp.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.cb_param = combo(valores=[t for t, _ in PARAMS_SP],
                              ayuda="Que dato de cada comprobante se le pasa al SP como parametro")
        self.cb_param.setCurrentText(next((t for t, v in PARAMS_SP if v == spc.get("param")), PARAMS_SP[0][0]))
        self.lay.addWidget(seccion("1 · Cual SP"))
        self.lay.addWidget(flujo(par("Base", self.cb_base), par("SP", self.cb_sp), par("Recibe", self.cb_param)))
        self.lbl_lista = etiqueta("", ajustar=True)
        self.lay.addWidget(self.lbl_lista)

        self.lay.addWidget(seccion("2 · Probar con un comprobante"))
        self.e_valor = campo(valor_prueba, 180, ayuda="Valor que recibe el SP (se llena con el comprobante "
                                                      "seleccionado en la lista, si es de la BD)")
        self.lay.addWidget(flujo(par("Valor", self.e_valor),
                                 boton("Probar SP", "secundario", self.probar, "Ejecuta el SP solo para leer")))
        self.lbl_prueba = etiqueta("", ajustar=True)
        self.lay.addWidget(self.lbl_prueba)

        self.lay.addWidget(seccion("3 · Que columna es cada dato"))
        self.lay.addWidget(etiqueta("'(automatico)' la reconoce por el nombre. Si el SP no trae un dato, elige "
                                    "'(no viene)'. Prueba el SP para ver sus columnas.", "suave", ajustar=True))
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.mapa, self.vistas = {}, {}
        for r, (campo_, nombre, _) in enumerate(CAMPOS_SP):
            cb = combo(26)
            poner_items(cb, [SP_AUTO, SP_NO] + ([spc["mapa"][campo_]] if (spc.get("mapa") or {}).get(campo_)
                                                and spc["mapa"][campo_] not in (SP_AUTO, SP_NO) else []),
                        (spc.get("mapa") or {}).get(campo_, SP_AUTO))
            cb.textActivated.connect(lambda _: self._vista())
            v = etiqueta("", "conteo")
            g.addWidget(etiqueta(nombre), r, 0)
            g.addWidget(cb, r, 1)
            g.addWidget(v, r, 2)
            self.mapa[campo_], self.vistas[campo_] = cb, v
        g.setColumnStretch(2, 1)
        self.lay.addLayout(g)
        self.fila_prueba = {}
        self.pie.addWidget(boton("No usar SP", "plano", self.quitar, "El emisor y el punto salen de la tabla de "
                                                                      "tramas y del JSON"))
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cancelar", "secundario", self.reject))
        b = boton("Guardar", "primario", self.guardar)
        b.setDefault(True)
        self.pie.addWidget(b)
        self.cerrar_pie()
        if self.cb_base.currentText():
            self._listar()

    def _listar(self):
        base = self.cb_base.currentText()
        if not (self.app.conn and base):
            return
        pintar(self.lbl_lista, f"Leyendo los SP de {base}...")
        conn = dict(self.app.conn)

        def fin(sps, err):
            if err:
                pintar(self.lbl_lista, f"No se pudieron listar los SP: {mensaje_sql(err)}", "bad")
                return
            actual = self.cb_sp.currentText()
            pref = [x for x in sps if "info" in x.lower() and "comprobante" in x.lower()]
            self.cb_sp.blockSignals(True)
            self.cb_sp.clear()
            self.cb_sp.addItems(pref + [x for x in sps if x not in pref])
            self.cb_sp.setCurrentText(actual)
            self.cb_sp.blockSignals(False)
            pintar(self.lbl_lista, f"{len(sps)} SP en {base}" + (f" · {len(pref)} parecen de info del comprobante "
                                                                  "(salen primero)" if pref else ""), "muted")
        correr_en_hilo(self, lambda: listar_procedimientos(conn, base), fin)

    def _mapa(self):
        return {c: cb.currentText() for c, cb in self.mapa.items()}

    def _vista(self):
        for campo_, v in self.vistas.items():
            col = columna_sp(self.cols, campo_, self._mapa()) if self.cols else ""
            pintar(v, (f"{col} = {self.fila_prueba.get(col, '')}" if col else "no se encontró") if self.cols else "",
                   "ok" if col else "warn")

    def probar(self):
        base, sp, valor = self.cb_base.currentText(), self.cb_sp.currentText().strip(), self.e_valor.text().strip()
        if not (self.app.conn and base and sp and valor):
            pintar(self.lbl_prueba, "Conéctate y elige base, SP y un valor para probar.", "warn")
            return
        pintar(self.lbl_prueba, f"Ejecutando {sp} {valor} (solo lectura)...")
        conn = dict(self.app.conn)

        def fin(res, err):
            if err:
                pintar(self.lbl_prueba, f"El SP fallo: {mensaje_sql(err)}", "bad")
                return
            if not res:
                pintar(self.lbl_prueba, f"El SP no devolvio filas para {valor}.", "warn")
                return
            self.cols, self.fila_prueba = res["columnas"], res["fila"]
            for campo_, cb in self.mapa.items():
                poner_items(cb, [SP_AUTO, SP_NO] + self.cols, cb.currentText())
            pintar(self.lbl_prueba, f"Listo: {len(self.cols)} columnas en el primer resultado (se deshizo todo).", "ok")
            self._vista()
        correr_en_hilo(self, lambda: sp_info_comprobante(conn, base, sp, valor, self._mapa()), fin)

    def quitar(self):
        self.app.s["sp_info"] = {}
        self.guardado = True
        self.accept()

    def guardar(self):
        sp = self.cb_sp.currentText().strip()
        if sp and not re.fullmatch(r"[\w\.\[\]]+", sp):
            pintar(self.lbl_lista, "Nombre de SP no valido.", "bad")
            return
        param = next((v for t, v in PARAMS_SP if t == self.cb_param.currentText()), "id")
        self.app.s["sp_info"] = {"base": self.cb_base.currentText(), "sp": sp, "param": param, "mapa": self._mapa()}
        self.guardado = True
        self.accept()

# ======================================================================= ventana principal
class Ventana(QMainWindow):
    # primero lo que sirve para decidir; el resto se ve con la barra horizontal
    COLS = ("fuente_vis", "folio", "bill", "emisor_vis", "est_vis", "punto_vis", "validacion", "comprobante",
            "fecha_bd", "envio", "reserva", "cliente", "total", "fecha_doc", "origen_txt")
    TITULOS = ("Fuente", "Folio", "Bill", "Emisor", "Est.", "Punto", "Validación BD", "Comprobante en BD",
               "Fecha en BD", "Envío", "Reserva", "Cliente", "Total", "Fecha doc", "Origen (archivo / base)")
    ANCHOS = (96, 86, 72, 90, 56, 64, 240, 150, 140, 110, 90, 180, 80, 140, 220)
    MONO = ("folio", "bill", "emisor_vis", "est_vis", "punto_vis", "comprobante", "fecha_bd", "reserva", "total",
            "fecha_doc")

    def __init__(self):
        super().__init__()
        self.s = cargar_settings()
        _TEMA[0] = CLARO if self.s.get("tema") == "claro" else OSCURO
        self.tema = T()
        self.setWindowTitle(f"{APP_TITULO}  v{APP_VERSION}")
        self.setMinimumSize(720, 520)
        self.conn = None            # {servidor, win_auth, usuario, clave} solo en memoria
        self.columnas, self._columnas_de = [], None
        self.filas, self.por_iid, self.resultados = [], {}, []
        self.cliente = None
        self.enviando = False
        self.detener = threading.Event()
        self.carpeta_log = None
        self.sec_info = None        # llave / valor / extras de la tabla elegida
        self.sec_copia = None       # {"conn","base","tabla","copia","info"} pendiente de restaurar
        self._sql_ref = None        # (base, tabla) a la que apunta la consulta del editor
        self._orden = (None, False)
        self.logs = [p for p in self.s.get("logs", []) if p] or \
            ([self.s["ultimo_log"]] if self.s.get("ultimo_log") else [])
        self.carpetas_json = [p for p in self.s.get("carpetas_json", []) if p]
        self.item_edit, self._edit_cargado, self._ed_win = None, "", None
        self._ctx_aumento = None
        self._orient = None

        raiz = QWidget(objectName="raiz")
        self.scroll = QScrollArea(objectName="raiz")       # en pantallas bajas aparece la barra en vez de apretar
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setWidget(raiz)
        self.setCentralWidget(self.scroll)
        col = QVBoxLayout(raiz)
        col.setContentsMargins(22, 14, 22, 10)
        col.setSpacing(10)
        self._menu()
        col.addWidget(self._cabecera())
        raya = QFrame(objectName="raya")
        raya.setFixedHeight(1)
        col.addWidget(raya)
        col.addWidget(self._paso_conexion())
        col.addWidget(self._paso_busqueda())
        self.partidor = partidor = QSplitter(Qt.Orientation.Horizontal)
        partidor.setHandleWidth(10)
        partidor.addWidget(self._paso_lista())
        partidor.addWidget(self._pestanas())
        partidor.setStretchFactor(0, 3)
        partidor.setStretchFactor(1, 2)
        partidor.setSizes([900, 560])
        partidor.setChildrenCollapsible(False)
        partidor.setMinimumHeight(380)
        col.addWidget(partidor, 1)
        col.addLayout(self._pie())

        self.aviso = ST.aviso(self.scroll, lambda: self.tema) if ST else None
        self.bomba = QTimer(self)
        self.bomba.timeout.connect(self._bombear_ui)
        self.bomba.start(30)
        QShortcut(QKeySequence("Ctrl+K"), self, self.abrir_conexion)
        QShortcut(QKeySequence("F5"), self, self.buscar_bd)
        QShortcut(QKeySequence("Ctrl+R"), self, self.kit_remoto)
        QShortcut(QKeySequence("Ctrl+T"), self, self.consultar_api)
        QShortcut(QKeySequence("Ctrl+Return"), self.txt_sql, lambda: self.buscar_bd(),
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Space"), self.tv, self._espacio_tree, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Ctrl+S"), self.t_editar, lambda: self.guardar_edicion(),
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("Ctrl+Shift+F"), self.json_edit, self.formatear_edicion,
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("F11"), self.t_editar, self._alternar_completo,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("Delete"), self.lb_logs, self._quitar_logs, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Delete"), self.lb_carpetas, self._quitar_carpetas,
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Ctrl+A"), self.tv, lambda: self.marcar_todos(True),
                  context=Qt.ShortcutContext.WidgetShortcut)

        self.aplicar_tema(primera=True)
        self._cambiar_modo_busqueda()
        self._refrescar_api()
        self._refrescar_tree()
        self._toggle_sec(silencioso=True)
        self._refrescar_pill_sec()
        self._contar_valores()
        self._estado_edicion()
        for cual in ("sec1", "sec2"):                 # se recuerda que secciones dejo plegadas
            if (self.s.get("plegado") or {}).get(cual) is False:
                getattr(self, cual).alternar(False, auto=True)
        self._tamano_inicial()

    # ------------------------------------------------------------ hilos y estado
    def _bombear_ui(self):
        """Ejecuta en el hilo de la UI lo que dejaron los hilos de trabajo."""
        for _ in range(200):
            try:
                fn, args = _COLA_UI.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception as ex:
                registrar_error(f"Error en {getattr(fn, '__name__', fn)}", ex)
                try:
                    self._status(f"Error interno: {ex} (ver reprocesador_errores.log)", "bad")
                except Exception:
                    pass

    def _status(self, texto, tono="ink"):
        pintar(self.estado, texto, "muted" if tono == "ink" else tono)

    def _avisar(self, texto, tono="bien"):
        if self.aviso:
            self.aviso.mostrar(texto, tono)

    def _tamano_inicial(self):
        p = QApplication.primaryScreen()
        libre = p.availableGeometry() if p else None
        if not libre:
            self.resize(1440, 900)
            return
        self.resize(min(1500, libre.width() - 40), min(940, libre.height() - 60))
        self.move(libre.center() - self.rect().center())
        self._maximizar = libre.height() <= 900 or libre.width() < 1400

    # ------------------------------------------------------------ construccion
    def _menu(self):
        m = self.menuBar()

        def menu(titulo, entradas):
            mm = m.addMenu(titulo)
            for e in entradas:
                if e is None:
                    mm.addSeparator()
                else:
                    mm.addAction(e[0]).triggered.connect(lambda _=False, fn=e[1]: fn())
            return mm
        menu("Archivo", (("Conectar a SQL Server...\tCtrl+K", self.abrir_conexion),
                         ("Cargar mySatcom.config...", self.cargar_config_manual),
                         ("Abrir export de SSMS (sin BD)...", self.abrir_archivo), None,
                         ("Exportar JSON de todos los listados...", self.exportar_todas),
                         ("Exportar log de envío (CSV)...", self.exportar_log_csv), None,
                         ("Salir", self.close)))
        menu("Configuración", (("SP de info del comprobante (emisor / punto)...", self.configurar_sp),
                               ("Qué estado es 'procesado' y cuál 'error'...", self.configurar_estados),
                               ("API: endpoint y credenciales...", self.abrir_api),
                               ("Olvidar credenciales guardadas del API", self._olvidar_credenciales), None,
                               ("Cambiar tema claro / oscuro", self.cambiar_tema)))
        menu("Herramientas", (("Probar conexión de la BD", self.probar_bd), ("Probar conexión del API", self.probar_api),
                              None, ("Desofuscar tramas...", self.abrir_pegar_tramas),
                              ("Editor JSON en pantalla completa\tF11", self.abrir_editor_completo),
                              ("Kit remoto (sin pasar archivos)...\tCtrl+R", self.kit_remoto),
                              ("Costa Rica: reemisión con consecutivo nuevo...", self.costa_rica),
                              ("Traer tramas desde el API...\tCtrl+T", self.consultar_api)))
        menu("Ayuda", (("Cómo se usa (paso a paso)", self.ayuda_pasos), ("Acerca de...", self.acerca_de)))

    def _cabecera(self):
        caja = QWidget()
        self.cab_box = h = QBoxLayout(QBoxLayout.Direction.LeftToRight, caja)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(14)
        tit = QVBoxLayout()
        tit.setSpacing(2)
        tit.addWidget(QLabel("Reprocesador de tramas", objectName="titulo"))
        self.lbl_sub = QLabel("Busca, revisa, edita y reenvía tramas FLIP / OPERA Cloud al API de mySatcom",
                              objectName="suave")
        self.lbl_sub.setWordWrap(True)
        tit.addWidget(self.lbl_sub)
        h.addLayout(tit, 1)
        self._hdr_extra = []                           # se ocultan en ventanas angostas (los estados quedan)

        def grupo(nombre, al_clic, ayuda_pill, probar=None, ayuda_probar=""):
            g = QWidget()
            v = QVBoxLayout(g)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(4)
            v.addWidget(QLabel(nombre, objectName="dimension"))
            pill = boton("", "pildora", al_clic, ayuda_pill)
            filas = [pill]
            if probar:
                b = boton("Probar", "plano", probar, ayuda_probar)
                self._hdr_extra.append(b)
                filas.append(b)
            v.addLayout(fila(*filas, espacio=4))
            return g, pill

        g1, self.pill_bd = grupo("BD", self.abrir_conexion, "Clic: conectar o cambiar de instancia (Ctrl+K)",
                                 self.probar_bd, "Prueba la conexión, el usuario y el permiso de lectura de la tabla")
        g2, self.pill_sec = grupo("SECUENCIALES", self._abrir_cambiar_sec,
                                  "Estado de la proteccion de secuenciales. Clic: cambiar la tabla")
        g3, self.pill_api = grupo("API", self.abrir_api, "Clic: configurar URL, autenticación y credenciales",
                                  self.probar_api, "Prueba que el API responda y, en Bearer, que el login funcione "
                                                   "(no envia nada)")
        self._pildora(self.pill_bd, "Sin conexión", "mal")
        self.b_tema = boton("", "secundario", self.cambiar_tema)
        extras = [self.b_tema]
        if ST:
            extras.append(ST.boton_animacion(lambda _: ST.pulir(self, tema=self.tema)))
        self.cab_estados = flujo(g1, g2, g3, *extras, h=16, v=8)
        h.addWidget(self.cab_estados, 0)
        return caja

    def _pildora(self, b, texto, estado=""):
        b.setText(texto)
        nombre = {"ok": "pildoraOk", "mal": "pildoraMal"}.get(estado, "pildora")
        if b.objectName() != nombre:
            b.setObjectName(nombre)
            b.style().unpolish(b)
            b.style().polish(b)

    def _paso_conexion(self):
        self.sec1 = caja = Plegable("1 · Conexión y tablas", self._resumen_sec1,
                                    lambda a: self._guardar_plegado("sec1", a))
        lay = caja.cl
        self.cb_db = combo(26, ayuda="Base donde estan las tramas (ej. sat_logging_24_11_2026). Cambia segun el dia.")
        self.cb_db.textActivated.connect(lambda _: self.cargar_tablas())
        self.cb_tabla = combo(26, ayuda="Tabla con la columna de la trama (ej. dbo.log_tramas_flip). También se usa "
                                        "para validar si un comprobante ya fue procesado.")
        self.cb_tabla.textActivated.connect(lambda _: self.cargar_columnas())
        self.btn_avanzado = boton("Avanzado ▾", "plano", self._toggle_avanzado,
                                  "Columna de la trama, significado de los estados y SP de info del comprobante")
        lay.addWidget(flujo(par("Base de tramas", self.cb_db), par("Tabla", self.cb_tabla),
                            boton("Recargar", "secundario", self.cargar_tablas, "Volver a leer bases y tablas"),
                            self.btn_avanzado))
        self.lbl_ctx = etiqueta("", ajustar=True)
        pintar(self.lbl_ctx, "Conéctate para ver las bases (clic en la píldora BD o Ctrl+K).")
        lay.addWidget(self.lbl_ctx)

        self.f_avanzado = QWidget()
        va = QVBoxLayout(self.f_avanzado)
        va.setContentsMargins(0, 0, 0, 0)
        va.setSpacing(6)
        self.cb_col = combo(16)
        self.cb_col.textActivated.connect(lambda _: self._sincronizar_sql())
        self.lbl_sp = etiqueta("", "conteo")
        self.lbl_sp.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        va.addWidget(flujo(par("Columna trama", self.cb_col),
                           boton("Estados...", "secundario", self.configurar_estados,
                                 "Que valores de la columna estado significan 'procesado OK' y cuales 'error'"),
                           boton("SP de info...", "secundario", self.configurar_sp,
                                 "SP del cliente que dice el emisor, establecimiento y punto de cada comprobante")))
        va.addWidget(self.lbl_sp)
        self.f_avanzado.hide()
        lay.addWidget(self.f_avanzado)

        self.chk_proteger = QCheckBox("Proteger secuenciales")
        self.chk_proteger.setChecked(bool(self.s["proteger_sec"]))
        self.chk_proteger.setToolTip("Antes de enviar copia la tabla de secuenciales y al terminar devuelve los "
                                     "números como estaban")
        self.chk_proteger.clicked.connect(lambda _=False: self._toggle_sec())
        self.lbl_sec_tabla = etiqueta("", "suave")
        self.btn_cambiar_sec = boton("Cambiar ▾", "plano", self._abrir_cambiar_sec, "Elegir otra base/tabla de secuenciales")
        lay.addWidget(flujo(self.chk_proteger, self.lbl_sec_tabla, self.btn_cambiar_sec,
                            boton("Ver secuenciales", "secundario", self.ver_secuenciales,
                                  "Muestra donde va cada secuencial, para revisarlo antes y después de enviar"),
                            boton("Restaurar desde copia...", "secundario", self.restaurar_manual,
                                  "Elegir una copia guardada y devolver los secuenciales a como estaban")))
        self.lbl_sec = etiqueta("", ajustar=True)
        lay.addWidget(self.lbl_sec)
        self.cb_sec_db = combo(26)
        self.cb_sec_db.textActivated.connect(lambda _: self.cargar_tablas_sec())
        self.cb_sec_tabla = combo(26)
        self.cb_sec_tabla.textActivated.connect(lambda _: (self._rotular_sec(), self.cargar_info_sec()))
        self.f_sec_cambiar = flujo(par("Base de secuenciales", self.cb_sec_db), par("Tabla", self.cb_sec_tabla))
        self.f_sec_cambiar.hide()
        lay.addWidget(self.f_sec_cambiar)
        self._rotular_sp()
        return caja

    def _paso_busqueda(self):
        self.sec2 = caja = Plegable("2 · Buscar comprobantes", self._resumen_sec2,
                                    lambda a: self._guardar_plegado("sec2", a))
        lay = caja.cl
        # fila de origen: de donde se reprocesa + como se busca
        self.grupo_fuente = QButtonGroup(self)
        self.b_bd = boton("BD", "opcion", ayuda="Tramas guardadas en la tabla de tramas de la BD")
        self.b_log = boton("Log de OPERA", "opcion", ayuda="JSON dentro de los logs de OPERA (cuando no quedaron en la BD)")
        self.b_manual = boton("JSON / trama manual", "opcion", ayuda="Archivos JSON de carpetas o tramas pegadas")
        for i, b in enumerate((self.b_bd, self.b_log, self.b_manual)):
            b.setCheckable(True)
            self.grupo_fuente.addButton(b, i)
        self.b_bd.setChecked(True)
        self.grupo_fuente.idClicked.connect(lambda _: self._cambiar_modo_busqueda())
        self.f_modo_bd = QWidget()
        self.grupo_modo = QButtonGroup(self)
        self.b_filtros = boton("Por valores", "opcion")
        self.b_sql = boton("Consulta SQL", "opcion")
        for i, b in enumerate((self.b_filtros, self.b_sql)):
            b.setCheckable(True)
            self.grupo_modo.addButton(b, i)
        self.b_filtros.setChecked(True)
        self.grupo_modo.idClicked.connect(lambda _: self._cambiar_modo_busqueda())
        self.f_modo_bd.setLayout(fila(etiqueta("Buscar", "suave"), self.b_filtros, self.b_sql))
        lay.addWidget(flujo(par("Reprocesar desde", fila_w(self.b_bd, self.b_log, self.b_manual)), self.f_modo_bd,
                            boton("Traer del API", "plano", self.consultar_api,
                                  "Busca tramas por bill, comprobante, emisor o fecha en el historial de mySatcom "
                                  "(consultaTramasFiltro), sin SQL (Ctrl+T)"),
                            boton("Kit remoto", "plano", self.kit_remoto,
                                  "Scripts para reprocesar en un servidor al que entras por BeyondTrust, Zoho Assist o "
                                  "AnyDesk sin poder pasar archivos (Ctrl+R)"), h=18))
        self.cuerpo_busqueda = cuerpo = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        cuerpo.setSpacing(16)
        lay.addLayout(cuerpo)
        self.pila_busqueda = QStackedWidget()
        cuerpo.addWidget(self.pila_busqueda, 1)

        # 0 · por valores
        pf = QWidget()
        self.box_valores = bv = QBoxLayout(QBoxLayout.Direction.LeftToRight, pf)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(18)
        izq = QVBoxLayout()
        izq.setSpacing(6)
        self.cb_campo = combo(valores=[c[0] for c in CAMPOS_BUSQUEDA],
                              ayuda="Columna de la tabla de tramas donde se buscan los valores")
        self.cb_coinc = combo(valores=MODOS_COINCIDENCIA,
                              ayuda="Automática: exacta; para número de comprobante sin guiones busca 'termina en' "
                                    "(000145098 encuentra 001-001-000145098).\nTermina en / Contiene: búsqueda parcial.")
        izq.addWidget(flujo(par("Buscar por", self.cb_campo), par("Coincidencia", self.cb_coinc)))
        self.txt_comp = editor(ajustar=True, alto=64)
        self.txt_comp.setToolTip("Uno o varios valores separados por coma, espacio o salto de línea.\n"
                                 "Ej: 0092199123,413414134,143414134\nRango: 244046..244078, 244046..78 o 244046 hasta 78 (solo arma la lista).\n"
                                 "Vacio = todos (con los demás filtros).")
        self.txt_comp.setPlaceholderText("Pega aquí los valores (coma, espacio o salto de línea) o un rango: 244046..78. "
                                         "Vacío = todos")
        self.txt_comp.textChanged.connect(self._contar_valores)
        izq.addWidget(self.txt_comp)
        self.lbl_valores = etiqueta()
        izq.addWidget(self.lbl_valores)
        # nuevo 2.9.4: rango rápido (solo escribe el rango en el cuadro; la búsqueda sigue siendo la de siempre)
        self.e_rg_pref = campo(ancho=130, ayuda="Parte fija del número (ej. 2440 o 002-001-0002440). Puede ir vacía si "
                                                "pones los números completos en Desde y Hasta.")
        self.e_rg_desde = campo(ancho=90, ayuda="Primer número (ej. 46, o el número completo 244046)")
        self.e_rg_hasta = campo(ancho=90, ayuda="Último número, incluido (ej. 78)")
        self.e_rg_pref.setPlaceholderText("2440")
        self.e_rg_desde.setPlaceholderText("46")
        self.e_rg_hasta.setPlaceholderText("78")
        izq.addWidget(flujo(par("Rango rápido · prefijo", self.e_rg_pref), par("desde", self.e_rg_desde),
                            par("hasta", self.e_rg_hasta),
                            boton("Poner rango", "plano", self._poner_rango,
                                  "Escribe el rango en el cuadro de valores (ej. 244046..244078). Solo arma la lista: "
                                  "no busca ni envía nada.")))
        bv.addLayout(izq, 3)
        self.e_emisor = campo(ancho=110, ayuda="Solo un emisor (opcional)")
        self.e_desde = campo(ancho=110, ayuda="Fecha IN desde (aaaa-mm-dd). 'Hoy' llena las dos fechas.")
        self.e_hasta = campo(ancho=110, ayuda="Fecha IN hasta, incluida (aaaa-mm-dd)")
        self.e_desde.setPlaceholderText("aaaa-mm-dd")
        self.e_hasta.setPlaceholderText("aaaa-mm-dd")
        self.e_top = campo(self.s["top"], 80, ayuda="Tope de filas a traer")
        self.cb_estado = combo(valores=ESTADOS_FILTRO,
                               ayuda="Pendientes = sin estado. 'Todos' trae también los procesados (salen como posible duplicado)")
        der = flujo(par("Desde", self.e_desde), par("Hasta", self.e_hasta), boton("Hoy", "plano", self._hoy, "Desde y hasta = hoy"),
                    par("Estado", self.cb_estado), par("Id emisor", self.e_emisor), par("Max. filas", self.e_top))
        bv.addWidget(der, 2)
        self.pila_busqueda.addWidget(pf)

        # 1 · logs de OPERA (varios)
        pl = QWidget()
        vl = QVBoxLayout(pl)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(6)
        vl.addWidget(flujo(etiqueta("Archivos de log de OPERA", "conteo"),
                           boton("+ Añadir...", "secundario", self._elegir_log,
                                 "Agregar uno o varios archivos de log (se pueden elegir varios a la vez)"),
                           boton("Quitar", "plano", self._quitar_logs, "Quita de la lista los archivos seleccionados (Supr)")))
        self.lb_logs = QListWidget()
        self.lb_logs.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.lb_logs.setFixedHeight(76)
        vl.addWidget(self.lb_logs)
        self.e_log_filtro = campo(ayuda="Opcional. Varios separados por coma: 2120180,158333,424327484. Vacío = todos los JSON.")
        self.e_log_filtro.setPlaceholderText("vacío = todos los JSON")
        self.e_log_filtro.setMinimumWidth(200)
        vl.addWidget(par("Solo folio / bill / reserva", self.e_log_filtro))
        self.lbl_log = etiqueta("", ajustar=True)
        pintar(self.lbl_log, "Agrega uno o varios logs y presiona 'Leer logs'. Nada se envía solo.")
        self.lbl_log.setToolTip("Se listan TODOS los JSON con DocumentInfo de los logs elegidos. Cada uno se compara con "
                                "las tramas de la tabla de '1 · Conexión y tablas' (folio = id_externo) para avisar si es "
                                "un posible duplicado. Los marcados se conservan si luego buscas en la BD.")
        vl.addWidget(self.lbl_log)
        vl.addStretch(1)
        self.pila_busqueda.addWidget(pl)

        # 2 · consulta SQL
        ps = QWidget()
        vs = QVBoxLayout(ps)
        vs.setContentsMargins(0, 0, 0, 0)
        self.txt_sql = EditorSQL()
        self.txt_sql.setFixedHeight(150)
        ref_guardada = self.s.get("ultima_sql_ref")
        if self.s.get("ultima_sql") and ref_guardada:
            self.txt_sql.setPlainText(self.s["ultima_sql"])
            self._sql_ref = tuple(ref_guardada)
            self.txt_sql.document().setModified(True)   # es una consulta del usuario: no se pisa, solo se ajusta el FROM
        else:
            self.txt_sql.setPlainText("-- Elige base, tabla y columna en '1 · Conexion y tablas': la consulta se arma sola")
            self.txt_sql.document().setModified(False)
        vs.addWidget(self.txt_sql)
        self.lbl_sql = etiqueta("", ajustar=True)
        pintar(self.lbl_sql, "Solo lectura (SELECT / WITH). Ctrl+Enter ejecuta.")
        self.lbl_sql.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        vs.addLayout(fila(boton("Formatear", "plano", lambda: self.txt_sql.formatear(),
                                "Ordena la consulta: una cláusula y una columna por renglón (Ctrl+Shift+F). Si "
                                "seleccionas un pedazo, solo formatea ese pedazo. Ctrl+Z deshace."),
                          boton("Copiar", "plano", self._copiar_sql, "Copia la consulta para pegarla en SSMS"),
                          self.lbl_sql, estirar=self.lbl_sql))
        self.pila_busqueda.addWidget(ps)

        # 3 · carga manual: JSON de carpetas / archivos o tramas pegadas (entran como MANUAL)
        pm = QWidget()
        vm = QVBoxLayout(pm)
        vm.setContentsMargins(0, 0, 0, 0)
        vm.setSpacing(6)
        vm.addWidget(flujo(etiqueta("Carpetas o archivos con JSON", "conteo"),
                           boton("+ Carpeta...", "secundario", self._elegir_carpeta_json,
                                 "Agregar una carpeta: se leen todos sus .json y .txt (puedes agregar varias)"),
                           boton("+ Archivos...", "secundario", self._elegir_archivos_json,
                                 "Agregar uno o varios archivos .json / .txt"),
                           boton("Quitar", "plano", self._quitar_carpetas, "Quita de la lista lo seleccionado (Supr)")))
        self.lb_carpetas = QListWidget()
        self.lb_carpetas.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.lb_carpetas.setFixedHeight(76)
        vm.addWidget(self.lb_carpetas)
        self.chk_subcarp = QCheckBox("Incluir subcarpetas")
        self.chk_subcarp.setToolTip("También lee los .json / .txt de las carpetas de adentro")
        self.chk_subcarp.setChecked(bool(self.s.get("json_subcarpetas", True)))
        vm.addWidget(flujo(self.chk_subcarp,
                           boton("Pegar tramas / JSON...", "secundario", self.abrir_pegar_tramas,
                                 "Pega una o varias tramas Base64 (o JSON): se desofuscan y se cargan a la lista como "
                                 "MANUAL")))
        self.lbl_manual = etiqueta("", ajustar=True)
        pintar(self.lbl_manual, "Agrega carpetas o archivos y presiona 'Cargar JSON', o pega tramas. Todo entra como "
                                "MANUAL; nada se envía solo.")
        vm.addWidget(self.lbl_manual)
        vm.addStretch(1)
        self.pila_busqueda.addWidget(pm)

        # acciones (derecha; en ventanas angostas bajan a lo ancho)
        self.btn_a_sql = boton("Filtros a SQL", "plano", self._filtros_a_sql,
                               "Convierte los filtros actuales en una consulta que puedes editar")
        self.btn_plantilla = boton("Plantilla", "plano", lambda: self._sincronizar_sql(forzar=True),
                                   "Consulta base de la tabla elegida en '1 · Conexión y tablas'")
        self.btn_limpiar_f = boton("Limpiar", "secundario", self._limpiar_busqueda)
        self.btn_buscar = boton("Buscar  (F5)", "primario", self.buscar_bd,
                                "Busca (o lee los logs / carga los JSON). Lo que ya tengas marcado se conserva.")
        self.acc_busqueda = flujo(self.btn_a_sql, self.btn_plantilla, self.btn_limpiar_f, self.btn_buscar)
        acc = QVBoxLayout()
        acc.addStretch(1)
        acc.addWidget(self.acc_busqueda, 0, Qt.AlignmentFlag.AlignRight)
        cuerpo.addLayout(acc)
        self._pintar_logs()
        self._pintar_carpetas()
        return caja

    def _paso_lista(self):
        caja, lay = tarjeta()
        lay.setContentsMargins(14, 12, 14, 12)
        lay.addWidget(seccion("3 · Revisar, marcar y enviar"))
        self.cb_f_fuente = combo(valores=FILTRO_FUENTE, ayuda="BD, LOG, MANUAL o editados")
        self.cb_f_valid = combo(valores=FILTRO_VALID, ayuda="Que dijo la comparacion con la BD")
        self.cb_f_envio = combo(valores=FILTRO_ENVIO, ayuda="Resultado del envío en esta sesión, o marcados")
        for cb in (self.cb_f_fuente, self.cb_f_valid, self.cb_f_envio):
            cb.textActivated.connect(lambda _: self._refrescar_tree())
        self.e_filtro = campo(ancho=150, ayuda="Busca en folio, bill, reserva, cliente, comprobante... (varios separados "
                                                 "por coma)")
        self.e_filtro.setPlaceholderText("Texto")
        self.e_filtro.setClearButtonEnabled(True)
        self.e_filtro.textChanged.connect(lambda _: self._refrescar_tree())
        lay.addWidget(flujo(par("Fuente", self.cb_f_fuente), par("Validación", self.cb_f_valid),
                            par("Envío", self.cb_f_envio), self.e_filtro,
                            boton("Limpiar filtros", "plano", self._limpiar_filtros_lista, "Quita los filtros de la lista")))
        self.lbl_conteo = QLabel("0 comprobantes", objectName="conteo")
        self.lbl_conteo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        b_quitar = boton("Quitar de la lista", "secundario", ayuda="Saca resultados de la lista (no borra nada de la BD ni del log)")
        mq = QMenu(b_quitar)
        for txt, crit in (("Resultados del log", "log"), ("Resultados de la BD", "bd"),
                          ("Resultados MANUAL (JSON / tramas pegadas)", "manual"), ("Los no marcados", "no_marcados"),
                          ("Los ya enviados OK", "enviados"), (None, None), ("Vaciar toda la lista...", "todo")):
            if txt is None:
                mq.addSeparator()
            else:
                mq.addAction(txt).triggered.connect(lambda _=False, c=crit: self._quitar(c))
        b_quitar.setMenu(mq)
        self.lbl_conteo.setWordWrap(True)
        lay.addWidget(self.lbl_conteo)
        self.btn_sp_lista = boton("Emisor / punto con el SP", "plano", self.consultar_sp_lista,
                                  "Ejecuta el SP de info (solo lectura) para los comprobantes de la BD de la lista y "
                                  "llena las columnas Emisor, Est. y Punto")
        lay.addWidget(flujo(boton("Marcar visibles", "secundario", lambda: self.marcar_todos(True),
                                  "Marca solo las filas que se ven con los filtros actuales (Ctrl+A)"),
                            boton("Desmarcar todo", "secundario", self._desmarcar_todo,
                                  "Quita todas las marcas (también las ocultas por filtros)"),
                            b_quitar, self.btn_sp_lista))

        self.pila_lista = QStackedWidget()
        self.tv = tabla(("",) + self.TITULOS, (38,) + self.ANCHOS)
        self.tv.horizontalHeader().setStretchLastSection(False)
        self.tv.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tv.horizontalHeader().sectionClicked.connect(self._clic_cabecera)
        self.tv.cellClicked.connect(self._click_tree)
        self.tv.itemSelectionChanged.connect(self.sel_tree)
        self.pila_lista.addWidget(self.tv)
        self.lbl_vacio = QLabel("", objectName="vacio", alignment=Qt.AlignmentFlag.AlignCenter)
        self.pila_lista.addWidget(self.lbl_vacio)
        lay.addWidget(self.pila_lista, 1)

        self.btn_detener = boton("Detener", "peligro", self.detener.set, "Detiene el envío después del comprobante actual")
        self.btn_detener.setEnabled(False)
        self.progreso = QProgressBar()
        self.progreso.setFixedWidth(150)
        self.progreso.setTextVisible(False)
        self.lbl_prog = etiqueta("", "suave")
        self.btn_env_all = boton("Enviar todos los listados", "secundario", lambda: self.iniciar_envio(False),
                                 "Solo en modo BD: todos los que se ven en la lista")
        self.btn_env_sec = boton("Asignar secuencial y enviar...", "secundario",
                                 lambda: self.iniciar_envio(True, manual=True),
                                 "Para los marcados: abre el grid para poner el secuencial de cada uno (a mano o por "
                                 "rango) y luego envia")
        self.btn_env_sel = boton("Enviar marcados (0)", "primario", lambda: self.iniciar_envio(True),
                                 "Abre la revisión de lo marcado antes de enviar (nada se envía sin confirmar)")
        self.progreso.setFixedWidth(120)
        lay.addWidget(flujo(self.btn_env_sel, self.btn_env_sec, self.btn_env_all, 8, self.btn_detener, self.progreso,
                            self.lbl_prog))                # la accion principal primero: siempre a la vista
        return caja

    def _pestanas(self):
        self.nb = QTabWidget()
        # detalle
        t1 = QWidget()
        v1 = QVBoxLayout(t1)
        v1.setContentsMargins(12, 12, 12, 12)
        self.f_resumen = QWidget()
        self.g_resumen = QGridLayout(self.f_resumen)
        self.g_resumen.setContentsMargins(0, 0, 0, 0)
        self.g_resumen.setHorizontalSpacing(10)
        self.g_resumen.setVerticalSpacing(3)
        v1.addWidget(self.f_resumen)
        self.lbl_det = etiqueta("", ajustar=True)
        v1.addWidget(self.lbl_det)
        self.e_buscar_json = campo(ayuda="Busca en el JSON y resalta las coincidencias")
        self.e_buscar_json.setPlaceholderText("Buscar en el JSON")
        self.e_buscar_json.returnPressed.connect(self.buscar_texto)
        self.e_buscar_json.setMinimumWidth(180)
        v1.addWidget(flujo(self.e_buscar_json, boton("Buscar", "plano", self.buscar_texto),
                           boton("Copiar", "plano", self.copiar), boton("Guardar JSON...", "secundario", self.guardar)))
        self.salida = EditorJSON(solo_lectura=True)     # mismos colores y números de línea que el editor
        v1.addWidget(self.salida, 1)
        self.nb.addTab(t1, "Detalle del comprobante")
        # editor del JSON (desofusca, edita, guarda y envia esa version)
        self.t_editar = t2 = QWidget()
        v2 = QVBoxLayout(t2)
        v2.setContentsMargins(12, 12, 12, 12)
        self.lbl_edit = etiqueta("Elige un comprobante de la lista", "conteo")
        self.lbl_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        v2.addLayout(fila(self.lbl_edit, boton("Pantalla completa", "plano", self.abrir_editor_completo,
                                               "Editor maximizado con colores, números de línea y buscar (F11)"),
                          estirar=self.lbl_edit))
        b_mas = boton("Mas ▾", "plano")
        self.menu_mas = QMenu(b_mas)
        self.menu_mas.addAction("Compactar (una línea)").triggered.connect(lambda _=False: self.compactar_edicion())
        self.menu_mas.addAction("Descartar cambios sin guardar").triggered.connect(lambda _=False: self.descartar_edicion())
        self.acc_original = self.menu_mas.addAction("Volver al JSON original")
        self.acc_original.triggered.connect(lambda _=False: self.volver_original())
        self.menu_mas.addSeparator()
        self.menu_mas.addAction("Ofuscar y copiar trama").triggered.connect(lambda _=False: self._ofuscar_y_copiar())
        self.menu_mas.addAction("Desofuscar trama del portapapeles").triggered.connect(
            lambda _=False: self._desofuscar_portapapeles())
        self.menu_mas.addAction("Copiar trama").triggered.connect(lambda _=False: self.copiar_trama())
        self.menu_mas.addSeparator()
        self.menu_mas.addAction("Limpiar el editor").triggered.connect(lambda _=False: self.limpiar())
        b_mas.setMenu(self.menu_mas)
        v2.addWidget(flujo(boton("Desofuscar...", "secundario", self.abrir_pegar_tramas,
                                 "Pega una o varias tramas Base64: las ves como JSON, las abres aquí o las cargas a la "
                                 "lista"),
                           boton("Ofuscar", "secundario", self.codificar_salida,
                                 "Convierte el JSON del editor en trama Base64 (para copiarla)"),
                           boton("Validar", "plano", self.validar_edicion, "Revisa el JSON (te dice línea y columna del error)"),
                           boton("Formatear", "plano", self.formatear_edicion,
                                 "Ordena la indentación del JSON (Ctrl+Shift+F)"),
                           b_mas, h=4))
        self.json_edit = EditorJSON()
        self.json_edit.textChanged.connect(self._estado_edicion)
        v2.addWidget(self.json_edit, 1)
        self.entrada = editor()                        # buffer interno de la trama (no se muestra)
        self.entrada.hide()
        self.btn_guardar_ed = boton("Guardar cambios", "primario", lambda: self.guardar_edicion(),
                                    "El comprobante queda con este JSON (y marcado): es lo que se envía al API (Ctrl+S)")
        self.lbl_edit_estado = etiqueta()
        v2.addWidget(flujo(self.btn_guardar_ed,
                           boton("Guardar y enviar", "secundario", lambda: self.guardar_edicion(enviar=True),
                                 "Guarda y abre la revisión de envío solo con este comprobante"),
                           self.lbl_edit_estado))
        self.nb.addTab(t2, "Editar JSON")
        # log de envio
        t3 = QWidget()
        v3 = QVBoxLayout(t3)
        v3.setContentsMargins(12, 12, 12, 12)
        self.log_txt = QTextEdit()
        self.log_txt.setReadOnly(True)
        v3.addWidget(flujo(boton("Exportar CSV...", "secundario", self.exportar_log_csv),
                           boton("Abrir carpeta de logs", "plano", self.abrir_carpeta_log),
                           boton("Limpiar", "plano", self.log_txt.clear)))
        v3.addWidget(self.log_txt, 1)
        self.nb.addTab(t3, "Log de envío")
        return self.nb

    def _pie(self):
        self.estado = QLabel("Listo", objectName="estado")
        self.estado.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return fila(self.estado, QLabel("Powered by: Julian Arroyave", objectName="firma"), estirar=self.estado)

    # ------------------------------------------------------------ tema
    def aplicar_tema(self, primera=False):
        _TEMA[0] = self.tema
        QApplication.instance().setStyleSheet(hoja_estilos(self.tema))
        self.b_tema.setText("Tema claro" if self.tema is OSCURO else "Tema oscuro")
        if ST:
            ST.pulir(self, tema=self.tema)
        for lbl in self.findChildren(QLabel):          # etiquetas pintadas con un tono: se repintan
            if hasattr(lbl, "_tono"):
                pintar(lbl, lbl.text(), lbl._tono)
        if not primera:
            self._refrescar_tree()
            self._marcar_hits()
            self._recolorear_log()
            for ed in self.findChildren(EditorJSON) + ([self.json_edit] if self._ed_win is not None else []):
                ed.recolorear()

    def cambiar_tema(self):
        self.tema = CLARO if self.tema is OSCURO else OSCURO
        self.s["tema"] = "oscuro" if self.tema is OSCURO else "claro"
        guardar_settings(self.s)
        self.aplicar_tema()

    def costa_rica(self):                          # nuevo 15/12/2026: pestaña «Costa Rica»
        d = getattr(self, "_cr", None)
        if d is not None and d.isVisible():
            d.raise_()
            d.activateWindow()
            return
        self._cr = DialogoCostaRica(self)

    def kit_remoto(self):
        d = getattr(self, "_kit", None)
        if d is not None and d.isVisible():
            d.raise_()
            d.activateWindow()
            return
        self._kit = DialogoKitRemoto(self)

    def ayuda_pasos(self):
        d = Dialogo(self, "Cómo se usa", "Cinco pasos. Nada se envía sin que lo confirmes.")
        d.setMinimumWidth(560)
        for n, (tit, txt) in enumerate((
                ("Conectar", "Clic en la píldora BD (Ctrl+K) o carga el mySatcom.config. Elige la base y la tabla de "
                             "tramas del dia."),
                ("Buscar", "En '2 · Buscar' elige de dónde: BD (por valores o SQL), logs de OPERA o JSON / tramas "
                           "pegadas. F5 busca. Sin acceso a SQL: 'Traer del API' (Ctrl+T) busca por bill, comprobante, "
                           "emisor o fecha en el historial de mySatcom."),
                ("Revisar", "En la lista: amarillo = posible duplicado, rojo = error. Emisor / Est. / Punto salen del SP "
                            "de info (Configuración) o de la trama. Marca con la casilla o Espacio."),
                ("Corregir (opcional)", "Pestaña 'Editar JSON': cambia lo que haga falta y Guardar (Ctrl+S). Se envia la "
                                        "version editada."),
                ("Enviar", "'Enviar marcados' revisa duplicados y secuenciales antes de enviar. 'Asignar secuencial y "
                           "enviar' deja elegir el número de cada comprobante.")), 1):
            d.lay.addWidget(etiqueta(f"{n}. {tit}", "conteo"))
            d.lay.addWidget(etiqueta(txt, "suave", ajustar=True))
        d.pie.addStretch(1)
        d.pie.addWidget(boton("Entendido", "primario", d.accept))
        d.cerrar_pie()
        d.exec()

    def acerca_de(self):
        d = Dialogo(self, APP_TITULO, f"Version {APP_VERSION}")
        d.setMinimumWidth(460)
        d.lay.addWidget(etiqueta("Herramienta para reprocesar comprobantes de facturación electrónica: busca tramas en la "
                                 "BD, en los logs de OPERA o en JSON / tramas pegadas, valida posibles duplicados contra "
                                 "la BD, deja editar el JSON, envia al API de mySatcom, protege los secuenciales y permite "
                                 "asignarlos a mano.", ajustar=True))
        raya = QFrame(objectName="raya")
        raya.setFixedHeight(1)
        d.lay.addSpacing(6)
        d.lay.addWidget(raya)
        d.lay.addSpacing(6)
        d.lay.addWidget(QLabel("Powered by", objectName="suave"))
        d.lay.addWidget(QLabel("Julian Arroyave", objectName="nombreFirma"))
        d.pie.addStretch(1)
        b = boton("Cerrar", "primario", d.accept)
        b.setDefault(True)
        d.pie.addWidget(b)
        d.cerrar_pie()
        d.exec()

    # ------------------------------------------------------------ secciones plegables y responsive
    def _guardar_plegado(self, cual, abierta):
        self.s.setdefault("plegado", {})[cual] = bool(abierta)

    def _resumen_sec1(self):
        sec = self.pill_sec.text() if hasattr(self, "pill_sec") else ""
        return (f"{self.cb_db.currentText() or 'sin base'} · {self.cb_tabla.currentText() or 'sin tabla'}   |   "
                f"Secuenciales: {sec}   (clic para cambiar)")

    def _resumen_sec2(self):
        fuente = {"bd": "Desde BD", "log": "Desde log", "manual": "Manual"}.get(self._fuente(), "")
        return f"{fuente} · {len(self.filas)} comprobante(s) en la lista   (clic para buscar otra vez)"

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not hasattr(self, "_resp"):
            self._resp = QTimer(self)
            self._resp.setSingleShot(True)
            self._resp.timeout.connect(self._responsive)
        self._resp.start(120)

    def _responsive(self):
        """Puntos de quiebre: el layout se adapta al ancho de la ventana (y a la escala de Windows)."""
        ancho, alto = self.width(), self.height()
        if ancho < 200:
            return
        # lista arriba y detalle abajo si la ventana es angosta; entre 1000 y 1180 solo si hay alto
        vertical = ancho < 1000 or (ancho < 1180 and alto >= 820)
        orient = Qt.Orientation.Vertical if vertical else Qt.Orientation.Horizontal
        if orient != self._orient:
            self._orient = orient
            self.partidor.setOrientation(orient)
            total = self.partidor.height() if vertical else self.partidor.width()
            r = 0.62 if vertical else 0.62
            self.partidor.setSizes([int(total * r), int(total * (1 - r))])
        for w in self._hdr_extra:                      # encabezado: solo los estados (Probar sigue en los menus)
            w.setVisible(ancho >= 1020)
        self.lbl_sub.setVisible(ancho >= 900)
        apilar = QBoxLayout.Direction.TopToBottom
        self.cab_box.setDirection(apilar if ancho < 1200 else QBoxLayout.Direction.LeftToRight)
        self.cuerpo_busqueda.setDirection(apilar if ancho < 1100 else QBoxLayout.Direction.LeftToRight)
        self.box_valores.setDirection(apilar if ancho < 1350 else QBoxLayout.Direction.LeftToRight)

    # ------------------------------------------------------------ secuenciales (pildora y etiquetas)
    def _sec_msg(self, texto, tono="muted"):
        pintar(self.lbl_sec, texto, tono)
        self._refrescar_pill_sec()

    def _rotular_sec(self):
        self.lbl_sec_tabla.setText(f"en {self.cb_sec_db.currentText() or '?'} · {self.cb_sec_tabla.currentText() or 'sin tabla'}")

    def _refrescar_pill_sec(self):
        if not hasattr(self, "pill_sec"):
            return
        if self.sec_copia:
            self._pildora(self.pill_sec, "Restauracion pendiente", "mal")
        elif not self.chk_proteger.isChecked():
            self._pildora(self.pill_sec, "SIN proteccion", "mal")
        elif self.sec_info:
            self._pildora(self.pill_sec, f"Protegidos · {self.sec_info['tabla'].split('.')[-1]}", "ok")
        else:
            self._pildora(self.pill_sec, "Sin tabla", "")
        if hasattr(self, "sec1"):
            self.sec1.refrescar_resumen()

    # ------------------------------------------------------------ conexion
    def _inicio(self):
        rutas = ([self.s["config_path"]] if self.s.get("config_path") else []) + rutas_config_por_defecto()
        for ruta in dict.fromkeys(rutas):
            if os.path.isfile(ruta):
                if self._usar_config(ruta, silencioso=True):
                    return
        self.abrir_conexion()

    def cargar_config_manual(self):
        ruta = elegir_config(self, self.s)
        if ruta:
            self.s["config_path"] = ruta
            guardar_settings(self.s)
            self._usar_config(ruta)

    def _usar_config(self, ruta, silencioso=False) -> bool:
        try:
            cfg = leer_mysatcom_config(ruta)
        except Exception as ex:
            if not silencioso:
                error(self, "mySatcom.config", f"No se pudo leer:\n{ex}")
            return False
        c = cfg["conn"]
        if not c.get("servidor") or cfg["encriptado"]:
            aviso = ("La cadena del config esta encriptada: completa la clave." if cfg["encriptado"]
                     else "El config no trae cadena de conexión: ingresa los datos.")
            self.abrir_conexion(prellenado=c, aviso=aviso)
            return True
        self._status(f"Conectando con los datos de {ruta}...")

        def trabajo():
            # Reintentos silenciosos: la ventana de login solo sale si de verdad no conecta
            ultimo = None
            for intento in range(3):
                try:
                    return listar_bases(c)
                except Exception as ex:
                    ultimo = ex
                    if not _es_error_de_red(ex):      # clave mala, etc.: no tiene sentido reintentar
                        break
                    en_ui(self._status, f"Reintentando conexion ({intento + 2}/3)...", "warn")
                    time.sleep(2)
            raise ultimo

        def fin(bases, err):
            if err:
                self.abrir_conexion(prellenado=c, aviso=f"No se pudo conectar con el config. {mensaje_sql(err)}")
                return
            c["base_config"] = c.get("base", "")
            self._api_del_config(cfg.get("api") or {}, ruta)
            via = f" · via {ruta_usada(c['servidor'])}" if ruta_usada(c["servidor"]) else ""
            self._conectado(c, bases, f"mySatcom.config [{cfg['key_usada']}]{via}")
        correr_en_hilo(self, trabajo, fin)
        return True

    def _api_del_config(self, api, ruta):
        """ApiUrl y credenciales del mySatcom.config: la URL se ajusta; usuario/clave quedan SOLO en memoria."""
        if api.get("url"):
            nueva = url_api_desde_config(api["url"], self.s["url_envio"])
            if nueva != self.s["url_envio"]:
                self.s["url_envio"] = nueva
                self.cliente = None
        if api.get("usuario") and api.get("clave"):
            self._cred_config = (api["usuario"], api["clave"], os.path.basename(ruta))
            self.cliente = None
        self._refrescar_api()

    def abrir_conexion(self, prellenado=None, aviso=""):
        if self.enviando:
            return
        d = DialogoConexion(self, self.s, prellenado, aviso or ("Cambia de instancia o de usuario." if self.conn else ""))
        d.exec()
        if d.resultado:
            conn, bases = d.resultado
            self._conectado(conn, bases, "login manual")

    def _conectado(self, conn, bases, origen):
        self.conn = conn
        rec = [conn["servidor"]] + [x for x in self.s["servidores_recientes"] if x != conn["servidor"]]
        self.s.update({"servidores_recientes": rec[:10], "servidor": conn["servidor"],
                       "auth_sql": AUTH_SQL[1] if conn["win_auth"] else AUTH_SQL[0],
                       "usuario_sql": conn["usuario"] or self.s["usuario_sql"]})
        quien = "Windows" if conn["win_auth"] else conn["usuario"]
        srv = conn["servidor"] if len(conn["servidor"]) <= 24 else conn["servidor"][:22] + "…"
        self._pildora(self.pill_bd, f"{srv} · {quien[:10]}", "ok")
        pref = (getattr(self, "_encargo", None) or {}).get("base") or conn.get("base_config") or self.s["base"]   # cambio v2.5
        poner_items(self.cb_db, bases, pref)
        self._status(f"Conectado a {conn['servidor']} ({origen}) · {len(bases)} bases", "ok")
        self._avisar(f"Conectado a {conn['servidor']}")
        if self.cb_db.currentText():
            self.cargar_tablas()
        pref_sec = self.s["sec_base"] if self.s["sec_base"] in bases else \
            next((b for b in bases if "catalogo" in b.lower()), self.cb_db.currentText())   # sc_emision_documento vive en sat_catalogo
        poner_items(self.cb_sec_db, bases, pref_sec)
        self._rotular_sec()
        if self.cb_sec_db.currentText():
            self.cargar_tablas_sec()
        QTimer.singleShot(1500, self._revisar_pendiente_guardado)

    def cargar_tablas(self):
        base = self.cb_db.currentText()
        if not self.conn or not base:
            return
        pintar(self.lbl_ctx, "Leyendo tablas...")

        def fin(res, err):
            if self.cb_db.currentText() != base:
                return                       # resultado viejo
            if err:
                pintar(self.lbl_ctx, str(err)[:120], "bad")
                return
            tablas, con_trama = res
            poner_items(self.cb_tabla, tablas, self.s["tabla"])
            pintar(self.lbl_ctx, f"{len(tablas)} tabla(s) con columna 'trama'" if con_trama else
                   "Ninguna tabla tiene columna 'trama': se muestran todas", "muted" if con_trama else "warn")
            self.cargar_columnas()
        correr_en_hilo(self, lambda: listar_tablas(self.conn, base), fin)

    def cargar_columnas(self):
        base, tabla_ = self.cb_db.currentText(), self.cb_tabla.currentText()
        if not (self.conn and base and tabla_):
            return
        self.columnas, self._columnas_de = [], None

        def fin(cols, err):
            if (self.cb_db.currentText(), self.cb_tabla.currentText()) != (base, tabla_):
                return                       # resultado viejo
            if err:
                pintar(self.lbl_ctx, str(err)[:120], "bad")
                return
            self.columnas, self._columnas_de = cols, (base, tabla_)
            candidatas = [c for c in cols if "trama" in c.lower()] or cols
            poner_items(self.cb_col, candidatas, next((c for c in candidatas if c.lower() == "trama"), ""))
            faltan = [c for c in ("numero_comprobante", "estado", "fecha_in") if c not in {x.lower() for x in cols}]
            pintar(self.lbl_ctx, "Lista para buscar" if not faltan else
                   f"Sin columnas: {', '.join(faltan)} (esos filtros no aplican)", "ok" if not faltan else "warn")
            self.s["base"], self.s["tabla"] = base, tabla_
            self._sincronizar_sql()
            enc = getattr(self, "_encargo", None)          # nuevo v2.5: folios que mandó el Diagnóstico
            if enc and (base, tabla_) == (enc.get("base"), enc.get("tabla")):
                self._encargo = None
                QTimer.singleShot(300, self.buscar_bd)
        correr_en_hilo(self, lambda: listar_columnas(self.conn, base, tabla_), fin)

    # ------------------------------------------------------------ encargo (nuevo v2.5)
    def aplicar_encargo(self, ruta):
        """Folios que llegan del Diagnóstico (Consecutivos): llena la búsqueda y busca apenas esté la tabla."""
        try:
            with open(ruta, encoding="utf-8") as f:
                enc = json.load(f)
        except (OSError, ValueError) as ex:
            self._status(f"No se pudo leer el encargo: {ex}", "bad")
            return
        valores = [str(v) for v in enc.get("valores", []) if str(v).strip()]
        if not valores:
            return
        self.b_bd.setChecked(True)
        self._cambiar_modo_busqueda()
        campo_ = enc.get("campo", "id_externo")
        etiqueta_ = next((n for n, c in CAMPOS_BUSQUEDA if c == campo_), CAMPOS_BUSQUEDA[0][0])
        self.cb_campo.setCurrentText(etiqueta_)
        self.cb_coinc.setCurrentText("Exacta")
        self.cb_estado.setCurrentText(ESTADOS_FILTRO[2])   # Todos: deja ver si alguno ya salió bien (duplicado)
        for e in (self.e_emisor, self.e_desde, self.e_hasta):
            e.clear()
        self.txt_comp.setPlainText("\n".join(dict.fromkeys(valores)))
        if enc.get("base") and enc.get("tabla"):
            self.s["base"], self.s["tabla"] = enc["base"], enc["tabla"]
        self._encargo = enc
        if self.conn and (self.cb_db.currentText(), self.cb_tabla.currentText()) == (enc.get("base"), enc.get("tabla")):
            self._encargo = None
            QTimer.singleShot(300, self.buscar_bd)
        self._status(f"Llegaron {len(valores)} folio(s) desde {enc.get('origen', 'el Diagnóstico')}: "
                     "se buscan apenas conecte con la tabla de tramas.", "ok")

    # ------------------------------------------------------------ busqueda
    def _fuente(self):
        return {1: "log", 2: "manual"}.get(self.grupo_fuente.checkedId(), "bd")

    def _modo(self):
        return "sql" if self.b_sql.isChecked() else "filtros"

    def _hoy(self):
        hoy = datetime.now().strftime("%Y-%m-%d")
        self.e_desde.setText(hoy)
        self.e_hasta.setText(hoy)

    def _limpiar_filtros(self):
        self.txt_comp.clear()
        for e in (self.e_emisor, self.e_desde, self.e_hasta, self.e_rg_pref, self.e_rg_desde, self.e_rg_hasta):
            e.clear()
        self.cb_estado.setCurrentIndex(0)
        self.cb_coinc.setCurrentIndex(0)
        self._contar_valores()

    def _poner_rango(self):
        """nuevo 2.9.4: prefijo + desde / hasta -> 'pref+desde..pref+hasta' en el cuadro de valores (no busca)."""
        pref, d, h = (e.text().strip() for e in (self.e_rg_pref, self.e_rg_desde, self.e_rg_hasta))
        if not (d.isdigit() and h.isdigit()):
            advertir(self, "Rango", "Pon 'desde' y 'hasta' con solo dígitos (ej. 46 y 78).")
            return
        if len(h) > len(d):
            advertir(self, "Rango", "'hasta' tiene más dígitos que 'desde'. Usa el mismo largo (ej. 046 y 078).")
            return
        tok = f"{pref}{d}..{h}"                      # el fin corto se completa con el inicio
        try:
            expandir_rangos(tok)
        except ValueError as ex:
            advertir(self, "Rango", str(ex))
            return
        ya = self.txt_comp.toPlainText().strip()
        self.txt_comp.setPlainText((ya + "\n" if ya else "") + tok)

    def _contar_valores(self):
        txt = self.txt_comp.toPlainText()
        try:
            n = len(separar_valores(txt, rangos=True))
        except ValueError as ex:
            pintar(self.lbl_valores, str(ex), "bad")
            return
        sueltos = len(separar_valores(txt))
        pintar(self.lbl_valores, (f"{n} valor(es) a buscar" + (" · con rango" if n != sueltos else ""))
               if n else "Valores separados por coma · rango: 244046..78 · vacío = todos", "ok" if n else "muted")

    def _cambiar_modo_busqueda(self):
        fuente = self._fuente()
        sql = self._modo() == "sql" and fuente == "bd"
        self.f_modo_bd.setVisible(fuente == "bd")
        self.btn_a_sql.setVisible(sql)
        self.btn_plantilla.setVisible(sql)
        self.btn_env_all.setVisible(fuente == "bd")    # desde log / manual siempre se elige uno por uno
        anterior = self.pila_busqueda.currentIndex()
        self.pila_busqueda.setCurrentIndex({"log": 1, "manual": 3}.get(fuente, 2 if sql else 0))
        for i in range(self.pila_busqueda.count()):    # la tarjeta toma el alto de la pagina visible
            self.pila_busqueda.widget(i).setSizePolicy(
                QSizePolicy.Policy.Preferred,
                QSizePolicy.Policy.Preferred if i == self.pila_busqueda.currentIndex() else QSizePolicy.Policy.Ignored)
        self.pila_busqueda.updateGeometry()
        self.btn_buscar.setText({"log": "Leer logs  (F5)", "manual": "Cargar JSON  (F5)"}.get(
            fuente, "Ejecutar  (F5)" if sql else "Buscar  (F5)"))
        self.btn_limpiar_f.setToolTip({"log": "Vacia la lista de logs y el filtro",
                                       "manual": "Vacia la lista de carpetas y archivos",
                                       "sql": "Vuelve a la consulta base de la tabla elegida"}.get(
            fuente if fuente != "bd" else ("sql" if sql else ""), "Vacia valores, fechas y estado"))
        if sql:
            self._sincronizar_sql()
            self.txt_sql.setFocus()
        if ST and anterior != self.pila_busqueda.currentIndex():
            ST.fundir(self.pila_busqueda.currentWidget())
        self.sec2.refrescar_resumen()

    def _limpiar_busqueda(self):
        """'Limpiar' de la seccion 2: limpia lo del modo actual (no toca la lista de resultados)."""
        if self._fuente() == "manual":
            self.carpetas_json = []
            self._pintar_carpetas()
            pintar(self.lbl_manual, "Agrega carpetas o archivos y presiona 'Cargar JSON', o pega tramas.")
        elif self._fuente() == "log":
            self.logs = []
            self._pintar_logs()
            self.e_log_filtro.clear()
            pintar(self.lbl_log, "Agrega uno o varios logs y presiona 'Leer logs'. Nada se envía solo.")
        elif self._modo() == "sql":
            self._sincronizar_sql(forzar=True)
        else:
            self._limpiar_filtros()

    # ---- quitar resultados de la lista
    def _quitar(self, criterio: str):
        if self.enviando:
            info(self, "Lista", "Espera a que termine el envío.")
            return
        reglas = {
            "log": ("los resultados del LOG", lambda f: f.get("fuente") == "LOG"),
            "bd": ("los resultados de la BD", lambda f: f.get("fuente") == "BD"),
            "manual": ("los comprobantes MANUAL", lambda f: f.get("fuente") == "MANUAL"),
            "no_marcados": ("los no marcados", lambda f: not f.get("chk")),
            "enviados": ("los ya enviados OK", lambda f: f.get("envio", "").startswith("OK")),
            "todo": ("TODA la lista", lambda f: True),
        }
        nombre, cumple = reglas[criterio]
        quitar = [f for f in self.filas if cumple(f)]
        if not quitar:
            info(self, "Lista", f"No hay {nombre} en la lista.")
            return
        marcados = [f for f in quitar if f.get("chk")]
        if criterio == "todo":
            if not preguntar(self, "Vaciar lista", f"¿Quitar los {len(quitar)} comprobante(s) de la lista"
                             + (f", incluidos {len(marcados)} marcado(s)" if marcados else "") + "?"):
                return
        elif marcados and criterio != "no_marcados":
            r = preguntar3(self, "Quitar de la lista", f"Entre {nombre} hay {len(marcados)} marcado(s).\n\n"
                           "Sí = quitarlos también\nNo = conservar los marcados\nCancelar = no quitar nada")
            if r is None:
                return
            if r is False:
                quitar = [f for f in quitar if not f.get("chk")]
        ids = {id(f) for f in quitar}
        self.filas = [f for f in self.filas if id(f) not in ids]
        self._refrescar_tree()
        self._status(f"Se quitaron {len(quitar)} comprobante(s) de la lista ({nombre}).")
        if not self.filas:
            for t in (self.salida, self.entrada):
                t.clear()
            self._cargar_editor("", None)
            self._limpiar_resumen()
            self.lbl_det.setText("")

    def _leer_filtros(self):
        for e, n in ((self.e_desde, "Desde"), (self.e_hasta, "Hasta")):
            if e.text().strip() and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", e.text().strip()):
                raise ValueError(f"'{n}' debe tener formato aaaa-mm-dd.")
        campo_ = dict(CAMPOS_BUSQUEDA).get(self.cb_campo.currentText(), "numero_comprobante")
        filtros = {"valores": separar_valores(self.txt_comp.toPlainText(), rangos=True), "campo": campo_,
                   "modo": self.cb_coinc.currentText(),
                   "desde": self.e_desde.text().strip(), "hasta": self.e_hasta.text().strip(),
                   "emisor": self.e_emisor.text().strip(), "estado": self.cb_estado.currentText()}
        try:
            top = int(self.e_top.text() or 200)
        except ValueError:
            raise ValueError("'Max. filas' debe ser un número.")
        sql, params = construir_query(self.cb_tabla.currentText(), self.columnas, self.cb_col.currentText(), top, filtros)
        return filtros, sql, params

    def _copiar_sql(self):
        QApplication.clipboard().setText(self.txt_sql.toPlainText())
        self._status("Consulta copiada al portapapeles", "ok")

    def _poner_sql(self, texto: str):
        self.txt_sql.setPlainText(formatear_sql(texto) if texto.strip() and not texto.lstrip().startswith("--")
                                  else texto)
        self.txt_sql.document().setModified(False)    # generado por el programa: se puede regenerar

    def _sincronizar_sql(self, forzar: bool = False):
        """Ajusta la consulta del editor a la base / tabla / columna elegidas en '1 · Conexión y tablas'."""
        base, tabla_, col = self.cb_db.currentText(), self.cb_tabla.currentText(), self.cb_col.currentText()
        if not (base and tabla_) or self._columnas_de != (base, tabla_):
            return
        nueva = (base, tabla_)
        editada = self.txt_sql.document().isModified()
        texto = self.txt_sql.toPlainText().strip()
        aviso = ""
        if forzar:
            if editada and texto and not preguntar(self, "Consulta SQL",
                                                   "¿Reemplazar tu consulta por la plantilla de la tabla elegida?"):
                return
            self._poner_sql(plantilla_sql(base, tabla_, self.columnas, col))
        elif not editada or not texto:
            self._poner_sql(plantilla_sql(base, tabla_, self.columnas, col))
        elif self._sql_ref and self._sql_ref != nueva:
            nuevo_texto, n = cambiar_tabla_en_sql(texto, *self._sql_ref, base, tabla_)
            if n:
                self._poner_sql(nuevo_texto)
                self.txt_sql.document().setModified(True)   # sigue siendo la consulta del usuario
                aviso = f"FROM ajustado a {ref_completa(base, tabla_)}"
            else:
                aviso = "Tu consulta no usa la tabla anterior: no se cambio. Usa 'Plantilla' para regenerarla."
        self._sql_ref = nueva
        pintar(self.lbl_sql, f"Origen: {ref_completa(base, tabla_)} · columna trama: {col or '-'} · Solo lectura · "
                             "Ctrl+Enter ejecuta" + (f"   Aviso: {aviso}" if aviso.startswith("Tu") else
                                                     (f"   {aviso}" if aviso else "")),
               "warn" if aviso.startswith("Tu") else "muted")

    def _filtros_a_sql(self):
        """Pasa los filtros actuales al editor SQL como punto de partida."""
        if not (self.cb_tabla.currentText() and self.columnas):
            info(self, "Consulta SQL", "Elige primero base, tabla y columna de la trama.")
            return
        try:
            _, sql, params = self._leer_filtros()
        except ValueError as ex:
            advertir(self, "Filtros", str(ex))
            return
        if self.txt_sql.document().isModified() and self.txt_sql.toPlainText().strip() and not preguntar(
                self, "Consulta SQL", "¿Reemplazar la consulta actual por la de los filtros?"):
            return
        base, tabla_ = self.cb_db.currentText(), self.cb_tabla.currentText()
        sql = sql.replace(f"FROM {_qtabla(tabla_)}", f"FROM {ref_completa(base, tabla_)}", 1)
        self._poner_sql(sql_con_valores(sql, params))
        self._sql_ref = (base, tabla_)

    def _buscar_sql(self):
        try:
            sql = validar_sql_lectura(self.txt_sql.toPlainText())
        except ValueError as ex:
            advertir(self, "Consulta SQL", str(ex))
            return
        base = self.cb_db.currentText()
        if not base:
            info(self, "Consulta SQL", "Elige la base de datos donde se ejecuta la consulta.")
            return
        col_pref = self.cb_col.currentText() or "trama"
        cmp_ok, cmp_base, cmp_tabla, cmp_cols, cmp_conn = self._puede_comparar()
        est_ok, est_err = list(self.s["estados_ok"]), list(self.s["estados_error"])
        self.s["ultima_sql"] = sql
        self.s["ultima_sql_ref"] = list(self._sql_ref) if self._sql_ref else None
        self.btn_buscar.setEnabled(False)
        self._status(f"Ejecutando consulta en {base}...")
        limite = 5000
        conn = dict(self.conn)

        def trabajo():
            cn = conectar_sql(conn, base)
            try:
                cn.autocommit = False        # red de seguridad: todo se revierte al terminar
                cur = cn.cursor()
                cur.execute(sql)
                if not cur.description:
                    raise RuntimeError("La consulta no devolvio filas/columnas.")
                cols = [d[0] for d in cur.description]
                rows = cur.fetchmany(limite + 1)
            finally:
                try:
                    cn.rollback()
                except Exception:
                    pass
                cn.close()
            low = {c.lower(): c for c in cols}
            col_trama = low.get(col_pref.lower()) or next((c for c in cols if "trama" in c.lower()), None)
            if not col_trama:
                raise RuntimeError(f"El resultado no tiene la columna '{col_pref}' ni otra con 'trama' en el nombre.\n"
                                   f"Columnas recibidas: {', '.join(cols)}")
            out = []
            for row in rows[:limite]:
                it = construir_item(dict(zip(cols, row)), col_trama, len(out) + 1, f"sql:{base}")
                if it["trama"]:
                    out.append(it)
            cuenta = self._cruzar_con_bd(cmp_conn, cmp_base, cmp_tabla, cmp_cols, out, est_ok, est_err) \
                if cmp_ok and out else None
            return out, len(rows) > limite, len(rows), cuenta

        def fin(res, err):
            self.btn_buscar.setEnabled(True)
            if err:
                self._status("Error en la consulta", "bad")
                error(self, "Consulta SQL", mensaje_sql(err) if not isinstance(err, RuntimeError) else str(err))
                return
            filas, cortado, total, cuenta = res
            self._cargar_filas(filas, f"consulta SQL en {base}", self._resumen_validacion(cuenta, cmp_base, cmp_tabla))
            if cortado:
                advertir(self, "Consulta SQL", f"La consulta devolvio mas de {limite} filas; "
                         f"solo se cargaron las primeras {limite}. Agrega un TOP o un WHERE.")
            elif total and not filas:
                info(self, "Consulta SQL", f"La consulta devolvio {total} fila(s) pero todas con la trama vacia.")
        correr_en_hilo(self, trabajo, fin)

    def buscar_bd(self):
        if not self.btn_buscar.isEnabled():
            return
        if self._fuente() == "log":
            self.leer_log()
            return
        if self._fuente() == "manual":
            self.cargar_json_manual()
            return
        if not self.conn:
            self.abrir_conexion()
            return
        if self._modo() == "sql":
            self._buscar_sql()
            return
        if not (self.cb_db.currentText() and self.cb_tabla.currentText() and self.cb_col.currentText()):
            info(self, "Origen", "Elige base de datos, tabla y columna de la trama.")
            return
        if self._columnas_de != (self.cb_db.currentText(), self.cb_tabla.currentText()):
            self.cargar_columnas()
            info(self, "Origen", "Se estan leyendo las columnas de la tabla elegida; intenta de nuevo en un momento.")
            return
        try:
            filtros, sql, params = self._leer_filtros()
        except ValueError as ex:
            advertir(self, "Filtro", str(ex))
            return
        base, col_trama = self.cb_db.currentText(), self.cb_col.currentText()
        self.btn_buscar.setEnabled(False)
        self._status(f"Buscando en {base}.{self.cb_tabla.currentText()}...")
        cmp_ok, cmp_base, cmp_tabla, cmp_cols, cmp_conn = self._puede_comparar()
        est_ok, est_err = list(self.s["estados_ok"]), list(self.s["estados_error"])
        origen_bd = f"{base}.{self.cb_tabla.currentText()}"
        conn = dict(self.conn)

        def trabajo():
            cols, rows = consultar(conn, base, sql, params)
            out = []
            for row in rows:
                it = construir_item(dict(zip(cols, row)), col_trama, len(out) + 1, origen_bd)
                if it["trama"]:
                    out.append(it)
            cuenta = self._cruzar_con_bd(cmp_conn, cmp_base, cmp_tabla, cmp_cols, out, est_ok, est_err) \
                if cmp_ok and out else None
            return out, cuenta

        def fin(res, err):
            self.btn_buscar.setEnabled(True)
            if err:
                self._status("Error en la búsqueda", "bad")
                error(self, "Error SQL", mensaje_sql(err))
                return
            filas, cuenta = res
            self._cargar_filas(filas, origen_bd, self._resumen_validacion(cuenta, cmp_base, cmp_tabla))
            if filtros["valores"]:
                campo_it = {"numero_comprobante": "comprobante_propio", "id": "id", "id_externo": "id_externo",
                            "id_comprobante": "id_comprobante"}[filtros["campo"]]
                faltan = [v for v in filtros["valores"]
                          if not any(valor_coincide(f.get(campo_it, ""), v,
                                                    modo_efectivo(filtros["modo"], filtros["campo"], v)) for f in filas)]
                if faltan:
                    info(self, "No encontrados", f"{len(faltan)} de {len(filtros['valores'])} valor(es) no aparecen con "
                         "estos filtros:\n" + ", ".join(faltan[:40]) + (" ..." if len(faltan) > 40 else "") +
                         "\n\nRevisa el filtro de Estado, las fechas o la coincidencia.")
        correr_en_hilo(self, trabajo, fin)

    # ------------------------------------------------------------ SP de info del comprobante (opcional)
    def _sp_configurado(self):
        spc = self.s.get("sp_info") or {}
        return spc if (self.conn and spc.get("base") and spc.get("sp")) else None

    def _rotular_sp(self):
        spc = self.s.get("sp_info") or {}
        if spc.get("sp"):
            pintar(self.lbl_sp, f"SP de info: {spc['sp']} en {spc.get('base') or '?'} · recibe {spc.get('param', 'id')} "
                                "· el emisor / punto salen de ahí", "ok")
        else:
            pintar(self.lbl_sp, "SP de info: sin configurar · el emisor sale de la tabla de tramas (o del JSON) y el "
                                "punto del JSON (TerminalId)", "muted")

    def configurar_sp(self):
        spc = self.s.get("sp_info") or {}
        iid = self._iid_actual()
        it = self.por_iid.get(iid) if iid else None
        valor = _txt(it.get(spc.get("param") or "id")) if it and it.get("fuente") == "BD" else ""
        if not self.conn:
            info(self, "SP de info", "Conéctate primero a la BD (píldora BD o Ctrl+K): el SP se elige de las bases "
                 "del servidor.")
            return
        d = DialogoSP(self, valor)
        d.exec()
        if d.guardado:
            guardar_settings(self.s)
            for f in self.filas:                       # con otro SP / otras columnas hay que volver a consultar
                f.pop("sp", None)
            self._rotular_sp()
            self._refrescar_tree()
            if self._sp_configurado():
                self.consultar_sp_lista()

    def consultar_sp_lista(self, silencioso=False):
        """Llena Emisor / Est. / Punto de los comprobantes de la BD con el SP de info (en segundo plano)."""
        spc = self._sp_configurado()
        if not spc:
            if not silencioso:
                self.configurar_sp()
            return
        items = [f for f in self.filas if f.get("fuente") == "BD" and "sp" not in f]
        if not items:
            if not silencioso:
                self._status("Todos los comprobantes de la BD ya tienen emisor / punto del SP (los de LOG / MANUAL no "
                             "estan en la BD)")
            return
        self.btn_sp_lista.setEnabled(False)
        self._status(f"Consultando el SP {spc['sp']} para {len(items)} comprobante(s)...")

        def progreso(n, total):
            en_ui(self._status, f"Consultando el SP {spc['sp']}: {n} de {total}...")

        def fin(res, err):
            self.btn_sp_lista.setEnabled(True)
            if err:
                self._status(f"No se pudo consultar el SP: {mensaje_sql(err)}", "bad")
                return
            por_sp, nota = res
            self._aplicar_sp(items, por_sp)
            self._status(nota, "ok" if por_sp else "warn")
        correr_en_hilo(self, lambda: self._resolver_con_sp(items, progreso), fin)

    def _aplicar_sp(self, items, por_sp):
        for it in items:
            if id(it) in por_sp:
                it["sp"] = por_sp[id(it)]
            elif it.get("fuente") == "BD":
                it.setdefault("sp", {})                # consultado sin resultado: no se vuelve a pedir
        self._refrescar_tree()

    def _resolver_con_sp(self, items, progreso=None):
        """Corre en un hilo: {id(item): resultado del SP} para los que se puedan consultar."""
        spc = self._sp_configurado()
        if not spc:
            return {}, ""
        conn, out, fallos = dict(self.conn), {}, 0
        for n, it in enumerate(items, 1):
            if it.get("sp"):                           # ya consultado (se guardo en la lista)
                out[id(it)] = it["sp"]
                continue
            valor = _txt(it.get(spc["param"])) if it.get("fuente") == "BD" else ""
            if not valor:
                continue
            try:
                res = sp_info_comprobante(conn, spc["base"], spc["sp"], valor, spc.get("mapa"))
                if res:
                    out[id(it)] = res
            except Exception:
                fallos += 1
            if progreso:
                progreso(n, len(items))
        nota = f"SP {spc['sp']}: {len(out)} de {len(items)} comprobante(s) resueltos"
        return out, nota + (f" ({fallos} fallaron)" if fallos else "")

    def _en_hilo_modal(self, titulo, trabajo):
        """Muestra 'Leyendo...' mientras corre trabajo(progreso) en un hilo. Devuelve (resultado, error)."""
        d = DialogoEspera(self, titulo)
        caja = {}

        def progreso(n, total):
            en_ui(d.sub.setText, f"{titulo}... {n} de {total}")

        def fin(res, err):
            caja["res"], caja["err"] = res, err
            d.terminar()
        correr_en_hilo(self, lambda: trabajo(progreso), fin)
        d.exec()
        return caja.get("res"), caja.get("err")

    # ------------------------------------------------------------ carga manual (JSON de carpetas / tramas pegadas)
    def _pintar_carpetas(self):
        self.lb_carpetas.clear()
        for p in self.carpetas_json:
            tipo = "[carpeta] " if os.path.isdir(p) else ("[archivo] " if os.path.isfile(p) else "[no existe] ")
            self.lb_carpetas.addItem(f"{tipo}{os.path.basename(p) or p}   ·   {os.path.dirname(p)}")
        self.s["carpetas_json"] = list(self.carpetas_json)

    def agregar_carpetas(self, rutas):
        for r in rutas:
            r = os.path.normpath(str(r).strip().strip('"'))
            if r and r not in self.carpetas_json:
                self.carpetas_json.append(r)
        self._pintar_carpetas()

    def _inicial_json(self):
        prev = self.carpetas_json[-1] if self.carpetas_json else ""
        if prev and os.path.isdir(prev):
            return prev
        if prev and os.path.isdir(os.path.dirname(prev)):
            return os.path.dirname(prev)
        return next((d for d in (r"C:\MySatcom", r"C:\DatosAPP", "C:\\") if os.path.isdir(d)), _base_dir())

    def _elegir_carpeta_json(self):
        d = QFileDialog.getExistingDirectory(self, "Agregar carpeta con JSON (repite para agregar varias)",
                                             self._inicial_json())
        if d:
            self.agregar_carpetas([d])

    def _elegir_archivos_json(self):
        rutas, _ = QFileDialog.getOpenFileNames(self, "Agregar archivos JSON (puedes elegir varios)", self._inicial_json(),
                                                "JSON / texto (*.json *.txt);;Todos (*)")
        if rutas:
            self.agregar_carpetas(rutas)

    def _quitar_carpetas(self):
        sel = sorted({self.lb_carpetas.row(x) for x in self.lb_carpetas.selectedItems()})
        if not sel:
            if self.carpetas_json and preguntar(self, "Carga manual", "No hay nada seleccionado. ¿Quitar todo de la lista?"):
                self.carpetas_json = []
                self._pintar_carpetas()
            return
        self.carpetas_json = [p for i, p in enumerate(self.carpetas_json) if i not in sel]
        self._pintar_carpetas()

    def cargar_json_manual(self):
        if not self.carpetas_json:
            self._elegir_carpeta_json()
            if not self.carpetas_json:
                return
        rutas, sub = list(self.carpetas_json), self.chk_subcarp.isChecked()
        self.s["json_subcarpetas"] = sub
        est_ok, est_err = list(self.s["estados_ok"]), list(self.s["estados_error"])
        cruce_ok, base, tabla_, cols, conn = self._puede_comparar()
        self.btn_buscar.setEnabled(False)

        def trabajo():
            archivos = archivos_json(rutas, sub)
            items, sin_json, errores = [], 0, []
            for n, ruta in enumerate(archivos, 1):
                if n % 10 == 1:
                    en_ui(pintar, self.lbl_manual, f"Leyendo {n}/{len(archivos)}: {os.path.basename(ruta)}...")
                try:
                    payloads, errs = payloads_de_archivo(ruta)
                except Exception as ex:
                    payloads, errs = [], [str(ex)]
                errores += [f"{os.path.basename(ruta)}: {e}" for e in errs]
                if not payloads:
                    sin_json += 1
                    continue
                items += items_desde_log(payloads, os.path.basename(ruta), ruta, fuente="MANUAL")
            cruzados = None
            if cruce_ok and items:
                cruzados = self._cruzar_con_bd(conn, base, tabla_, cols, items, est_ok, est_err)
            return archivos, items, sin_json, errores, cruzados

        def fin(res, err):
            self.btn_buscar.setEnabled(True)
            if err:
                registrar_error("Cargando JSON", err)
                pintar(self.lbl_manual, f"Error: {err}", "bad")
                error(self, "Carga manual", f"No se pudo leer:\n{err}")
                return
            archivos, items, sin_json, errores, cruzados = res
            txt = f"{len(archivos)} archivo(s) · {len(items)} JSON con DocumentInfo"
            if sin_json:
                txt += f" · {sin_json} archivo(s) sin JSON valido"
            pintar(self.lbl_manual, txt, "ok" if items else "warn")
            if not archivos:
                info(self, "Carga manual", "No hay archivos .json ni .txt en esas carpetas.")
                return
            self._cargar_filas(items, "carga manual", self._resumen_validacion(cruzados, base, tabla_))
            if errores:
                advertir(self, "Carga manual", f"{len(errores)} problema(s):\n" + "\n".join(errores[:15])
                         + ("\n..." if len(errores) > 15 else ""))
        correr_en_hilo(self, trabajo, fin)

    def cargar_payloads_manuales(self, payloads, origen="trama pegada"):
        """Agrega a la lista JSON ya desofuscados (fuente MANUAL) y los compara con la BD."""
        items = items_desde_log(payloads, origen, f"{origen}|{time.time():.3f}", fuente="MANUAL")
        est_ok, est_err = list(self.s["estados_ok"]), list(self.s["estados_error"])
        cruce_ok, base, tabla_, cols, conn = self._puede_comparar()

        def trabajo():
            return self._cruzar_con_bd(conn, base, tabla_, cols, items, est_ok, est_err) if cruce_ok else None

        def fin(cruzados, err):
            if err:
                registrar_error("Validando tramas pegadas", err)
                cruzados = None
            self.filas = list(items) + list(self.filas)
            self._refrescar_tree()
            self._status(f"{len(items)} comprobante(s) MANUAL agregado(s) desde {origen} · "
                         f"{self._resumen_validacion(cruzados, base, tabla_)}", "ok")
            self._avisar(f"{len(items)} comprobante(s) MANUAL en la lista")
            if items:
                self._seleccionar_item(items[0])
        correr_en_hilo(self, trabajo, fin)

    def agregar_items_externos(self, items, origen):
        """Agrega items ya armados (p. ej. del API) y los compara con la BD, igual que las tramas pegadas."""
        est_ok, est_err = list(self.s["estados_ok"]), list(self.s["estados_error"])
        cruce_ok, base, tabla_, cols, conn = self._puede_comparar()

        def trabajo():
            return self._cruzar_con_bd(conn, base, tabla_, cols, items, est_ok, est_err) if cruce_ok else None

        def fin(cruzados, err):
            if err:
                registrar_error("Validando tramas del API", err)
                cruzados = None
            self.filas = list(items) + list(self.filas)
            self._refrescar_tree()
            self._status(f"{len(items)} comprobante(s) agregado(s) desde {origen} · "
                         f"{self._resumen_validacion(cruzados, base, tabla_)}", "ok")
            self._avisar(f"{len(items)} comprobante(s) desde {origen} en la lista")
            if items:
                self._seleccionar_item(items[0])
        correr_en_hilo(self, trabajo, fin)

    def consultar_api(self):
        self._dlg_api = DialogoConsultaAPI(self)

    def abrir_pegar_tramas(self, texto=""):
        padre = self._ed_win if self._ed_win is not None else self
        self._dlg_tramas = DialogoTramas(padre, self, texto)

    # ------------------------------------------------------------ reprocesar desde logs
    def _pintar_logs(self):
        self.lb_logs.clear()
        for p in self.logs:
            try:
                tam = f"  ({os.path.getsize(p) / 1048576:.1f} MB)"
            except OSError:
                tam = "  (no existe)"
            self.lb_logs.addItem(f"{os.path.basename(p)}{tam}   ·   {os.path.dirname(p)}")
        self.s["logs"] = list(self.logs)

    def agregar_logs(self, rutas):
        for r in rutas:
            r = os.path.normpath(r.strip().strip('"'))
            if r and r not in self.logs:
                self.logs.append(r)
        self._pintar_logs()

    def _elegir_log(self):
        previa = self.logs[-1] if self.logs else ""
        inicial = os.path.dirname(previa) if previa and os.path.isdir(os.path.dirname(previa)) else \
            next((d for d in (r"C:\MySatcom", r"C:\DatosAPP", "C:\\") if os.path.isdir(d)), _base_dir())
        rutas, _ = QFileDialog.getOpenFileNames(self, "Agregar logs de OPERA (puedes elegir varios)", inicial,
                                                "Logs (*.log *.txt);;Todos los archivos (*)")
        if rutas:
            self.agregar_logs(rutas)

    def _quitar_logs(self):
        sel = sorted({self.lb_logs.row(x) for x in self.lb_logs.selectedItems()})
        if not sel:
            if self.logs and preguntar(self, "Logs", "No hay archivos seleccionados. ¿Quitar todos de la lista?"):
                self.logs = []
                self._pintar_logs()
            return
        self.logs = [p for i, p in enumerate(self.logs) if i not in sel]
        self._pintar_logs()

    def leer_log(self):
        if not self.logs:
            self._elegir_log()
            if not self.logs:
                return
        faltan = [p for p in self.logs if not os.path.isfile(p)]
        if faltan:
            advertir(self, "Logs", "Estos archivos no existen (quitalos de la lista):\n" + "\n".join(faltan))
            return
        rutas = list(self.logs)
        filtro = separar_valores(self.e_log_filtro.text())
        est_ok, est_err = list(self.s["estados_ok"]), list(self.s["estados_error"])
        cruce_ok, base, tabla_, cols, conn = self._puede_comparar()
        self.btn_buscar.setEnabled(False)

        def trabajo():
            items, total_json, por_archivo = [], 0, []
            for n, ruta in enumerate(rutas, 1):
                nombre = os.path.basename(ruta)
                tam = os.path.getsize(ruta) / 1048576
                pre = f"Leyendo {n}/{len(rutas)}: {nombre} ({tam:.1f} MB)"
                en_ui(pintar, self.lbl_log, pre + "...")
                payloads = extraer_jsons_log(ruta, lambda pct, pre=pre: en_ui(pintar, self.lbl_log, f"{pre}... {pct}%"))
                nuevos = items_desde_log(payloads, nombre, ruta)
                total_json += len(nuevos)
                if filtro:
                    claves = {v.lower().lstrip("0") or "0" for v in filtro}
                    norm = lambda x: _txt(x).lower().lstrip("0") or "0"
                    nuevos = [it for it in nuevos if any(norm(it.get(c)) in claves
                                                         for c in ("folio", "bill", "reserva") if it.get(c))]
                por_archivo.append(f"{nombre}: {len(nuevos)}")
                items += nuevos
            cruzados = None
            if cruce_ok and items:
                cruzados = self._cruzar_con_bd(conn, base, tabla_, cols, items, est_ok, est_err)
            return items, total_json, por_archivo, cruzados

        def fin(res, err):
            self.btn_buscar.setEnabled(True)
            if err:
                registrar_error("Leyendo logs", err)
                pintar(self.lbl_log, f"Error leyendo los logs: {err}", "bad")
                error(self, "Logs", f"No se pudo leer:\n{err}")
                return
            items, total_json, por_archivo, cruzados = res
            txt = f"{len(rutas)} log(s), {total_json} JSON"
            if filtro:
                txt += f", {len(items)} coinciden con el filtro"
            txt += " · " + " · ".join(por_archivo[:4]) + (" ..." if len(por_archivo) > 4 else "")
            pintar(self.lbl_log, txt, "ok" if items else "warn")
            nombre = os.path.basename(rutas[0]) if len(rutas) == 1 else f"{len(rutas)} logs"
            self._cargar_filas(items, f"log {nombre}", self._resumen_validacion(cruzados, base, tabla_))
            if filtro:
                encontrados = {(_txt(it.get(c)).lower().lstrip("0") or "0")
                               for it in items for c in ("folio", "bill", "reserva")}
                faltan_ = [v for v in filtro if (v.lower().lstrip("0") or "0") not in encontrados]
                if faltan_:
                    info(self, "No encontrados", f"{len(faltan_)} valor(es) no aparecen en los logs:\n"
                         + ", ".join(faltan_[:40]) + (" ..." if len(faltan_) > 40 else ""))
            elif not items:
                info(self, "Logs", "No se encontraron JSON con DocumentInfo en esos logs.")
        correr_en_hilo(self, trabajo, fin)

    @staticmethod
    def _cruzar_con_bd(conn, base, tabla_, cols, items, est_ok=(), est_err=()) -> dict:
        """Busca TODAS las tramas de cada folio (id_externo) en la tabla de '1 · Conexión y tablas' y valida."""
        disp = {c.lower(): c for c in cols}
        k = _q(disp["id_externo"])
        sel = [k] + [_q(disp[c]) if c in disp else "NULL" for c in ("estado", "numero_comprobante", "fecha_in")]
        folios = sorted({it["id_externo"] for it in items if it.get("id_externo")})
        filas_bd = {}
        for i in range(0, len(folios), 900):
            lote = folios[i:i + 900]
            sql = (f"SELECT {', '.join(sel)} FROM {ref_completa(base, tabla_)} WITH (NOLOCK) "
                   f"WHERE {k} IN ({','.join('?' * len(lote))})")
            _, rows = consultar(conn, base, sql, lote)
            for folio, est, num, fec in rows:
                filas_bd.setdefault(_txt(folio), []).append((_txt(est), _txt(num), _fecha_corta(fec)))
        cuenta = {"ok": 0, "error": 0, "pend": 0, "no": 0}
        for it in items:
            if not it.get("id_externo"):
                continue                                  # sin folio: se queda con su propia validacion
            filas = filas_bd.get(it["id_externo"], [])
            if not filas and it.get("fuente") == "BD" and not it.get("folio_editado"):   # otra tabla: su propia fila
                filas = [(it["estado"], it.get("comprobante_propio", ""), it.get("fecha_propia", ""))]
            aplicar_validacion(it, filas, est_ok, est_err)
            clave = {"ok": "ok", "error": "error"}.get(it["clase"], "no" if not it["bd_filas"] else "pend")
            cuenta[clave] += 1
        return cuenta

    def _puede_comparar(self):
        base, tabla_ = self.cb_db.currentText(), self.cb_tabla.currentText()
        ok = bool(self.conn and base and tabla_ and self._columnas_de == (base, tabla_)
                  and "id_externo" in {c.lower() for c in self.columnas})
        return ok, base, tabla_, list(self.columnas), (dict(self.conn) if self.conn else None)

    def _resumen_validacion(self, cuenta, base, tabla_) -> str:
        if cuenta is None:
            return "sin comparar con BD (conecta y elige en '1 · Conexión y tablas' la tabla de tramas con id_externo)"
        return (f"comparado con {base}.{tabla_}: {cuenta['ok']} posible(s) duplicado(s) · "
                f"{cuenta['error']} con error · {cuenta['pend']} sin procesar · {cuenta['no']} no estan")

    def configurar_estados(self):
        """Lee los valores reales de la columna estado y deja marcar cuales son OK y cuales error."""
        base, tabla_ = self.cb_db.currentText(), self.cb_tabla.currentText()
        if not (self.conn and base and tabla_) or self._columnas_de != (base, tabla_):
            info(self, "Estados", "Conéctate y elige base y tabla de tramas en '1 · Conexión y tablas'.")
            return
        disp = {c.lower(): c for c in self.columnas}
        if "estado" not in disp:
            info(self, "Estados", f"La tabla {tabla_} no tiene columna 'estado'.")
            return
        e = _q(disp["estado"])
        sql = (f"SELECT TOP (200) CAST({e} AS nvarchar(200)), COUNT(*) FROM {ref_completa(base, tabla_)} WITH (NOLOCK) "
               f"WHERE {e} IS NOT NULL GROUP BY CAST({e} AS nvarchar(200)) ORDER BY COUNT(*) DESC")

        def fin(res, err):
            if err:
                error(self, "Estados", mensaje_sql(err))
                return
            _, rows = res
            if not rows:
                info(self, "Estados", f"La columna estado de {tabla_} esta vacia en todas las filas.")
                return
            d = Dialogo(self, "¿Que significa cada estado?",
                        f"Valores reales de {base}.{tabla_}. 'Procesado OK' = reenviarlo puede duplicar la factura "
                        "(se avisa antes de enviar).\n'Error' = se puede reprocesar sin aviso.")
            d.resize(620, 520)
            tv = tabla(("Estado", "Filas", "Significa"), (260, 90))
            tv.setRowCount(len(rows))
            combos = []
            for i, (valor, n) in enumerate(rows):
                v = _txt(valor)
                tv.setItem(i, 0, celda(v, mono=True))
                tv.setItem(i, 1, celda(f"{n} fila(s)"))
                cb = combo(valores=["Procesado OK", "Error"])
                cb.setCurrentText("Error" if clasificar_estado(v, self.s["estados_ok"], self.s["estados_error"]) == "error"
                                  else "Procesado OK")
                tv.setCellWidget(i, 2, cb)
                combos.append((v, cb))
            tv.verticalHeader().setDefaultSectionSize(40)
            d.lay.addWidget(tv, 1)

            def guardar_():
                self.s["estados_ok"] = [v for v, cb in combos if cb.currentText() == "Procesado OK"]
                self.s["estados_error"] = [v for v, cb in combos if cb.currentText() == "Error"]
                guardar_settings(self.s)
                for it in self.filas:            # se revalida todo con la nueva configuracion
                    if it.get("bd_filas") is not None:
                        aplicar_validacion(it, it["bd_filas"], self.s["estados_ok"], self.s["estados_error"])
                self._refrescar_tree()
                d.accept()
            d.pie.addStretch(1)
            d.pie.addWidget(boton("Cancelar", "secundario", d.reject))
            d.pie.addWidget(boton("Guardar", "primario", guardar_))
            d.cerrar_pie()
            d.exec()
        conn = dict(self.conn)
        correr_en_hilo(self, lambda: consultar(conn, base, sql), fin)

    def abrir_archivo(self):
        ruta, _ = QFileDialog.getOpenFileName(self, "Abrir export de SSMS", _base_dir(),
                                              "Texto/CSV/TSV (*.txt *.csv *.tsv *.rpt);;Todos (*)")
        if ruta:
            self._cargar_filas(leer_archivo(ruta), os.path.basename(ruta))

    def _cargar_filas(self, filas, origen, resumen=""):
        """Carga una búsqueda nueva CONSERVANDO los marcados de antes (así se puede mezclar BD y log)."""
        marcados = [f for f in self.filas if f.get("chk")]
        claves = {f.get("clave") for f in marcados}
        nuevas = [f for f in filas if f.get("clave") not in claves]
        self.filas = marcados + nuevas
        self._limpiar_filtros_lista()
        txt = f"{len(nuevas)} comprobante(s) desde {origen}"
        if marcados:
            txt += f" · se conservaron {len(marcados)} marcado(s) de antes"
        txt += f" · {resumen}" if resumen else ""
        self._status(txt)
        self._avisar(f"{len(nuevas)} comprobante(s) cargados", "bien" if nuevas else "alerta")
        if self.filas and self.height() < 1000 and self.sec1.abierta:
            self.sec1.alternar(False, auto=True)       # pantalla baja: mas espacio para los resultados
        if self.filas and self.height() < 860 and self.sec2.abierta:
            self.sec2.alternar(False, auto=True)
        if self.tv.rowCount():
            self.tv.selectRow(0)
        if self._sp_configurado() and 0 < sum(1 for f in nuevas if f.get("fuente") == "BD") <= 300:
            self.consultar_sp_lista(silencioso=True)

    # ------------------------------------------------------------ lista
    def _clase(self, it) -> str:
        """'ok' (ya procesado bien), 'error' (quedo con error) o '' (sin estado)."""
        if "clase" in it:
            return it["clase"]
        return clasificar_estado(it.get("estado"), self.s["estados_ok"], self.s["estados_error"])

    def _tono_fila(self, it):
        """(fondo, letra) de la fila segun envío y validación."""
        if it["envio"].startswith("OK"):
            return self.tema["ok_soft"], None
        if it["envio"]:
            return self.tema["bad_soft"], None
        clase = self._clase(it)
        if clase == "ok":
            return self.tema["warn_soft"], None
        if clase == "error":
            return None, self.tema["bad"]
        return None, None

    def _limpiar_filtros_lista(self):
        for cb in (self.cb_f_fuente, self.cb_f_valid, self.cb_f_envio):
            cb.setCurrentIndex(0)
        self.e_filtro.blockSignals(True)
        self.e_filtro.clear()
        self.e_filtro.blockSignals(False)
        self._refrescar_tree()

    def _desmarcar_todo(self):
        for it in self.filas:
            it["chk"] = False
        self._refrescar_tree()

    def _hay_filtros(self):
        return (self.cb_f_fuente.currentText(), self.cb_f_valid.currentText(), self.cb_f_envio.currentText(),
                self.e_filtro.text().strip()) != (FILTRO_FUENTE[0], FILTRO_VALID[0], FILTRO_ENVIO[0], "")

    def _iids_visibles(self):
        return [self.tv.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in range(self.tv.rowCount())]

    def _fila_de(self, iid):
        for r in range(self.tv.rowCount()):
            if self.tv.item(r, 0).data(Qt.ItemDataRole.UserRole) == iid:
                return r
        return -1

    def _refrescar_tree(self):
        q = self.e_filtro.text().strip()
        fuente, valid, envio = self.cb_f_fuente.currentText(), self.cb_f_valid.currentText(), self.cb_f_envio.currentText()
        campos = self.COLS + ("numero_comprobante", "detalle_proceso", "id_externo")
        elegido = self._iid_actual()
        for it in self.filas:                          # emisor / est. / punto: del SP o de la trama / JSON
            u = ubicacion(it)
            it["emisor_vis"], it["est_vis"], it["punto_vis"] = u["emisor"], u["est"], u["punto"]
        self.tv.blockSignals(True)
        self.por_iid = {}
        visibles = []
        for i, it in enumerate(self.filas):
            if pasa_filtros(it, fuente, valid, envio, q, campos):
                iid = str(i)
                self.por_iid[iid] = it
                visibles.append(iid)
        self.tv.setRowCount(len(visibles))
        for r, iid in enumerate(visibles):
            self._pintar_fila(r, iid)
        self.tv.blockSignals(False)
        if elegido in self.por_iid:
            self.tv.selectRow(self._fila_de(elegido))
        self._contar_sel()
        if visibles:
            self.pila_lista.setCurrentIndex(0)
        else:
            self.lbl_vacio.setText("Ningún comprobante coincide con los filtros.\nUsa 'Limpiar' para verlos todos."
                                   if self.filas and self._hay_filtros() else
                                   "Aún no hay comprobantes.\n\n1. Elige base y tabla de tramas arriba\n"
                                   "2. Busca en la BD, lee un log o carga JSON (F5)\n3. Marca ☑ y envia")
            self.pila_lista.setCurrentIndex(1)
        if hasattr(self, "sec2"):
            self.sec2.refrescar_resumen()

    def _pintar_fila(self, r, iid):
        it = self.por_iid[iid]
        fondo, letra = self._tono_fila(it)
        tip = (f"{it.get('fuente_vis') or it.get('fuente', '')} · folio {it.get('folio', '')} · bill {it.get('bill', '')}\n"
               f"{it.get('validacion', '')}\n{it.get('detalle_proceso', '')}").strip()
        marca = QTableWidgetItem("")
        marca.setData(Qt.ItemDataRole.UserRole, iid)
        marca.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        marca.setCheckState(Qt.CheckState.Checked if it.get("chk") else Qt.CheckState.Unchecked)
        celdas = [marca] + [celda(it.get(c, ""), mono=c in self.MONO, derecha=c == "total") for c in self.COLS]
        for c, cel in enumerate(celdas):
            if fondo:
                cel.setBackground(QColor(fondo))
            if letra and c:
                cel.setForeground(QColor(letra))
            if c:
                cel.setToolTip(tip)
                if it.get("editado"):
                    fnt = cel.font()
                    fnt.setItalic(True)
                    cel.setFont(fnt)
            self.tv.setItem(r, c, cel)

    def _actualizar_fila(self, iid):
        r = self._fila_de(iid)
        if r >= 0:
            self.tv.blockSignals(True)
            self._pintar_fila(r, iid)
            self.tv.blockSignals(False)
            self.tv.scrollToItem(self.tv.item(r, 0))

    def _clic_cabecera(self, col):
        if col == 0:
            self._toggle_todos()
        else:
            self._ordenar(self.COLS[col - 1])

    def _ordenar(self, col):
        desc = not self._orden[1] if self._orden[0] == col else False
        self._orden = (col, desc)
        self.filas.sort(key=lambda f: (str(f.get(col, "")).isdigit(),
                                       int(f[col]) if str(f.get(col, "")).isdigit() else str(f.get(col, "")).lower()),
                        reverse=desc)
        self._refrescar_tree()

    # ---- casillas de marcado
    def _marcar(self, iids, valor):
        self.tv.blockSignals(True)
        for iid in iids:
            it = self.por_iid.get(iid)
            if it is not None:
                it["chk"] = valor
                r = self._fila_de(iid)
                if r >= 0:
                    self.tv.item(r, 0).setCheckState(Qt.CheckState.Checked if valor else Qt.CheckState.Unchecked)
        self.tv.blockSignals(False)
        self._contar_sel()

    def marcar_todos(self, valor=True):
        self._marcar(self._iids_visibles(), valor)

    def _toggle_todos(self):
        hijos = self._iids_visibles()
        todos = bool(hijos) and all(self.por_iid[i].get("chk") for i in hijos)
        self._marcar(hijos, not todos)

    def _click_tree(self, r, c):
        """Clic en la casilla: marca/desmarca."""
        if c == 0:
            iid = self.tv.item(r, 0).data(Qt.ItemDataRole.UserRole)
            self._marcar([iid], not self.por_iid[iid].get("chk"))

    def _seleccion(self):
        filas = sorted({i.row() for i in self.tv.selectedIndexes()})
        return [self.tv.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in filas]

    def _iid_actual(self):
        sel = self._seleccion() if hasattr(self, "tv") else []
        return sel[0] if len(sel) == 1 else None

    def _espacio_tree(self):
        """Barra espaciadora: marca/desmarca las filas seleccionadas (sirve con Shift/Ctrl)."""
        sel = self._seleccion()
        if sel:
            todas = all(self.por_iid[i].get("chk") for i in sel)
            self._marcar(sel, not todas)

    def _marcados(self):
        """Filas visibles que estan marcadas."""
        return [iid for iid in self._iids_visibles() if self.por_iid[iid].get("chk")]

    def _items_marcados(self):
        """TODOS los marcados, aunque los filtros los oculten (es lo que se envía)."""
        return [f for f in self.filas if f.get("chk")]

    def _contar_sel(self):
        n = len(self._items_marcados())
        visibles_marcados = len(self._marcados())
        self.btn_env_sel.setText(f"Enviar marcados ({n})")
        self.btn_env_sel.setEnabled(bool(n) and not self.enviando)
        self.btn_env_sec.setEnabled(bool(n) and not self.enviando)
        if ST:
            ST.pulso(self.btn_env_sel, bool(n) and not self.enviando, lambda: self.tema)
        hijos = self._iids_visibles()
        cab = self.tv.horizontalHeaderItem(0)
        if cab is not None:
            cab.setText("☑" if hijos and visibles_marcados == len(hijos) else "☐")
        txt = f"{len(hijos)} visible(s) de {len(self.filas)}" if self._hay_filtros() else f"{len(hijos)} comprobante(s)"
        dups = sum(1 for f in self.filas if f.get("clase") == "ok")
        errs = sum(1 for f in self.filas if f.get("clase") == "error")
        if dups:
            txt += f" · {dups} posible(s) duplicado(s)"
        if errs:
            txt += f" · {errs} con error"
        if n:
            txt += f" · {n} marcado(s)"
            if n > visibles_marcados:
                txt += f" ({n - visibles_marcados} oculto(s) por filtros)"
        self.lbl_conteo.setText(txt)
        self.lbl_conteo.setToolTip(txt)
        self.lbl_conteo.setStyleSheet(f"color: {self.tema['warn']};" if n > visibles_marcados else "")

    def sel_tree(self):
        self._contar_sel()
        iid = self._iid_actual()
        if self.enviando or iid is None or getattr(self, "_reseleccionando", False):
            return
        it = self.por_iid[iid]
        if it is not self.item_edit and self._edicion_sucia():
            r = preguntar3(self, "Cambios sin guardar",
                           f"El JSON de {self._nombre_item(self.item_edit)} tiene cambios sin guardar.\n\n"
                           "Sí = guardarlos\nNo = descartarlos\nCancelar = seguir editando")
            if r is None:
                self._seleccionar_item(self.item_edit)
                self.nb.setCurrentIndex(1)
                return
            if r and not self.guardar_edicion(silencioso=True):
                self._seleccionar_item(self.item_edit)
                return
            it = self.por_iid.get(self._iid_actual() or "", it)
        self.entrada.setPlainText(it["trama"])
        self._mostrar(it["trama"], it)

    def _limpiar_resumen(self):
        while self.g_resumen.count():
            w = self.g_resumen.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()

    def _mostrar(self, trama, item=None):
        try:
            r = decodificar(trama)
        except Exception as ex:
            self._mb_ed(error, "No se pudo desofuscar", str(ex))
            return
        self.salida.setPlainText(r["texto"])
        self._cargar_editor(r["texto"], item)
        self._limpiar_resumen()
        for i, (k, v) in enumerate(r["resumen"].items()):   # compacto: "Clave  valor" en 2 columnas
            v = str(v)
            self.g_resumen.addWidget(QLabel(k, objectName="suave"), i // 2, (i % 2) * 2)
            val = etiqueta(v if len(v) <= 34 else v[:32] + "…", "conteo")
            val.setToolTip(v)
            self.g_resumen.addWidget(val, i // 2, (i % 2) * 2 + 1)
        self.g_resumen.setColumnStretch(1, 1)
        self.g_resumen.setColumnStretch(3, 1)
        self._status(f"{item['numero_comprobante'] if item else 'Trama pegada'} · {r['formato']} · {r['metodo']} · "
                     f"{r['bytes_b64']} -> {r['bytes_out']} bytes")
        det = item["detalle_proceso"] if item else ""
        pintar(self.lbl_det, f"detalle_proceso: {det[:300]}" if det else "", "muted")
        self._marcar_hits()
        self.nb.setCurrentIndex(0)

    # ------------------------------------------------------------ API
    def _refrescar_api(self):
        u = urllib.parse.urlparse(self.s["url_envio"])
        destino = u.netloc or "sin URL"   # la ruta completa se ve en Configurar
        usr = usuario_api_guardado(self.s) if self.s["modo_auth"] != MODOS_AUTH[3] else ""
        listo = self.s["modo_auth"] == MODOS_AUTH[3] or bool(usr and self.s.get("clave_api"))
        cfg = getattr(self, "_cred_config", None)
        if not listo and cfg and self.s["modo_auth"] != MODOS_AUTH[3]:
            usr, listo = f"{cfg[0][:12]} (config)", True
        ses = f" · {usr[:24]}" if usr else (" · sin clave" if self.s["modo_auth"] != MODOS_AUTH[3] else "")
        modo_corto = {MODOS_AUTH[0]: "Bearer", MODOS_AUTH[1]: "Basic", MODOS_AUTH[2]: "Headers",
                      MODOS_AUTH[3]: "Sin auth"}.get(self.s["modo_auth"], self.s["modo_auth"])
        self._pildora(self.pill_api, f"{destino} · {modo_corto}{ses}", "ok" if listo else "")

    def abrir_api(self):
        d = DialogoAPI(self, self.s, getattr(self, "_cred_config", None))   # cambio v2.8
        d.exec()
        if d.guardado:
            guardar_settings(self.s)
            self.cliente = None          # se recrea con la configuracion y credenciales nuevas
            self._refrescar_api()

    def _olvidar_credenciales(self):
        if preguntar(self, "Credenciales", "¿Borrar el usuario y la clave del API guardados en este equipo?"):
            self.s["usuario_api"], self.s["clave_api"] = "", ""
            guardar_settings(self.s)
            self._invalidar_sesion()

    def _invalidar_sesion(self):
        self.cliente = None
        self._refrescar_api()

    def _obtener_cliente(self):
        if self.cliente:
            return self.cliente
        usr = clave = ""
        if self.s["modo_auth"] != MODOS_AUTH[3]:
            usr, clave = usuario_api_guardado(self.s), descifrar_clave(self.s.get("clave_api", ""))
            if (not usr or not clave) and getattr(self, "_cred_config", None):
                usr, clave = self._cred_config[:2]          # del mySatcom.config: solo en memoria, no se guarda
            if not usr or not clave:                 # solo pregunta si no hay credenciales guardadas
                d = DialogoCredencialesAPI(self, self.s)
                d.exec()
                if not d.resultado:
                    return None
                usr, clave, guardar_ = d.resultado
                if guardar_:
                    self.s["usuario_api"], self.s["clave_api"] = cifrar_clave(usr), cifrar_clave(clave)   # cambio v2.9.2
                    guardar_settings(self.s)
        self.cliente = ClienteAPI(self.s, usr, clave)
        self._refrescar_api()
        return self.cliente

    def probar_bd(self):
        if not self.conn:
            info(self, "Base de datos", "Aún no hay conexión. Usa 'Conectar...' (ahí también puedes probar).")
            return
        conn, base, tabla_, col = dict(self.conn), self.cb_db.currentText(), self.cb_tabla.currentText(), self.cb_col.currentText()
        ejecutar_prueba(self, "Prueba de conexión a la base de datos", lambda: probar_bd(conn, base, tabla_, col))

    def probar_api(self):
        cli = self._obtener_cliente() if self.s["modo_auth"] != MODOS_AUTH[3] else None
        if self.s["modo_auth"] != MODOS_AUTH[3] and not cli:
            return
        s = dict(self.s)

        def al_terminar(pasos):
            sug = next((t for n, t in pasos if n == "sugerida"), "")          # nuevo v2.6
            if sug and preguntar(self, "Puerto de FLIP", "La URL de envío no apunta al API de FLIP.\n\n"
                                 "¿Cambiarla a %s?" % sug):
                self.s["url_envio"] = sug
                self.cliente = None
                guardar_settings(self.s)
                self._refrescar_api()
            if any(n == "err" and ("Login" in t or "credenciales" in t) for n, t in pasos):
                self._invalidar_sesion()
                advertir(self, "Credenciales", "El API rechazo el usuario/clave guardados.\nCambialos en API > Configurar...")
        ejecutar_prueba(self, "Prueba de conexión al API", lambda: probar_api(s, cli), al_terminar)

    # ------------------------------------------------------------ secuenciales
    def _toggle_avanzado(self):
        ver = not self.f_avanzado.isVisible()
        self.f_avanzado.setVisible(ver)
        self.btn_avanzado.setText("Avanzado ▴" if ver else "Avanzado ▾")
        if ver and ST:
            ST.fundir(self.f_avanzado)

    def _abrir_cambiar_sec(self):
        ver = not self.f_sec_cambiar.isVisible()
        self.f_sec_cambiar.setVisible(ver)
        self.btn_cambiar_sec.setText("Cambiar ▴" if ver else "Cambiar ▾")
        if ver and ST:
            ST.fundir(self.f_sec_cambiar)

    def _toggle_sec(self, silencioso=False):
        self.s["proteger_sec"] = self.chk_proteger.isChecked()
        self._refrescar_pill_sec()
        self.cb_sec_db.setEnabled(self.chk_proteger.isChecked())
        self.cb_sec_tabla.setEnabled(self.chk_proteger.isChecked())
        if not self.chk_proteger.isChecked():
            self._sec_msg("Sin proteccion: los secuenciales quedaran como los deje el API", "warn")
        elif not silencioso:
            self.cargar_info_sec()

    def cargar_tablas_sec(self):
        base = self.cb_sec_db.currentText()
        self._rotular_sec()
        if not (self.conn and base):
            return
        conn = dict(self.conn)

        def fin(tablas, err):
            if self.cb_sec_db.currentText() != base:
                return                       # resultado de una base que ya no esta elegida
            self.sec_info = None
            if err:
                self._sec_msg(mensaje_sql(err)[:120], "bad")
                return
            pref = self.s["sec_tabla"]
            if pref not in tablas:
                pref = next((t for t in tablas if t.lower().endswith(".sc_emision_documento")), "")
            poner_items(self.cb_sec_tabla, tablas, pref)
            self._rotular_sec()
            if not tablas:
                self._sec_msg("No hay tablas con columna num_siguiente en esta base", "warn")
            else:
                self.cargar_info_sec()
        correr_en_hilo(self, lambda: listar_tablas_secuenciales(conn, base), fin)

    def cargar_info_sec(self):
        base, tabla_ = self.cb_sec_db.currentText(), self.cb_sec_tabla.currentText()
        if not (self.conn and base and tabla_):
            return
        conn = dict(self.conn)

        def fin(info_, err):
            if (self.cb_sec_db.currentText(), self.cb_sec_tabla.currentText()) != (base, tabla_):
                return                       # el usuario ya eligio otra tabla: resultado viejo
            if err:
                self.sec_info = None
                self._sec_msg(str(err)[:140], "bad")
                return
            self.sec_info = info_
            self.s["sec_base"], self.s["sec_tabla"] = base, tabla_
            self._refrescar_pill_sec()
            if self.chk_proteger.isChecked():
                self._sec_msg(f"Listo ({info_['valor']})", "ok")
        correr_en_hilo(self, lambda: info_tabla_sec(conn, base, tabla_), fin)

    # ---- pendiente de restaurar: se guarda en ajustes para sobrevivir a un cierre o caida
    def _guardar_pendiente(self, ctx):
        self.s["sec_pendiente"] = {"servidor": ctx["conn"]["servidor"], "base": ctx["base"],
                                   "tabla": ctx["tabla"], "copia": ctx["copia"]}
        guardar_settings(self.s)

    def _limpiar_pendiente(self, ctx):
        if self.sec_copia is not None and self.sec_copia["copia"] == ctx["copia"]:
            self.sec_copia = None
        self._refrescar_pill_sec()
        if (self.s.get("sec_pendiente") or {}).get("copia") == ctx["copia"]:
            self.s["sec_pendiente"] = None
            guardar_settings(self.s)

    def _revisar_pendiente_guardado(self):
        """Al conectar: si quedo una restauración pendiente de una sesión anterior, la ofrece."""
        p = self.s.get("sec_pendiente")
        if not p or self.sec_copia or not self.conn or p.get("servidor") != self.conn["servidor"]:
            return
        conn = dict(self.conn)

        def fin(info_, err):
            if err:
                advertir(self, "Secuenciales", f"Quedo pendiente restaurar desde {p['copia']} "
                         f"(sesion anterior), pero no se pudo leer la tabla:\n{mensaje_sql(err)}")
                return
            ctx = {"conn": conn, "base": p["base"], "tabla": p["tabla"], "copia": p["copia"], "info": info_}
            self.sec_copia = ctx
            self._sec_msg(f"Pendiente restaurar desde {p['copia']}", "bad")
            self._revisar_restauracion(ctx, "Quedó pendiente de una sesión anterior (el programa se cerró "
                                            "antes de restaurar).")
        correr_en_hilo(self, lambda: info_tabla_sec(conn, p["base"], p["tabla"]), fin)

    def _revisar_restauracion(self, ctx, intro="", aviso=""):
        """Compara contra la copia y, si el usuario confirma, restaura las filas que cambiaron."""
        def fin(res, err):
            if err:
                t = str(err).lower()
                if "invalid object name" in t or "nombre de objeto" in t or "no such table" in t:
                    if preguntar(self, "Secuenciales", f"La copia {ctx['copia']} ya no existe en la BD.\n\n"
                                 "¿Olvidar esta restauración pendiente?", alerta=True):
                        self._limpiar_pendiente(ctx)
                        self._sec_msg("Pendiente olvidado (la copia no existia)", "warn")
                    return
                error(self, "Secuenciales", f"No se pudo comparar con la copia {ctx['copia']}:\n"
                      f"{mensaje_sql(err)}\n\nLa copia sigue en la BD: usa 'Restaurar desde copia...'.")
                return
            filas, nuevas = res["filas"], res["nuevas"]
            aviso_total = aviso
            subidas = [f for f in filas if f["antes"] is not None and f["ahora"] is not None
                       and int(f["ahora"]) > int(f["antes"])]
            if ctx.get("emitidos") and subidas:            # cambio v2.9.2: con emitidos, bajar una fila que subió
                filas = [f for f in filas if f not in subidas]   # haría que el próximo comprobante repita el número
                txt = (f"No se devuelven {len(subidas)} fila(s) que subieron ({ctx['info']['llave']}: "
                       f"{', '.join(str(f['llave']) for f in subidas[:10])}): el API emitió {ctx['emitidos']} "
                       "comprobante(s) y bajarlas repetiría esos números.")
                self._log(txt + "\n", "info")
                aviso_total += ("\n" if aviso_total else "") + txt
                if not filas:
                    self._limpiar_pendiente(ctx)
                    self._sec_msg("Queda el aumento del API (hubo emitidos)", "ok")
                    info(self, "Secuenciales", txt + f"\n\nCopia de respaldo: {ctx['copia']}")
                    return
            if nuevas:
                aviso_total += (("\n" if aviso_total else "") +
                                f"Hay {len(nuevas)} fila(s) nuevas que no existian en la copia "
                                f"({ctx['info']['llave']}: {', '.join(map(str, nuevas[:10]))}). No se tocan.")
            if not filas:
                self._log(f"Secuenciales sin cambios respecto a {ctx['copia']}.\n", "info")
                self._limpiar_pendiente(ctx)
                info(self, "Secuenciales", "Los secuenciales no cambiaron: no hay nada que restaurar."
                     + (f"\n\n{aviso_total}" if aviso_total else ""))
                return
            d = DialogoRestaurar(self, ctx["tabla"], ctx["copia"], ctx["info"], filas, intro, aviso_total,
                                 pregunta=bool(ctx.get("pregunta")))
            d.exec()
            if d.decision == "restaurar":
                self._aplicar_restauracion(ctx, filas)
            elif d.decision == "descartar":
                self._log(f"Secuenciales dejados con lo que sumó el API (copia de respaldo {ctx['copia']}).\n", "info")
                self._sec_msg("Secuenciales con lo que sumó el API", "ok")
                self._limpiar_pendiente(ctx)
            else:
                self._log(f"Restauracion pospuesta. Copia pendiente: {ctx['copia']}\n", "err")
                self._sec_msg(f"Pendiente restaurar desde {ctx['copia']}", "bad")
        correr_en_hilo(self, lambda: diferencias_secuenciales(ctx["conn"], ctx["base"], ctx["tabla"],
                                                              ctx["copia"], ctx["info"]), fin)

    def _aplicar_restauracion(self, ctx, filas):
        def fin(res, err):
            if err:
                error(self, "Secuenciales", f"No se restauro nada (se deshizo todo):\n{mensaje_sql(err)}"
                      "\n\nLa restauración sigue pendiente.")
                self._sec_msg(f"Pendiente restaurar desde {ctx['copia']}", "bad")
                return
            hechos, saltados = res
            for f in filas:
                if f["llave"] not in saltados:
                    self._log(f"Secuencial {ctx['info']['llave']}={f['llave']}: {f['ahora']} -> {f['antes']}\n", "ok")
            if saltados:
                self._log(f"No restauradas (cambiaron otra vez durante la revision): {saltados}\n", "err")
                self._sec_msg(f"Restaurados {hechos}; {len(saltados)} cambiaron otra vez: revisa", "warn")
                advertir(self, "Secuenciales", f"Restaurados: {hechos}\nNo restaurados: {len(saltados)} "
                         "(cambiaron mientras revisabas).\nVuelve a abrir 'Restaurar desde copia...' para revisarlos.")
                return                       # queda pendiente para revisar esas filas
            self._limpiar_pendiente(ctx)
            self._sec_msg(f"Restaurados {hechos} secuencial(es) desde {ctx['copia']}", "ok")
            self._avisar(f"Secuenciales restaurados: {hechos}")
            info(self, "Secuenciales", f"Restaurados y verificados: {hechos}")
        correr_en_hilo(self, lambda: restaurar_secuenciales(ctx["conn"], ctx["base"], ctx["tabla"],
                                                            ctx["copia"], ctx["info"], filas), fin)

    def ver_secuenciales(self):
        if not self.conn or not self.sec_info:
            info(self, "Secuenciales", "Conéctate y elige la tabla de secuenciales.")
            return
        marcados = self._items_marcados()
        base_items = marcados or list(self.por_iid.values())
        emisores = {it["id_emisor"] for it in base_items if it.get("id_emisor")}
        copia = self.sec_copia["copia"] if self.sec_copia else ""
        self._ventana_sec = VentanaSecuenciales(self, dict(self.conn), self.cb_sec_db.currentText(),
                                                self.cb_sec_tabla.currentText(), self.sec_info, emisores, copia)

    def restaurar_manual(self):
        if self.enviando:
            info(self, "Secuenciales", "Espera a que termine el envío.")
            return
        if not self.conn or not self.sec_info:
            info(self, "Secuenciales", "Conéctate y elige la tabla de secuenciales.")
            return
        base, tabla_, info_ = self.cb_sec_db.currentText(), self.cb_sec_tabla.currentText(), self.sec_info
        conn = dict(self.conn)

        def fin(copias, err):
            if err:
                error(self, "Secuenciales", mensaje_sql(err))
                return
            if not copias:
                info(self, "Secuenciales", f"No hay copias de {tabla_} en {base}.")
                return
            d = Dialogo(self, "Elegir copia", "Copias disponibles (la más reciente primero)")
            d.resize(620, 400)
            lista = QListWidget()
            for nombre, fecha in copias:
                lista.addItem(f"{fecha}   {nombre}")
            lista.setCurrentRow(0)
            d.lay.addWidget(lista, 1)

            def elegir():
                fila_ = lista.currentRow()
                if fila_ < 0:
                    return
                d.accept()
                nombre, fecha = copias[fila_]
                ctx = {"conn": conn, "base": base, "tabla": tabla_, "copia": nombre, "info": info_}
                aviso = ""
                if self.sec_copia and self.sec_copia["copia"] == nombre:
                    ctx = self.sec_copia
                elif fila_ > 0 or not self.sec_copia:
                    aviso = (f"Esta copia es del {fecha}. Si se facturo despues de esa hora, restaurarla "
                             "hará que se repitan números ya usados. Revisa bien las diferencias.")
                self._revisar_restauracion(ctx, aviso=aviso)
            lista.itemDoubleClicked.connect(lambda _: elegir())
            d.pie.addStretch(1)
            d.pie.addWidget(boton("Cancelar", "secundario", d.reject))
            d.pie.addWidget(boton("Comparar y restaurar...", "primario", elegir))
            d.cerrar_pie()
            d.exec()
        correr_en_hilo(self, lambda: listar_copias(conn, base, tabla_), fin)

    # ------------------------------------------------------------ envio
    def iniciar_envio(self, solo_sel: bool, items=None, manual=False):
        if self.enviando:
            return
        if _en_solo_lectura():                       # nuevo: candado de solo lectura puesto desde el Centro
            info(self, "Candado de solo lectura", "El candado de solo lectura está puesto: no se envía nada al API "
                 "ni se tocan secuenciales.\n\nSe quita desde el Centro de herramientas (botón Candado). "
                 "Restaurar una copia de secuenciales sí está permitido.")
            return
        if items is None and self._edicion_sucia():
            r = preguntar3(self, "Cambios sin guardar",
                           f"El JSON de {self._nombre_item(self.item_edit)} tiene cambios sin guardar.\n\n"
                           "Sí = guardarlos y seguir\nNo = enviar sin esos cambios\nCancelar = volver")
            if r is None:
                self.nb.setCurrentIndex(1)
                return
            if r and not self.guardar_edicion(silencioso=True):
                return
        if not solo_sel and self._fuente() != "bd":
            solo_sel = True                           # desde log / manual solo se envian los marcados
        if items is not None:
            a_enviar = list(items)
        else:
            a_enviar = self._items_marcados() if solo_sel else [self.por_iid[i] for i in self._iids_visibles()]
        if not a_enviar:
            info(self, "Envío", "Marca al menos un comprobante (casilla de la lista)." if solo_sel
                 else "No hay comprobantes listados.")
            return
        proteger = self.chk_proteger.isChecked()
        sec_ok = bool(self.conn and self.sec_info and (self.sec_info.get("base"), self.sec_info.get("tabla")) ==
                      (self.cb_sec_db.currentText(), self.cb_sec_tabla.currentText()))
        if manual and not sec_ok:
            info(self, "Asignar secuencial", "Para asignar secuenciales primero elige la tabla de secuenciales:\n\n"
                 "1 · Conexión y tablas  >  fila 'Proteger secuenciales'  >  botón 'Cambiar'\n"
                 "(base sat_catalogo, tabla dbo.sc_emision_documento).\n\n"
                 "Cuando diga 'Listo (ed_num_siguiente)' vuelve a intentar.")
            self.sec1.alternar(True)
            return
        if proteger and not (self.conn and self.sec_info):
            advertir(self, "Secuenciales", "Elige la tabla de secuenciales (fila 'Proteger secuenciales') "
                     "o desmarca la proteccion antes de enviar.")
            self.sec1.alternar(True)
            return
        if proteger and (self.sec_info.get("base"), self.sec_info.get("tabla")) != \
                (self.cb_sec_db.currentText(), self.cb_sec_tabla.currentText()):
            self.cargar_info_sec()
            info(self, "Secuenciales", "Se esta leyendo la tabla de secuenciales elegida; intenta de nuevo.")
            return
        if self.sec_copia:
            advertir(self, "Secuenciales", f"Hay una restauracion pendiente de la copia\n{self.sec_copia['copia']}.\n"
                     "Restaurala primero con 'Restaurar desde copia...'.")
            return
        destino = type("Destino", (), {"url_envio": self.s["url_envio"], "modo": self.s["modo_auth"]})()
        d = DialogoConfirmarEnvio(self, a_enviar, destino, proteger, self.cb_sec_tabla.currentText(),
                                  lambda it: self._clase(it) == "ok", sec_ok=sec_ok, manual=manual)
        d.exec()
        if not d.resultado:
            return
        items = d.resultado                           # se envian estos objetos aunque la lista cambie
        proteger, plan, no_bajar = bool(d.proteger and sec_ok), None, False
        if d.manual and sec_ok:                       # grid tipo Excel: fila + secuencial por comprobante
            conn_s, base_s, tabla_s, info_s = dict(self.conn), self.cb_sec_db.currentText(), \
                self.cb_sec_tabla.currentText(), self.sec_info

            def leer(progreso):
                filas = leer_tabla_secuenciales(conn_s, base_s, tabla_s, info_s)
                describir_secuenciales(conn_s, base_s, info_s, filas)          # emisor / establecimiento / punto
                por_sp, nota = self._resolver_con_sp(items, progreso)         # lo que dice el SP del cliente
                return filas, por_sp, nota
            res, err = self._en_hilo_modal("Leyendo secuenciales", leer)
            if err:
                error(self, "Secuenciales", f"No se pudo leer la tabla de secuenciales:\n{mensaje_sql(err)}")
                return
            filas_sec, por_sp, nota_sp = res
            if nota_sp:
                self._status(nota_sp)
            self._aplicar_sp([it for it in items if it.get("fuente") == "BD"], por_sp)
            proteger = True                            # se saca copia; al final se pregunta qué hacer
            estado = None
            while True:                                # paso 1 (grupos) <-> paso 2 (números)
                a = DialogoArmarGrupos(self, items, filas_sec, por_sp, self.s.get("mapa_sec") or {}, estado)
                a.exec()
                if not a.resultado:
                    return
                estado = a.estado
                g = DialogoSecuencialManual(self, [], filas_sec, self.sec_info, proteger,
                                            self.s.get("mapa_sec") or {}, grupos_def=a.resultado)
                g.exec()
                if g.resultado != "volver":
                    break
            if not g.resultado:
                return
            items = [x[0] for x in g.resultado]
            plan = {id(x[0]): (x[1], x[2], x[3]) for x in g.resultado}
            no_bajar = False
            self.s["sec_fila_manual"] = g.fila_def
        # ---- último paso (cualquier forma de envío): resumen con filtros, editar JSON o quitar
        if plan:
            nota = (f"Secuencial asignado a mano en {len({p[0] for p in plan.values()})} consecutivo(s); se saca copia "
                    "antes y al terminar te pregunto si restaurar")
        elif proteger:
            nota = f"Secuenciales protegidos: copia antes y se restauran al terminar ({self.cb_sec_tabla.currentText()})"
        else:
            nota = "Secuenciales SIN protección: quedan como los deje el API"
        rs = DialogoResumenEnvio(self, self, items, destino, plan, filas_sec if plan else None, nota)
        rs.exec()
        if not rs.resultado:
            self._status("Envío cancelado en el resumen (no se tocó ningún secuencial)", "warn")
            return
        items = rs.resultado
        if plan:
            plan = {k: v for k, v in plan.items() if k in {id(it) for it in items}}
        cli = self._obtener_cliente()                 # credenciales del API: solo aqui, al final y si faltan
        if not cli:
            self._status("Envío cancelado: sin credenciales del API (no se tocó ningún secuencial)", "warn")
            return
        self._bloquear_envio(True)                    # evita doble clic mientras se saca la copia
        if proteger or plan:
            base, tabla_, info_, conn = self.cb_sec_db.currentText(), self.cb_sec_tabla.currentText(), self.sec_info, \
                dict(self.conn)
            self._status("Sacando copia de los secuenciales...")

            def fin(copia, err):
                if err:
                    self._bloquear_envio(False)
                    error(self, "Secuenciales", "No se pudo crear la copia de los secuenciales; "
                          f"NO se envio nada.\n\n{mensaje_sql(err)}")
                    self._status("Envío cancelado: sin copia de secuenciales", "bad")
                    return
                ctx = {"conn": conn, "base": base, "tabla": tabla_, "copia": copia, "info": info_,
                       "pregunta": bool(plan)}
                if proteger:
                    self.sec_copia = ctx
                    self._guardar_pendiente(ctx)
                else:                                 # solo respaldo: al final queda el aumento del API
                    self._ctx_aumento = dict(ctx, no_bajar=no_bajar)
                self._sec_msg(f"Copia creada: {copia}", "ok")
                self._arrancar_envio(cli, items, copia, plan, ctx if plan else None)
            self._sec_msg(f"Creando copia de {tabla_} (espera máx. {ESPERA_BLOQUEO_MS // 1000} s si está ocupada)...", "muted")   # nuevo v2.7
            correr_en_hilo(self, lambda: crear_copia_secuenciales(conn, base, tabla_), fin)
        else:
            self._arrancar_envio(cli, items, None)

    def _bloquear_envio(self, bloquear: bool):
        self.enviando = bloquear
        for b in (self.btn_env_sel, self.btn_env_sec, self.btn_env_all, self.btn_buscar):
            b.setEnabled(not bloquear)
        self.btn_detener.setEnabled(bloquear)
        self._contar_sel()

    def _arrancar_envio(self, cli, items, copia, plan=None, sec=None):
        try:
            pausa = max(0.0, float(self.s["pausa_ms"]) / 1000.0)
        except ValueError:
            pausa = 0.3
        self.carpeta_log = None
        if self.s["guardar_log"]:
            self.carpeta_log = os.path.join(_datos_dir(), "logs_envio", datetime.now().strftime("%Y%m%d_%H%M%S"))   # cambio: _datos_dir()
            os.makedirs(self.carpeta_log, exist_ok=True)
        guardar_settings(self.s)
        self._bloquear_envio(True)
        self.detener.clear()
        self.resultados = []
        self.progreso.setRange(0, len(items))
        self.progreso.setValue(0)
        self.lbl_prog.setText("")
        self.nb.setCurrentIndex(2)
        self._log(f"=== {datetime.now():%Y-%m-%d %H:%M:%S} · {len(items)} comprobante(s) -> {cli.url_envio}\n", "info")
        if copia:
            self._log(f"Copia de secuenciales: {copia}\n", "info")
        if plan:
            self._log(f"Secuencial asignado a mano en {sec['tabla']} ({len(plan)} comprobante(s))\n", "info")
        threading.Thread(target=self._worker_envio, args=(cli, items, pausa, plan, sec), daemon=True).start()

    def _worker_envio(self, cli, items, pausa, plan=None, sec=None):
        total, ok, err = len(items), 0, 0
        try:
            for n, it in enumerate(items, 1):
                if self.detener.is_set():
                    en_ui(self._log, f"--- Detenido por el usuario ({n - 1}/{total}) ---\n", "err")
                    break
                ok, err = self._enviar_uno(cli, it, n, total, ok, err, (plan or {}).get(id(it)), sec)
                if n < total and pausa and not self.detener.is_set():
                    time.sleep(pausa)
        except Exception as ex:                       # nunca dejar el envio "colgado"
            registrar_error("Fallo inesperado en el envío", ex)
            en_ui(self._log, f"--- Error inesperado, envio detenido: {ex} ---\n", "err")
        finally:
            en_ui(self._fin_envio, ok, err)

    def _enviar_uno(self, cli, it, n, total, ok, err, plan_it=None, sec=None):
        """Corre en el hilo de envío: no toca la interfaz ni los datos de la lista (eso va por en_ui).
        Con plan_it=(llave, número, clave_mapa): pone el secuencial, envia y verifica que el API lo uso."""
        payload, sec_txt, foto, antes = "", "", None, None
        if plan_it:
            llave, num, clave_mapa = plan_it
            en_ui(self._log, f"[{n}/{total}] Poniendo el secuencial {num} en {sec['info']['llave']}={llave}"
                             f" (espera máx. {ESPERA_BLOQUEO_MS // 1000} s si la fila está ocupada)...\n", "info")   # nuevo v2.7
            try:
                antes = asignar_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave, num)
                en_ui(self._log, f"[{n}/{total}] {sec['info']['llave']}={llave}: {antes} -> {num}\n", "info")
                try:                                   # foto de toda la tabla: si el API usa otra fila, se sabe cual
                    foto = {str(f["llave"]): f["valor"] for f in
                            leer_tabla_secuenciales(sec["conn"], sec["base"], sec["tabla"], sec["info"])}
                except Exception:
                    foto = None
            except Exception as ex:
                self.detener.set()
                resultado = {"Fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "ID": it["id"],
                             "NumeroComprobante": it["numero_comprobante"], "IdExterno": it["id_externo"],
                             "Editado": "Si" if it.get("editado") else "No", "Fila secuencial": llave,
                             "Secuencial": num, "Estado": "ERROR secuencial",
                             "Respuesta": f"No se pudo poner el secuencial {num} en {llave}: {mensaje_sql(ex)}. "
                                          "No se envió y se detuvo el envío."}
                en_ui(self._progreso, it, resultado, "err", n, total, ok, err + 1)
                return ok, err + 1
        try:
            payload = decodificar(it["trama"])["raw_texto"]
            json.loads(payload)
            en_ui(self._log, f"[{n}/{total}] Enviando {it['numero_comprobante'] or it['id']} al API "
                             f"(espera máx. {TIMEOUT_API_SEG} s)...\n", "info")   # nuevo v2.7
            status, cuerpo = cli.enviar(payload)
            estado, tag = f"HTTP {status}", "ok"
            motivo = sin_numero_fiscal(cuerpo)            # nuevo v2.9: 200 no siempre es emitido
            if motivo:
                nem = cli.nemonico()
                pista = (f" Ojo: el API procesa con el emisor del usuario ({nem}); si la trama es de otro emisor, "
                         f"usa un usuario de Servicios de ese emisor (usuario&NEMONICO)." if nem else "")
                estado, tag = f"HTTP {status} · NO EMITIDO", "err"
                cuerpo = f"{motivo}{pista} Respuesta: {cuerpo}"
                err += 1
            else:
                ok += 1
        except urllib.error.HTTPError as e:
            estado, tag = f"HTTP {e.code}", "err"
            try:
                cuerpo = e.read().decode("utf-8", errors="replace").strip() or str(e.reason)
            except Exception:
                cuerpo = str(e.reason)
            err += 1
        except Exception as ex:
            estado, tag, cuerpo = "ERROR", "err", str(ex)
            if isinstance(ex, (socket.timeout, TimeoutError)) or "timed out" in str(ex).lower():   # nuevo v2.7
                estado = "SIN RESPUESTA"
                cuerpo = (f"El API no respondió en {TIMEOUT_API_SEG} s. Puede que sí haya emitido: revisa el "
                          "comprobante en mySatcom antes de reenviarlo. Envío detenido.")
                self.detener.set()
            err += 1
        if plan_it:                                    # el API debio dejar la fila en numero + 1
            try:
                ahora = int(leer_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave))
            except Exception as ex:
                ahora = None
                cuerpo = f"[No se pudo leer el secuencial despues de enviar: {mensaje_sql(ex)}] " + str(cuerpo)
            if ahora == num + 1:
                sec_txt = f"sec {num}"
                if tag == "ok":
                    en_ui(self._aprender_fila, clave_mapa, llave)
            elif ahora == num and tag != "ok":
                sec_txt = f"sec {num} sin usar"
            else:
                self.detener.set()
                if tag == "ok":
                    ok, err, tag = ok - 1, err + 1, "err"
                otra = ""
                if foto is not None:
                    try:
                        hoy = {str(f["llave"]): f["valor"] for f in
                               leer_tabla_secuenciales(sec["conn"], sec["base"], sec["tabla"], sec["info"])}
                        usadas = [(k, foto[k], v) for k, v in hoy.items() if k in foto and k != str(llave)
                                  and v is not None and foto[k] is not None and int(v) > int(foto[k])]
                        if len(usadas) == 1:
                            k, a, b = usadas[0]
                            otra = (f" El API uso la fila {k} ({a} -> {b}): emitio con el numero {a} de esa fila. "
                                    f"Para este hotel/terminal/tipo elige la fila {k}.")
                            en_ui(self._aprender_fila, clave_mapa, k)
                    except Exception:
                        pass
                if ahora == num:
                    estado += " · secuencial NO usado"
                    cuerpo = (f"El API respondio pero la fila {llave} sigue en {num}: no uso este secuencial."
                              + (otra or " Usa otra fila o no emitio el comprobante.")
                              + f" Envio detenido. Respuesta: {cuerpo}")
                else:
                    estado += " · revisar secuencial"
                    cuerpo = (f"La fila {llave} quedo en {ahora} y se esperaba {num + 1}. Envio detenido para "
                              f"revisar. Respuesta: {cuerpo}")
                sec_txt = f"sec {num} revisar"
        if plan_it and antes is not None:              # nuevo v2.9.2: se devuelve ENSEGUIDA (como Pendientes), no al
            try:                                       # final: si se cierra o se cae, el punto no queda con números viejos
                despues = int(leer_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave))
                if despues in (num, num + 1) and int(antes) > despues:   # solo si nadie más usó la fila
                    asignar_secuencial(sec["conn"], sec["base"], sec["tabla"], sec["info"], llave, int(antes))
                    en_ui(self._log, f"[{n}/{total}] {sec['info']['llave']}={llave}: devuelto a {antes}\n", "info")
            except Exception as ex:
                en_ui(self._log, f"[{n}/{total}] No se pudo devolver {sec['info']['llave']}={llave} a {antes} ahora "
                                 f"({mensaje_sql(ex)}): se revisa al final con la copia.\n", "err")
        if self.carpeta_log:
            base = re.sub(r"[^\w\-]+", "_", f"{it['numero_comprobante']}_{it['id']}")
            try:
                with open(os.path.join(self.carpeta_log, base + "_request.json"), "w", encoding="utf-8") as f:
                    f.write(payload)
                with open(os.path.join(self.carpeta_log, base + "_response.txt"), "w", encoding="utf-8") as f:
                    f.write(f"{estado}\n{cuerpo}")
            except OSError:
                pass
        resultado = {"Fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "ID": it["id"],
                     "NumeroComprobante": it["numero_comprobante"], "IdExterno": it["id_externo"],
                     "Editado": "Si" if it.get("editado") else "No",
                     "Fila secuencial": plan_it[0] if plan_it else "", "Secuencial": plan_it[1] if plan_it else "",
                     "Estado": estado + (f" · {sec_txt}" if sec_txt else ""), "Respuesta": cuerpo}
        en_ui(self._progreso, it, resultado, tag, n, total, ok, err)
        return ok, err

    def _aprender_fila(self, clave, llave):
        """Recuerda que fila usa el API para ese hotel/terminal/tipo (sugerencia la proxima vez)."""
        if clave.strip("|"):
            self.s.setdefault("mapa_sec", {})[clave] = str(llave)

    def _log(self, linea, tag):
        if not hasattr(self, "_lineas_log"):
            self._lineas_log = []
        self._lineas_log.append((linea, tag))
        self._escribir_log(linea, tag)

    def _escribir_log(self, linea, tag):
        cur = self.log_txt.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor({"ok": self.tema["ok"], "err": self.tema["bad"], "info": self.tema["muted"]}.get(tag, self.tema["ink"])))
        cur.insertText(linea, fmt)
        self.log_txt.setTextCursor(cur)
        self.log_txt.ensureCursorVisible()

    def _recolorear_log(self):
        self.log_txt.clear()
        for linea, tag in getattr(self, "_lineas_log", []):
            self._escribir_log(linea, tag)

    def _progreso(self, it, resultado, tag, n, total, ok, err):
        estado = resultado["Estado"]
        it["envio"] = ("OK " if tag == "ok" else "") + estado
        if tag == "ok":
            it["chk"] = False                # enviado OK: se desmarca para no reenviarlo por error
        self.resultados.append(resultado)
        self._log(f"[{n}/{total}] {it['numero_comprobante']} · {estado} · {resultado['Respuesta'][:400]}\n", tag)
        iid = next((k for k, v in self.por_iid.items() if v is it), None)   # la lista pudo reordenarse
        if iid:
            self._actualizar_fila(iid)
        self._contar_sel()
        self.progreso.setValue(n)
        self.lbl_prog.setText(f"{n}/{total} · OK {ok} · Error {err}")

    def _fin_envio(self, ok, err):
        self._bloquear_envio(False)
        if any(r["Estado"] in ("HTTP 401", "HTTP 403") for r in self.resultados):
            self._invalidar_sesion()
            self._log("Credenciales rechazadas (401/403): revisa usuario/clave en API > Configurar...\n", "err")
        self._contar_sel()
        self._status(f"Envio terminado · OK {ok} · Error {err}", "ok" if not err else "bad")
        self._avisar(f"Envio terminado · OK {ok} · Error {err}", "bien" if not err else "mal")
        extra = f"\n\nLog guardado en:\n{self.carpeta_log}" if self.carpeta_log else ""
        (info if not err else advertir)(self, "Envío terminado", f"Exitosos: {ok}\nCon error: {err}{extra}")
        if self.sec_copia:
            self.sec_copia["emitidos"] = ok + sum(          # nuevo v2.9.2: con emitidos no se bajan filas que subieron
                1 for r in self.resultados if "SIN RESPUESTA" in str(r.get("Estado", "")))   # (sin respuesta: pudo emitir)
            self._revisar_restauracion(self.sec_copia, f"Envio terminado (OK {ok} · error {err}).")
        elif self._ctx_aumento:
            ctx, self._ctx_aumento = self._ctx_aumento, None
            self._cerrar_sin_restaurar(ctx)

    def _cerrar_sin_restaurar(self, ctx):
        """Modo 'dejar el aumento': no se restaura, salvo filas que quedaron MENOR que al inicio (si se pidio)."""
        self._log(f"Secuenciales sin restaurar (queda el aumento del API). Copia de respaldo: {ctx['copia']}\n", "info")
        if not ctx.get("no_bajar"):
            self._sec_msg("Queda el aumento del API", "ok")
            return

        def trabajo():
            dif = diferencias_secuenciales(ctx["conn"], ctx["base"], ctx["tabla"], ctx["copia"], ctx["info"])
            bajas = [f for f in dif["filas"] if f["antes"] is not None and f["ahora"] is not None
                     and int(f["ahora"]) < int(f["antes"])]
            if not bajas:
                return bajas, (0, [])
            return bajas, restaurar_secuenciales(ctx["conn"], ctx["base"], ctx["tabla"], ctx["copia"], ctx["info"], bajas)

        def fin(res, err):
            if err:
                error(self, "Secuenciales", f"No se pudo revisar/ajustar los secuenciales:\n{mensaje_sql(err)}"
                      f"\n\nRevisalos con 'Ver secuenciales'. Copia: {ctx['copia']}")
                return
            bajas, (hechos, saltados) = res
            for f in bajas:
                if f["llave"] not in saltados:
                    self._log(f"Secuencial {ctx['info']['llave']}={f['llave']} quedaba en {f['ahora']} (menor que al "
                              f"inicio): vuelve a {f['antes']}\n", "ok")
            if saltados:
                self._log(f"No ajustadas (cambiaron otra vez): {saltados}\n", "err")
            self._sec_msg("Queda el aumento del API" + (f" · {hechos} fila(s) devueltas al valor inicial"
                                                        if hechos else ""), "ok")
        correr_en_hilo(self, trabajo, fin)

    def abrir_carpeta_log(self):
        ruta = self.carpeta_log or os.path.join(_datos_dir(), "logs_envio")   # cambio: _datos_dir()
        os.makedirs(ruta, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(ruta))

    def exportar_log_csv(self):
        if not self.resultados:
            info(self, "Sin resultados", "Aún no has hecho ningún envío.")
            return
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportar log de envío", os.path.join(_base_dir(), "resultado_envio_flip.csv"),
                                              "CSV (*.csv)")
        if ruta:
            with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=list(self.resultados[0].keys()), delimiter=";")
                w.writeheader()
                w.writerows(self.resultados)
            self._status(f"Log CSV guardado: {ruta}", "ok")

    # ------------------------------------------------------------ editor de JSON
    @staticmethod
    def _nombre_item(it):
        if not it:
            return "la trama pegada"
        return f"{it.get('fuente_vis', '')} folio {it.get('folio', '')} bill {it.get('bill', '')}".strip()

    def _mb_ed(self, fn, *a, **k):
        """Mensaje con la ventana del editor grande como padre (si esta abierta)."""
        return fn(self._ed_win if self._ed_win is not None else self, *a, **k)

    def _seleccionar_item(self, it):
        iid = next((k for k, v in self.por_iid.items() if v is it), None)
        if iid:
            self._reseleccionando = True
            self.tv.selectRow(self._fila_de(iid))
            self.tv.scrollToItem(self.tv.item(self._fila_de(iid), 0))
            self._reseleccionando = False

    def _cargar_editor(self, texto, item):
        self.json_edit.blockSignals(True)
        self.json_edit.setPlainText(texto)
        self.json_edit.blockSignals(False)
        self.json_edit.marcar_error(None)
        self.item_edit, self._edit_cargado = item, texto.strip()
        self._estado_edicion()

    def _edicion_sucia(self) -> bool:
        actual = self.json_edit.toPlainText().strip()
        return bool(actual) and actual != self._edit_cargado

    def _estado_edicion(self):
        it = self.item_edit
        if it is None:
            titulo = ("Trama suelta: al guardar entra a la lista como MANUAL" if self.json_edit.toPlainText().strip()
                      else "Elige un comprobante de la lista")
        else:
            titulo = self._nombre_item(it)
        self.lbl_edit.setText(titulo)
        if self._edicion_sucia():
            est, tono = "Sin guardar (Ctrl+S)", "warn"
        elif it is not None and it.get("editado"):
            est, tono = "Editado (se envía así)", "accent_hover"
        else:
            est, tono = ("Sin cambios" if self.json_edit.toPlainText().strip() else ""), "muted"
        pintar(self.lbl_edit_estado, est, tono)
        original = it is not None and bool(it.get("trama_original"))
        self.acc_original.setEnabled(original)
        if self._ed_win is not None:
            self._fs_btn_original.setEnabled(original)
            self._fs_titulo.setText(titulo)
            pintar(self._fs_estado, est, tono)

    def _parsear_editor(self):
        """Devuelve el JSON del editor o None (marca la línea con error)."""
        txt = self.json_edit.toPlainText().strip()
        self.json_edit.marcar_error(None)
        if not txt:
            self._mb_ed(info, "Editor", "El editor está vacío.")
            return None
        try:
            return json.loads(txt)
        except json.JSONDecodeError as e:
            self.json_edit.marcar_error(e.lineno)
            self.json_edit.ir_a(e.lineno, e.colno)
            if self._ed_win is None:
                self.nb.setCurrentIndex(1)
            self._mb_ed(error, "JSON con errores", f"Linea {e.lineno}, columna {e.colno}:\n{e.msg}")
            return None

    def validar_edicion(self):
        obj = self._parsear_editor()
        if obj is None:
            return
        if not isinstance(obj, dict) or "DocumentInfo" not in obj:
            self._mb_ed(advertir, "Validar", "El JSON es valido pero no trae 'DocumentInfo' en la raiz: el API "
                                             "probablemente lo rechace.")
            return
        d = datos_payload(obj)
        self._mb_ed(info, "Validar", f"JSON valido.\nFolio {d['folio']} · Bill {d['bill']} · {d['tipo']} · "
                                     f"Total {d['total']}")

    def _reemplazar_texto(self, texto):
        """Cambia el texto del editor conservando el deshacer (Ctrl+Z) y la posicion de la vista."""
        barra = self.json_edit.verticalScrollBar().value()
        cur = self.json_edit.textCursor()
        cur.select(QTextCursor.SelectionType.Document)
        cur.insertText(texto)
        self.json_edit.verticalScrollBar().setValue(barra)

    def formatear_edicion(self):
        obj = self._parsear_editor()
        if obj is not None:
            self._reemplazar_texto(json.dumps(obj, indent=2, ensure_ascii=False))

    def compactar_edicion(self):
        obj = self._parsear_editor()
        if obj is not None:
            self._reemplazar_texto(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    def descartar_edicion(self):
        if self._edicion_sucia() and self._mb_ed(preguntar, "Descartar", "¿Deshacer los cambios sin guardar?"):
            self._cargar_editor(self._edit_cargado, self.item_edit)

    def volver_original(self):
        it = self.item_edit
        if not it or not it.get("trama_original"):
            return
        if not self._mb_ed(preguntar, "Volver al original", f"¿Quitar la edicion de {self._nombre_item(it)} y volver "
                                                            "al JSON original?"):
            return
        it["trama"] = it.pop("trama_original")
        it["editado"] = False
        it.pop("folio_editado", None)
        it["fuente_vis"] = it["fuente"]
        it.update(datos_payload(json.loads(decodificar(it["trama"])["raw_texto"])))
        it["id_externo"] = it["folio"]               # vuelve a validar con el folio original
        self._despues_de_editar(it, revalidar=True)
        self._status(f"{self._nombre_item(it)} volvio a su JSON original")

    def guardar_edicion(self, enviar=False, silencioso=False) -> bool:
        obj = self._parsear_editor()
        if obj is None:
            return False
        if not isinstance(obj, dict) or "DocumentInfo" not in obj:
            if not self._mb_ed(preguntar, "Guardar", "El JSON no trae 'DocumentInfo' en la raiz y el API probablemente "
                                                     "lo rechace.\n¿Guardar igual?", alerta=True):
                return False
        d = datos_payload(obj)
        it = self.item_edit
        if it is None:                                   # trama pegada: se agrega como comprobante manual
            it = items_desde_log([obj], "editado a mano")[0]
            it.update(fuente="MANUAL", fuente_vis="MANUAL", clave=f"MANUAL|{time.time()}", editado=True,
                      origen_txt="trama pegada / editada a mano",
                      numero_comprobante=f"MANUAL bill {d['bill'] or '?'}",
                      detalle_proceso="Agregado desde el editor de JSON")
            self.filas.insert(0, it)
            cambio_folio = True
        else:
            cambio_folio = self.aplicar_json_a_item(it, obj)
        it["chk"] = True
        it["envio"] = ""
        self._despues_de_editar(it, revalidar=cambio_folio)
        self._status(f"Guardado: {self._nombre_item(it)} (marcado para enviar)", "ok")
        self._avisar("Cambios guardados · marcado para enviar")
        if enviar:
            self.iniciar_envio(True, items=[it])
        elif not silencioso and self._ed_win is None:
            self.nb.setCurrentIndex(1)
        return True

    def _despues_de_editar(self, it, revalidar=False):
        """Refresca lista, detalle y editor; si cambio el folio, vuelve a validar contra la BD."""
        self._refrescar_tree()
        self._seleccionar_item(it)
        texto = json.dumps(json.loads(decodificar(it["trama"])["raw_texto"]), indent=2, ensure_ascii=False)
        self.salida.setPlainText(texto)
        self.entrada.setPlainText(it["trama"])
        self._cargar_editor(texto, it)
        if revalidar:
            self.revalidar_item(it)

    def aplicar_json_a_item(self, it, obj) -> bool:
        """El comprobante queda con este JSON (lo que se envía al API). Guarda el original una sola vez.
        Devuelve True si cambió el folio (hay que volver a validar contra la BD)."""
        d = datos_payload(obj)
        cambio_folio = d["folio"] != it.get("folio")
        if not it.get("trama_original"):
            it["trama_original"] = it["trama"]
        it["trama"] = codificar(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        it.update(d)
        if it["fuente"] == "LOG" or cambio_folio:
            it["id_externo"] = d["folio"]
        if cambio_folio:
            it["folio_editado"] = True
        it["editado"] = True
        it["fuente_vis"] = "MANUAL" if it["fuente"] == "MANUAL" else f"{it['fuente']} editado"
        it["envio"] = ""
        return cambio_folio

    def revalidar_item(self, it, al_terminar=None):
        """Vuelve a comparar un comprobante contra la BD (en segundo plano)."""
        ok, base, tabla_, cols, conn = self._puede_comparar()
        if not ok:
            aplicar_validacion(it, None)
            self._refrescar_tree()
            if al_terminar:
                al_terminar()
            return
        est_ok, est_err = list(self.s["estados_ok"]), list(self.s["estados_error"])

        def fin(_, err):
            if err:
                self._status(f"No se pudo revalidar contra la BD: {mensaje_sql(err)}", "warn")
            self._refrescar_tree()
            if al_terminar:
                al_terminar()
        correr_en_hilo(self, lambda: self._cruzar_con_bd(conn, base, tabla_, cols, [it], est_ok, est_err), fin)

    # ---- pantalla completa
    def _alternar_completo(self):
        if self._ed_win is None:
            self.abrir_editor_completo()
        else:
            self.cerrar_editor_completo()

    def abrir_editor_completo(self):
        if self._ed_win is not None:
            self._ed_win.raise_()
            self._ed_win.activateWindow()
            return
        w = _VentanaEditor(self, f"Editor JSON · {APP_TITULO}")
        self._fs_titulo = QLabel(self.lbl_edit.text(), objectName="dialogoTitulo")
        self._fs_estado = etiqueta()
        w.lay.addLayout(fila(self._fs_titulo, 12, self._fs_estado, None,
                             boton("Cerrar (Esc)", "secundario", self.cerrar_editor_completo,
                                   "Vuelve a la ventana principal; los cambios no guardados se conservan en el editor")))
        self._fs_btn_original = boton("Original", "plano", self.volver_original, "Vuelve al JSON original del comprobante")
        w.lay.addLayout(fila(boton("Validar", "plano", self.validar_edicion, "Revisa el JSON (línea y columna del error)"),
                             boton("Formatear", "plano", self.formatear_edicion, "Ordena la indentacion (pretty print)"),
                             boton("Compactar", "plano", self.compactar_edicion, "Deja el JSON en una sola línea"),
                             boton("Descartar", "plano", self.descartar_edicion, "Deshace los cambios sin guardar"),
                             self._fs_btn_original, 12,
                             boton("Desofuscar portapapeles", "plano", self._desofuscar_portapapeles,
                                   "Toma la trama Base64 copiada y la abre aquí como JSON"),
                             boton("Ofuscar y copiar", "plano", self._ofuscar_y_copiar,
                                   "Convierte este JSON en trama Base64 y la copia al portapapeles"), None,
                             boton("Guardar y enviar", "secundario", self._fs_guardar_y_enviar,
                                   "Guarda, cierra esta ventana y abre la revisión de envío solo con este comprobante"),
                             boton("Guardar cambios (Ctrl+S)", "primario", lambda: self.guardar_edicion(),
                                   "El comprobante queda con este JSON: es lo que se envía al API"), espacio=4))
        self._fs_buscar = campo(ancho=300, ayuda="Buscar en el JSON (Enter = siguiente)")
        self._fs_buscar.setPlaceholderText("Buscar (Ctrl+F)")
        self._fs_buscar.returnPressed.connect(self._buscar_siguiente)
        self._fs_res = etiqueta()
        self._fs_pos = etiqueta("Ln 1, Col 1", "suave")
        w.lay.addLayout(fila(self._fs_buscar, boton("Siguiente", "plano", self._buscar_siguiente), self._fs_res, None,
                             etiqueta("Colores: clave · \"texto\" · número · true/false/null", "suave"), 16, self._fs_pos))
        chico = self.json_edit
        t = EditorJSON(grande=True)
        t.setPlainText(chico.toPlainText())
        cur = t.textCursor()
        cur.setPosition(min(chico.textCursor().position(), len(t.toPlainText())))
        t.setTextCursor(cur)
        t.textChanged.connect(self._estado_edicion)
        t.cursorPositionChanged.connect(lambda: self._fs_pos.setText(
            f"Ln {t.textCursor().blockNumber() + 1}, Col {t.textCursor().positionInBlock() + 1}"))
        w.lay.addWidget(t, 1)
        self._json_edit_chico, self.json_edit, self._ed_win = chico, t, w
        QShortcut(QKeySequence("Ctrl+S"), w, lambda: self.guardar_edicion())
        QShortcut(QKeySequence("Ctrl+F"), w, lambda: (self._fs_buscar.setFocus(), self._fs_buscar.selectAll()))
        QShortcut(QKeySequence("F11"), w, self.cerrar_editor_completo)
        QShortcut(QKeySequence("Escape"), w, self.cerrar_editor_completo)
        self._estado_edicion()
        w.showMaximized()
        t.setFocus()
        t.centerCursor()

    def cerrar_editor_completo(self):
        if self._ed_win is None:
            return
        grande, chico = self.json_edit, self._json_edit_chico
        chico.blockSignals(True)
        chico.setPlainText(grande.toPlainText())
        chico.blockSignals(False)
        cur = chico.textCursor()
        cur.setPosition(min(grande.textCursor().position(), len(chico.toPlainText())))
        chico.setTextCursor(cur)
        chico.centerCursor()
        self.json_edit = chico
        w, self._ed_win = self._ed_win, None
        w._cerrando = True
        w.close()
        w.deleteLater()
        self._estado_edicion()

    def _fs_guardar_y_enviar(self):
        if self._parsear_editor() is None:               # que el error se vea en la ventana grande
            return
        self.cerrar_editor_completo()
        self.guardar_edicion(enviar=True)

    def _buscar_siguiente(self):
        t, q = self.json_edit, self._fs_buscar.text()
        total = t.marcar_hits(q)
        if not q:
            pintar(self._fs_res, "")
            return
        if not total:
            pintar(self._fs_res, "Sin coincidencias", "bad")
            return
        cur = t.document().find(q, t.textCursor()) 
        if cur.isNull():
            cur = t.document().find(q)
        t.setTextCursor(cur)
        t.centerCursor()
        pintar(self._fs_res, f"{total} coincidencia(s)")

    def _desofuscar_portapapeles(self):
        txt = QApplication.clipboard().text()
        if not txt.strip():
            self._mb_ed(info, "Desofuscar", "El portapapeles está vacío. Copia primero una trama Base64.")
            return
        if self._edicion_sucia() and not self._mb_ed(preguntar, "Desofuscar",
                                                     "Hay cambios sin guardar en el editor. ¿Reemplazarlos?"):
            return
        self.decodificar_entrada(txt)

    def _ofuscar_y_copiar(self):
        if self.codificar_salida(mostrar=False):
            self.copiar_trama()

    def decodificar_entrada(self, texto=None):
        t = (texto if texto is not None else self.entrada.toPlainText()).strip()
        if not t:                                    # sin trama: se abre la ventana para pegarlas
            self.abrir_pegar_tramas()
            return
        if texto is not None:                        # viene del portapapeles: queda tambien en el buffer
            self.entrada.setPlainText(t)
        m = [] if t.startswith(("{", "[", "<")) else B64_RE.findall(t)
        self._mostrar(max(m, key=len) if m else t)
        self.nb.setCurrentIndex(1)

    def codificar_salida(self, mostrar=True):
        if not self.json_edit.toPlainText().strip():
            self._mb_ed(info, "Ofuscar", "El editor está vacío: elige un comprobante o desofusca una trama.")
            return False
        obj = self._parsear_editor()                 # no se ofusca un JSON roto (marca la linea del error)
        if obj is None:
            return False
        trama = codificar(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        self.entrada.setPlainText(trama)
        if mostrar:
            self._dlg_trama = DialogoTramaGenerada(self._ed_win if self._ed_win is not None else self, self, trama,
                                                   self._nombre_item(self.item_edit))
        else:
            self._status(f"JSON ofuscado ({len(trama)} caracteres)", "ok")
        return True

    def copiar_trama(self):
        t = self.entrada.toPlainText().strip()
        if not t:
            self._mb_ed(info, "Copiar trama", "No hay trama. Usa Ofuscar para generarla desde el JSON.")
            return
        QApplication.clipboard().setText(t)
        self._status(f"Trama copiada al portapapeles ({len(t)} caracteres)", "ok")
        self._avisar("Trama copiada al portapapeles")

    def guardar(self):
        t = self.salida.toPlainText().strip()
        if not t:
            return
        ext = ".json" if t.startswith("{") else ".xml" if t.startswith("<") else ".txt"
        ruta, _ = QFileDialog.getSaveFileName(self, "Guardar", os.path.join(_base_dir(), "comprobante" + ext))
        if ruta:
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(t)
            self._status(f"Guardado: {ruta}", "ok")

    def exportar_todas(self):
        if not self.filas:
            info(self, "Exportar", "Primero busca comprobantes.")
            return
        carpeta = QFileDialog.getExistingDirectory(self, "Carpeta para los JSON", _base_dir())
        if not carpeta:
            return
        ok = err = 0
        for it in self.filas:
            try:
                r = decodificar(it["trama"])
                if r["formato"] == "JSON":                # como el extractor: "Folio - Bill - Hotel.json"
                    di = _payload_con_documentinfo(json.loads(r["raw_texto"])) or {}
                    di = di.get("DocumentInfo") or {}
                    nombre = f"{_txt(di.get('FiscalFolioId') or di.get('FolioNo')) or it.get('folio') or it['id']} - " \
                             f"{_txt(di.get('BillNo')) or 'SIN_BILL'} - {_txt(di.get('HotelCode')) or 'HOTEL'}"
                else:
                    nombre = f"{it['numero_comprobante']}_{it['id']}"
                nombre = "".join(ch for ch in nombre if ch.isalnum() or ch in " -_.").strip() or str(it["id"])
                base_n, k = nombre, 2
                while os.path.exists(os.path.join(carpeta, nombre + ".json")):
                    nombre, k = f"{base_n} ({k})", k + 1
                ext = {"JSON": ".json", "XML": ".xml"}.get(r["formato"], ".txt")
                with open(os.path.join(carpeta, nombre + ext), "w", encoding="utf-8") as f:
                    f.write(r["texto"])
                ok += 1
            except Exception:
                err += 1
        info(self, "Exportar", f"Exportados: {ok}\nCon error: {err}")

    def copiar(self):
        QApplication.clipboard().setText(self.salida.toPlainText().strip())
        self._status("JSON copiado al portapapeles", "ok")
        self._avisar("JSON copiado al portapapeles")

    def buscar_texto(self):
        n = self._marcar_hits(mover=True)
        q = self.e_buscar_json.text()
        if q:
            self._status(f"'{q}': {n} coincidencia(s)")

    def _marcar_hits(self, mover=False):
        """Resalta en el JSON las coincidencias de 'Buscar en el JSON'."""
        q = self.e_buscar_json.text()
        marcas = []
        if q:
            doc = self.salida.document()
            cur = doc.find(q)
            fmt = QTextCharFormat()
            fmt.setBackground(QColor(self.tema["warn"]))
            fmt.setForeground(QColor(self.tema["canvas"]))
            while not cur.isNull():
                sel = QTextEdit.ExtraSelection()
                sel.cursor, sel.format = cur, fmt
                marcas.append(sel)
                cur = doc.find(q, cur)
            if mover and marcas:
                self.salida.setTextCursor(marcas[0].cursor)
                self.salida.ensureCursorVisible()
        self.salida.setExtraSelections(marcas)
        return len(marcas)

    def limpiar(self):
        if self._edicion_sucia() and not self._mb_ed(preguntar, "Limpiar", "Hay cambios sin guardar. ¿Limpiar igual?"):
            return
        self.entrada.clear()
        self._cargar_editor("", None)

    def closeEvent(self, e):
        if self.enviando and not preguntar(self, "Envío en curso", "Hay un envío en curso. ¿Salir igual?", alerta=True):
            e.ignore()
            return
        if self.sec_copia and not preguntar(
                self, "Secuenciales sin restaurar",
                f"Los secuenciales no se han restaurado.\nLa copia queda en la BD: {self.sec_copia['copia']}\n"
                "Al volver a abrir el programa (mismo servidor) se te pedira restaurarla.\n\n¿Salir igual?", alerta=True):
            e.ignore()
            return
        if self._edicion_sucia() and not preguntar(self, "Cambios sin guardar",
                                                   f"El JSON de {self._nombre_item(self.item_edit)} tiene cambios sin "
                                                   "guardar. ¿Salir igual?", alerta=True):
            e.ignore()
            return
        self.cerrar_editor_completo()
        self.s["top"] = self.e_top.text().strip() or "200"
        self.s["json_subcarpetas"] = self.chk_subcarp.isChecked()
        guardar_settings(self.s)
        super().closeEvent(e)


class _VentanaEditor(Dialogo):
    """Editor JSON maximizado: al cerrarla (X o Esc) el texto vuelve al editor de la ventana principal."""

    def __init__(self, app, titulo):
        super().__init__(app, titulo, modal=False)
        self.app, self._cerrando = app, False
        self.lay.itemAt(0).widget().hide()            # el titulo grande lo pone el editor (nombre del comprobante)
        self.setMinimumSize(800, 500)

    def reject(self):
        self.app.cerrar_editor_completo()

    def closeEvent(self, e):
        if not self._cerrando:
            self.app.cerrar_editor_completo()
        super().closeEvent(e)



# ======================================================================= modo Costa Rica (15/12/2026)
# Pestaña delgada: la lógica es la de reemisión CR (cr_reemision_nucleo.py); aquí solo se ordena el paso a paso.
# Ensayo por defecto; el avance real exige escribir la palabra AVANZAR. Reemisión CR (tarjeta aparte) sigue existiendo.
PALABRA_AVANZAR = "AVANZAR"


class ModoCR:
    """Paso a paso de la reemisión de Costa Rica, sin ventana (la ventana solo lo llama)."""

    def __init__(self, nucleo=None):
        if nucleo is None:
            import cr_reemision_nucleo as nucleo
        self.N = nucleo
        self.comps, self.plan, self.raiz_dtos = [], None, None

    def cargar_excel(self, ruta):
        """Lee y revisa el Excel. Devuelve el informe (filas dañadas o repetidas quedan fuera del plan)."""
        self.comps, self.plan = self.N.leer_excel(ruta), None
        return self.N.informe_excel(self.comps)

    def series(self):
        return list(self.N.series(self.comps))

    def ver_plan(self, siguientes=None, cn=None):
        """El plan con los consecutivos nuevos. 'siguientes' = {'001-00010-01': 18400}; con 'cn' los lee de la BD (solo lectura)."""
        if not self.comps:
            raise ValueError("Primero carga el Excel.")
        sig = dict(siguientes or {})
        extra = []
        if cn is not None:
            leidos, extra = self.N.leer_siguientes_sec(cn, self.series())
            for serie, d in leidos.items():
                sig.setdefault(serie, d["siguiente"])
        self.plan = self.N.planear(self.comps, sig, registro=self.N.ruta_registro())
        self.plan["errores"] = list(self.plan["errores"]) + list(extra)
        return self.N.resumen(self.plan)

    def armar_dtos(self, carpeta_dtos, salida):
        """DTO de la reemisión en lotes de 10 (producción y testing). No envía nada."""
        if not self.plan or self.plan["errores"] or self.plan["faltan"]:
            raise ValueError("El plan tiene errores o series sin siguiente libre.")
        r = self.N.preparar_dtos(self.plan, carpeta_dtos, salida, testing=self.N.cargar_testing())
        self.raiz_dtos = r["raiz"]
        return r

    def avanzar(self, cn, palabra="", real=False):
        """Ensayo (ROLLBACK) por defecto. El avance real solo si real=True y la palabra escrita es AVANZAR:
        sin ella no se toca la BD (ni se abre cursor)."""
        if not self.plan:
            raise ValueError("Primero mira el plan.")
        if real and str(palabra).strip() != PALABRA_AVANZAR:
            raise PermissionError("Para avanzar de verdad escribe %s." % PALABRA_AVANZAR)
        hechos = self.N.avanzar_secuenciales(cn, self.plan, ensayo=not real)
        if real:
            self.N.registrar(self.N.ruta_registro(), self.plan, "avance", "desde el Reprocesador de tramas")
        return hechos

    def sql_avance(self):
        if not self.plan:
            raise ValueError("Primero mira el plan.")
        return self.N.sql_avance(self.plan)


def leer_siguientes_texto(texto):
    """'001-00010-01=18400' por línea -> dict. ValueError con el formato esperado."""
    out = {}
    for linea in str(texto or "").splitlines():
        if not linea.strip():
            continue
        m = re.fullmatch(r"\s*(\d{3}-\d{5}-\d{2})\s*=\s*(\d+)\s*", linea)
        if not m:
            raise ValueError("Cada línea va así: 001-00010-01=18400 (sucursal-terminal-tipo=siguiente libre)")
        out[m.group(1)] = int(m.group(2))
    return out


class DialogoCostaRica(Dialogo):
    """Pestaña «Costa Rica»: Excel -> plan -> DTO en lotes -> avance de secuenciales (ensayo y palabra escrita)."""

    def __init__(self, ventana):
        super().__init__(ventana, "Costa Rica: reemisión con consecutivo nuevo",
                         "Hacienda no reutiliza consecutivos: cada rechazado sale con número nuevo. Ensayo primero; "
                         "el avance real pide escribir AVANZAR.", modal=False)
        self.v = ventana
        self.modo = ModoCR()
        self.resize(900, 640)
        self.e_excel = QLineEdit(placeholderText="Excel del cliente (.xlsx o .csv)")
        self.lay.addLayout(fila(self.e_excel, boton("Elegir...", "secundario", self._elegir_excel),
                                boton("Revisar", "primario", self._revisar)))
        self.e_sig = QPlainTextEdit(placeholderText="Siguiente libre por serie, una por línea (001-00010-01=18400). "
                                                    "Si estás conectado a la BD se leen solos.")
        self.e_sig.setFixedHeight(70)
        self.lay.addWidget(self.e_sig)
        self.lay.addLayout(fila(boton("Ver plan", "primario", self._plan),
                                boton("Copiar SQL de avance", "secundario", self._sql)))
        self.e_dtos = QLineEdit(placeholderText="Carpeta con los Comprobante_<IdReq>.xml bajados de mySatcom")
        self.lay.addLayout(fila(self.e_dtos, boton("Elegir...", "secundario", self._elegir_dtos),
                                boton("Armar DTO en lotes de 10", "primario", self._dtos)))
        self.e_palabra = QLineEdit(placeholderText="Escribe AVANZAR para habilitar el avance real")
        self.b_ens = boton("Ensayo del avance", "secundario", lambda: self._avanzar(False))
        self.b_real = boton("Avanzar de verdad", "primario", lambda: self._avanzar(True))
        self.b_real.setEnabled(False)
        self.e_palabra.textChanged.connect(lambda t: self.b_real.setEnabled(t.strip() == PALABRA_AVANZAR))
        self.lay.addLayout(fila(self.b_ens, self.e_palabra, self.b_real))
        self.salida = QPlainTextEdit()
        self.salida.setReadOnly(True)
        self.lay.addWidget(self.salida, 1)
        self.cerrar_pie()
        self.pie.addStretch(1)
        self.pie.addWidget(boton("Cerrar", "secundario", self.close))
        self.show()

    def _decir(self, t):
        self.salida.setPlainText(t)

    def _elegir_excel(self):
        r, _ = QFileDialog.getOpenFileName(self, "Excel del cliente", "", "Excel o CSV (*.xlsx *.xlsm *.csv);;Todos (*)")
        if r:
            self.e_excel.setText(r)
            self._revisar()

    def _elegir_dtos(self):
        r = QFileDialog.getExistingDirectory(self, "Carpeta de DTO")
        if r:
            self.e_dtos.setText(r)

    def _revisar(self):
        try:
            self._decir(self.modo.cargar_excel(self.e_excel.text().strip().strip('"')))
        except Exception as ex:
            self._decir("No se pudo leer el Excel: %s" % ex)

    def _conexion(self):
        c = getattr(self.v, "conn", None)
        if not c:
            return None
        import cr_reemision_nucleo as N
        return N.conectar_sec(dict(c, base="fiscalDB"))

    def _plan(self):
        try:
            sig = leer_siguientes_texto(self.e_sig.toPlainText())
            cn = None
            if not sig:
                cn = self._conexion()
                if cn is None:
                    return self._decir("Escribe el siguiente libre de cada serie o conéctate a la BD de fiscalDB.")
            try:
                self._decir(self.modo.ver_plan(sig, cn))
            finally:
                if cn is not None:
                    cn.close()
        except Exception as ex:
            self._decir("No se pudo armar el plan: %s" % ex)

    def _sql(self):
        try:
            QApplication.clipboard().setText(self.modo.sql_avance())
            self._decir("SQL copiado. Revísalo y córrelo tú en SSMS.")
        except Exception as ex:
            self._decir(str(ex))

    def _dtos(self):
        try:
            carpeta = self.e_dtos.text().strip().strip('"')
            base = os.path.dirname(self.e_excel.text().strip()) or carpeta
            r = self.modo.armar_dtos(carpeta, base)
            self._decir("Listos %d, para revisar %d, sin DTO %d.\n%s\nNo se envió nada: sube las carpetas a testing y luego a "
                        "producción desde la web." % (len(r["listos"]), len(r["revisar"]), len(r["sin_dto"]), r["raiz"]))
        except Exception as ex:
            self._decir("No se pudieron armar los DTO: %s" % ex)

    def _avanzar(self, real):
        try:
            cn = self._conexion()
            if cn is None:
                return self._decir("Conéctate a la BD (fiscalDB) o usa «Copiar SQL de avance».")
            try:
                hechos = self.modo.avanzar(cn, self.e_palabra.text(), real)
            finally:
                cn.close()
            self._decir(("AVANZADO\n" if real else "ENSAYO (no se cambió nada)\n") + "\n".join(
                "%s: %d -> %d (%d)" % (h["serie"][1:], h["antes"], h["despues"], h["cantidad"]) for h in hechos))
        except Exception as ex:
            self._decir("No se avanzó nada: %s" % ex)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName(APP_TITULO)
    ico = ruta_icono()
    if ico and not app.windowIcon().availableSizes():   # el dashboard / exe pueden traer ya su icono
        app.setWindowIcon(QIcon(ico))                   # lo heredan todas las ventanas y dialogos
    if ST:
        ST.preparar(app)                       # fuentes del tema y preferencia comun de animacion
    v = Ventana()
    v.showMaximized()                          # siempre lo mas grande posible (se ve la barra de tareas)
    if "--encargo" in sys.argv[1:-1]:          # nuevo v2.5: folios desde el Diagnóstico
        v.aplicar_encargo(sys.argv[sys.argv.index("--encargo") + 1])
    QTimer.singleShot(250, v._inicio)
    return app.exec()


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("el Reprocesador de tramas")
    sys.exit(main())
