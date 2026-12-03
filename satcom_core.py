# -*- coding: utf-8 -*-
"""
satcom_core.py - Núcleo común del Centro de herramientas SatcomLa.

Una sola copia de lo que antes estaba repetido en varias herramientas. Si se aprende algo nuevo
(otro formato del config, otra llave), se arregla aquí y les llega a todas.

    desofuscar / ofuscar        ClsString.LeerCadenaOfuscada / OfuscarCadena (UsuarioAPI, ClaveAPI del mySatcom.config)
    desofuscar2 / ofuscar2      ClsString.LeerCadenaOfuscada2 / OfuscarCadena2 (algunos appsettings de Simphony)
    parsear_cadena              'Server=..;User ID=..;Password=..' -> dict
    leer_llaves                 todas las myKey del mySatcom.config, en orden (incluye repetidas)
    leer_mysatcom_config        conexión a la BD + datos del API, listo para usar (claves solo en memoria)

Sin Qt ni pyodbc: se puede importar desde cualquier herramienta y desde las pruebas.
Las claves nunca se guardan ni se escriben en logs: solo se devuelven en memoria.

Fase 2 (pendiente): pasar aquí la conexión SQL (hoy en reprocesador_tramas.conectar_sql) y la detección
de la columna del secuencial.

Powered by: Julian Arroyave
"""
import base64
import binascii
import xml.etree.ElementTree as ET

VERSION = "1.0"                                          # nuevo 03/12/2026: ofuscación y lectura del mySatcom.config en un solo lugar

CONEXIONES = ("Transaccional", "PivotConsulta", "TransaccionalMySatcom")   # en este orden se busca la cadena de la BD


# =========================================================================== ofuscación (ClsString)
def _relleno_01(d):
    """True si cada letra va seguida de 0 o 1. OfuscarCadena pone 0,1,0,1..., pero se acepta cualquier 0/1
    porque hay valores (p. ej. RabbitPassword) ofuscados con relleno de solo 0 (así lo leían Reprocesador y Diagnóstico)."""
    return set(d[1::2]) <= {"0", "1"}


def _ofuscar_crudo(v):
    return base64.b64encode("".join(c + str(i % 2) for i, c in enumerate(v)).encode("utf-8")).decode("ascii")


def desofuscar(v):
    """ClsString.LeerCadenaOfuscada: Base64 -> UTF-8 -> letras en posición par. Si no tiene ese formato
    se devuelve tal cual (así sirve también con valores en claro)."""
    v = (v or "").strip()
    try:
        d = base64.b64decode(v + "=" * (-len(v) % 4), validate=True).decode("utf-8")
    except (binascii.Error, ValueError):                 # UnicodeDecodeError es ValueError
        return v
    if len(d) >= 2 and len(d) % 2 == 0 and _relleno_01(d):
        return d[::2]
    return v


def ofuscar(v):
    """ClsString.OfuscarCadena: cada letra + (índice % 2), en Base64. Si ya viene ofuscado se deja igual
    (para no ofuscarlo dos veces)."""
    v = v or ""
    if not v or desofuscar(v) != v:
        return v
    return _ofuscar_crudo(v)


def desofuscar2(v):
    """ClsString.LeerCadenaOfuscada2 = Leer(Rev(Leer(Rev(x)))). Si no tiene ese formato se devuelve tal cual."""
    v = (v or "").strip()
    a = desofuscar(v[::-1])
    if a == v[::-1]:
        return v
    b = desofuscar(a[::-1])
    return b if b != a[::-1] else v


def ofuscar2(v):
    """ClsString.OfuscarCadena2 = Rev(Ofuscar(Rev(Ofuscar(s))))."""
    return _ofuscar_crudo(_ofuscar_crudo(v or "")[::-1])[::-1]


# =========================================================================== mySatcom.config
def parsear_cadena(texto):
    """'Server=x;Initial Catalog=y;User ID=u;Password=p' -> {servidor, base, usuario, clave, win_auth}."""
    p = {}
    for parte in (texto or "").split(";"):
        if "=" in parte:
            k, v = parte.split("=", 1)
            p[k.strip().lower()] = v.strip()
    int_sec = (p.get("integrated security") or p.get("trusted_connection") or "").lower()
    return {"servidor": p.get("server") or p.get("data source") or "",
            "base": p.get("initial catalog") or p.get("database") or "",
            "usuario": p.get("user id") or p.get("uid") or "",
            "clave": p.get("password") or p.get("pwd") or "",
            "win_auth": int_sec in ("true", "yes", "sspi")}


def _llave(k):
    n, v, e = k.find("Nombre"), k.find("Valor"), k.find("Encriptado")
    if n is None or not (n.text or "").strip():
        return None
    return ((n.text or "").strip(), (v.text or "").strip() if v is not None else "",
            (e.text or "").strip().lower() == "true" if e is not None else False)


def leer_llaves(ruta):
    """[(nombre, valor, encriptado)] de todas las myKey, en el orden del archivo (incluye repetidas)."""
    with open(ruta, "rb") as f:
        root = ET.fromstring(f.read())
    return [x for x in (_llave(k) for k in root.iter("myKey")) if x]


def leer_mysatcom_config(ruta):
    """{key_usada, encriptado, conn, api} del mySatcom.config.
    conn: la primera cadena con valor de CONEXIONES (parsear_cadena); api: url, usuario y clave desofuscados.
    Si una llave se repite, gana la última (como lo lee mySatcom)."""
    root = ET.parse(ruta).getroot()
    keys = {}
    for k in root.findall(".//Keys/myKey"):
        x = _llave(k)
        if x:
            keys[x[0]] = {"valor": x[1], "encriptado": x[2]}
    conn, key_usada, enc = {}, "", False
    for cand in CONEXIONES:
        if keys.get(cand, {}).get("valor"):
            key_usada, enc = cand, keys[cand]["encriptado"]
            conn = parsear_cadena(keys[cand]["valor"])
            break
    api = {"url": keys.get("ApiClientUrl", {}).get("valor", "") or keys.get("ApiUrl", {}).get("valor", ""),
           "usuario": desofuscar(keys.get("UsuarioAPI", {}).get("valor", "")),
           "clave": desofuscar(keys.get("ClaveAPI", {}).get("valor", ""))}
    return {"key_usada": key_usada, "encriptado": enc, "conn": conn, "api": api}
