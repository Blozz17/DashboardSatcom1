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

    conectar_sql                (1.1) SQL Server robusto: método recordado -> drivers ODBC (nuevo a viejo, con las opciones
                                de cifrado que acepta cada uno) -> rutas sin SQL Browser (lpc, puerto del registro,
                                puerto por Browser, named pipes) -> python-tds. autocommit elegible.
    conectar_dsn                (1.1) DSN de ODBC (Sybase / SQL Anywhere del sender, Micros...)
    instancias_locales / _red, drivers_odbc, driver_en_uso, ruta_usada, arquitectura

Sin Qt. pyodbc y python-tds son opcionales (se usa el que haya).
Las claves nunca se guardan ni se escriben en logs: solo se devuelven en memoria.

Pendiente: la detección de la columna del secuencial (ed_num_siguiente / ed_secuencial_actual).

Powered by: Julian Arroyave
"""
import base64
import binascii
import os
import re
import socket
import struct
import time
import xml.etree.ElementTree as ET

# Dos formas de hablar con SQL Server (se usa la que funcione):
#   1. pyodbc + cualquier driver ODBC instalado (18, 17, 13, Native Client, 'SQL Server')
#   2. python-tds: protocolo TDS en Python puro, sin ODBC (sirve aunque no haya driver
#      o aunque el driver sea de 32 bits y Python de 64, o al revés)
try:
    import pyodbc
except ImportError:
    pyodbc = None
try:
    import pytds
except ImportError:
    pytds = None

VERSION = "1.1"                                          # 1.1 (03/12/2026): conexión SQL robusta del Reprocesador, para todas. 1.0: ofuscación y mySatcom.config
TIMEOUT_CONSULTA_SEG = 120                               # igual que reprocesador_tramas (Metrotel: pyodbc sin tiempo se quedaba colgado)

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


# =========================================================================== SQL Server (1.1: movido desde reprocesador_tramas 2.9.1)
def instancias_locales() -> list:
    """Instancias instaladas en este equipo (registro de Windows)."""
    res = []
    try:
        import winreg
    except ImportError:
        return res
    for vista in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL",
                               0, winreg.KEY_READ | vista)
        except OSError:
            continue
        i = 0
        while True:
            try:
                nombre = winreg.EnumValue(k, i)[0]
            except OSError:
                break
            res.append("localhost" if nombre.upper() == "MSSQLSERVER" else f"localhost\\{nombre}")
            i += 1
    return res


def instancias_red(espera: float = 2.5) -> list:
    """Pregunta al servicio SQL Browser (UDP 1434) de la red y del equipo local."""
    res = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.4)
        for destino in ("255.255.255.255", "127.0.0.1"):
            try:
                s.sendto(b"\x02", (destino, 1434))
            except OSError:
                pass
        fin = time.time() + espera
        while time.time() < fin:
            try:
                data, _ = s.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            texto = data[3:].decode("latin-1", errors="replace")
            for bloque in texto.split(";;"):
                p = bloque.split(";")
                d = dict(zip(p[0::2], p[1::2]))
                srv, inst = d.get("ServerName"), d.get("InstanceName")
                if srv and inst:
                    res.append(srv if inst.upper() == "MSSQLSERVER" else f"{srv}\\{inst}")
        s.close()
    except OSError:
        pass
    return res


def drivers_odbc() -> list:
    """Drivers ODBC de SQL Server visibles para este Python, del más nuevo al más viejo."""
    if pyodbc is None:
        return []
    try:
        ds = [d for d in pyodbc.drivers() if "sql server" in d.lower()]
    except Exception:
        return []

    def rango(d):
        m = re.search(r"(\d+)", d)
        return int(m.group(1)) if m else 0          # 'SQL Server' (el de Windows) queda de ultimo
    return sorted(ds, key=rango, reverse=True)


def arquitectura() -> str:
    return f"Python {struct.calcsize('P') * 8} bits"


# --- Resolucion de instancias con nombre sin depender del SQL Server Browser ---
# Error 26 / [xFFFFFFFF] = el driver no logro preguntarle al SQL Browser (UDP 1434) el puerto
# de la instancia. Se prueban rutas alternativas y se recuerda la que funciono.
_RUTA_OK = {}          # "SRV\INST" -> "tcp:SRV,49712" (solo en memoria)


def _es_local(host: str) -> bool:
    h = host.strip().lower()
    return h in (".", "localhost", "(local)", "127.0.0.1", socket.gethostname().lower(),
                 os.environ.get("COMPUTERNAME", "").lower())


def puerto_instancia_local(instancia: str):
    """Puerto TCP de una instancia instalada en este equipo (registro de Windows)."""
    try:
        import winreg
    except ImportError:
        return None
    for vista in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL",
                               0, winreg.KEY_READ | vista)
            inst_id = winreg.QueryValueEx(k, instancia)[0]          # ej. MSSQL15.MYSATCOM
            k2 = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                rf"SOFTWARE\Microsoft\Microsoft SQL Server\{inst_id}\MSSQLServer"
                                r"\SuperSocketNetLib\Tcp\IPAll", 0, winreg.KEY_READ | vista)
        except OSError:
            continue
        for valor in ("TcpPort", "TcpDynamicPorts"):
            try:
                p = str(winreg.QueryValueEx(k2, valor)[0]).split(",")[0].strip()
                if p.isdigit() and p != "0":
                    return p
            except OSError:
                pass
    return None


def puerto_por_browser(host: str, instancia: str, intentos: int = 3):
    """Pregunta directo al SQL Browser del host por el puerto de la instancia (con reintentos)."""
    for i in range(intentos):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(1.0 + i)
            s.sendto(b"\x04" + instancia.encode("ascii", "ignore") + b"\x00", (host, 1434))
            data, _ = s.recvfrom(65535)
            s.close()
            p = data[3:].decode("latin-1", "replace").split(";")
            if "tcp" in p and p.index("tcp") + 1 < len(p) and p[p.index("tcp") + 1].isdigit():
                return p[p.index("tcp") + 1]
        except OSError:
            continue
    return None


def variantes_servidor(servidor: str):
    """Rutas a probar, de la más directa a la más lenta."""
    if servidor in _RUTA_OK:
        yield _RUTA_OK[servidor]
    yield servidor
    host, _, inst = servidor.partition("\\")
    if not inst or "," in servidor or servidor.lower().startswith(("tcp:", "np:", "lpc:")):
        return
    if _es_local(host):
        yield f"lpc:{servidor}"                                  # memoria compartida (mismo equipo)
        p = puerto_instancia_local(inst)
        if p:
            yield f"tcp:127.0.0.1,{p}"
    p = puerto_por_browser(host, inst)
    if p:
        yield f"tcp:{host},{p}"
    yield f"np:\\\\{host}\\pipe\\MSSQL${inst}\\sql\\query"    # named pipes


def _es_error_de_red(ex) -> bool:
    t = str(ex).lower()
    return any(x in t for x in ("08001", "hyt00", "xffffffff", "error 26", "buscar el servidor",
                                "locating server", "network-related", "relacionado con la red",
                                "named pipes", "canalizaciones", "timeout", "tiempo de espera"))


def _opciones_cifrado(driver: str) -> list:
    """'Encrypt=optional' solo existe en el ODBC Driver 18; el 17 y anteriores solo aceptan yes/no."""
    if "18" in driver:
        return ["Encrypt=optional;TrustServerCertificate=yes;", "Encrypt=no;", ""]
    if re.search(r"\d", driver):                  # 17, 13, 11, Native Client...
        return ["Encrypt=no;TrustServerCertificate=yes;", "Encrypt=no;", ""]
    return [""]                                   # driver antiguo 'SQL Server'


def _error_de_atributo(ex) -> bool:
    t = str(ex).lower()
    return "invalid value specified for connection string attribute" in t or "valor no valido" in t \
        or "invalid connection string attribute" in t


def _es_error_de_login(ex) -> bool:
    t = str(ex).lower()
    return any(x in t for x in ("18456", "login failed", "error de inicio de sesi", "4060",
                                "cannot open database", "no se puede abrir la base"))


# ---- adaptador python-tds: misma interfaz que pyodbc ('?' como parametro)
class _CursorTDS:
    def __init__(self, cur):
        self._c = cur

    def execute(self, sql, params=()):
        if params:
            self._c.execute(sql.replace("%", "%%").replace("?", "%s"), tuple(params))
        else:
            self._c.execute(sql)
        return self

    def __getattr__(self, nombre):
        return getattr(self._c, nombre)


class _ConexionTDS:
    def __init__(self, cn):
        self._cn = cn

    def cursor(self):
        return _CursorTDS(self._cn.cursor())

    @property
    def autocommit(self):
        return self._cn.autocommit

    @autocommit.setter
    def autocommit(self, valor):
        self._cn.autocommit = valor

    def commit(self):
        self._cn.commit()

    def rollback(self):
        self._cn.rollback()

    def close(self):
        self._cn.close()


def _conectar_tds(c: dict, base: str, servidor: str = None):
    if pytds is None:
        raise RuntimeError("No hay driver ODBC utilizable y falta 'python-tds'.\n"
                           "Ejecuta en una consola:  pip install python-tds")
    srv = (servidor or c["servidor"]).replace("tcp:", "")
    host, _, inst = srv.partition("\\")
    puerto = None
    if "," in host:
        host, puerto = host.split(",", 1)
    if inst and not puerto:
        puerto = (puerto_instancia_local(inst) if _es_local(host) else None) or puerto_por_browser(host, inst)
    if host.lower() in (".", "(local)"):
        host = "localhost"
    kw = {"database": base, "login_timeout": 10, "timeout": TIMEOUT_CONSULTA_SEG, "autocommit": True}   # cambio v2.7
    if puerto:
        kw.update(dsn=host, port=int(puerto))
    else:
        kw["dsn"] = f"{host}\\{inst}" if inst else host   # pytds pregunta al SQL Browser
    if c["win_auth"]:
        from pytds.login import SspiAuth
        kw["auth"] = SspiAuth(server_name=host, port=int(puerto) if puerto else None)
    else:
        kw.update(user=c["usuario"], password=c["clave"])
    return _ConexionTDS(pytds.connect(**kw))


_METODO_OK = {}        # servidor -> ("odbc", driver, ruta, cifrado) | ("tds",)
_DESCRIPCION = {}      # servidor -> texto para mostrar


def conectar_sql(c: dict, base: str = "master", autocommit: bool = True):
    """c: {servidor, win_auth, usuario, clave}. Conecta probando: método recordado -> drivers ODBC (nuevo a viejo)
    -> rutas alternas -> python-tds. nuevo 1.1: autocommit=False para trabajar en transacción (reservar
    secuenciales, ensayo con ROLLBACK)."""
    cn = _conectar_sql(c, base)
    if not autocommit:
        cn.autocommit = False
    return cn


def _conectar_sql(c: dict, base: str):
    srv0 = c["servidor"]
    auth = "Trusted_Connection=yes;" if c["win_auth"] else f"UID={c['usuario']};PWD={c['clave']};"
    errores_db = tuple(x for x in (getattr(pyodbc, "Error", None), getattr(pytds, "Error", None)) if x) or (Exception,)

    def odbc(driver, ruta, cif, espera):
        cn = pyodbc.connect(f"DRIVER={{{driver}}};SERVER={ruta};DATABASE={base};{cif}{auth}",
                            timeout=espera, autocommit=True)
        try:                                 # cambio v2.7: pyodbc no corta consultas (0 = espera infinita)
            cn.timeout = TIMEOUT_CONSULTA_SEG
        except Exception:
            pass
        return cn

    def ok(metodo, desc):
        _METODO_OK[srv0] = metodo
        _DESCRIPCION[srv0] = desc

    # 0) lo que funciono la ultima vez
    m = _METODO_OK.get(srv0)
    if m:
        try:
            return odbc(m[1], m[2], m[3], 10) if m[0] == "odbc" else _conectar_tds(c, base)
        except errores_db + (OSError, RuntimeError) as ex:
            if _es_error_de_login(ex):
                raise
            _METODO_OK.pop(srv0, None)

    ultimo, driver_red = None, None
    # 1) cada driver ODBC con el nombre tal cual
    for drv in drivers_odbc():
        if driver_red:
            break                            # error de red: cambiar de driver no ayuda
        for cif in _opciones_cifrado(drv):
            try:
                cn = odbc(drv, srv0, cif, 10)
                ok(("odbc", drv, srv0, cif), f"ODBC · {drv}")
                return cn
            except errores_db as ex:
                ultimo = ex
                if _es_error_de_login(ex):
                    raise                    # clave mala / sin acceso: ningun driver lo arregla
                if _error_de_atributo(ex):
                    continue                 # este driver no acepta esa opcion: probar la siguiente
                if _es_error_de_red(ex):
                    driver_red = driver_red or (drv, cif)
                break                        # otro error de este driver: probar el siguiente driver

    # 2) problema de red con instancia con nombre: rutas alternas (sin SQL Browser)
    if driver_red:
        drv, cif = driver_red
        for ruta in list(variantes_servidor(srv0))[1:]:
            try:
                cn = odbc(drv, ruta, cif, 6)
                ok(("odbc", drv, ruta, cif), f"ODBC · {drv} · via {ruta}")
                _RUTA_OK[srv0] = ruta
                return cn
            except errores_db as ex:
                ultimo = ex
                if _es_error_de_login(ex):
                    raise

    # 3) sin ODBC: python-tds
    if pytds is not None or not drivers_odbc():
        try:
            cn = _conectar_tds(c, base)
            ok(("tds",), f"python-tds (sin ODBC) · {arquitectura()}")
            return cn
        except errores_db + (OSError, RuntimeError) as ex:
            if ultimo is None or _es_error_de_login(ex) or not drivers_odbc():
                ultimo = ex
    if ultimo is None:
        raise RuntimeError("No se pudo conectar: no hay drivers ODBC de SQL Server visibles para "
                           f"{arquitectura()} y falta python-tds (pip install python-tds).")
    raise ultimo


def driver_en_uso(servidor: str = "") -> str:
    return _DESCRIPCION.get(servidor, "")


def ruta_usada(servidor: str) -> str:
    return _RUTA_OK.get(servidor, "")


def conectar_dsn(dsn, usuario="", clave="", autocommit=False):
    """nuevo 1.1: DSN de ODBC ya creado en el equipo (Sybase / SQL Anywhere del sender, Micros...).
    Sin usuario usa el que guarda el DSN. La clave va entre llaves para que ; o = no rompan la cadena."""
    if pyodbc is None:
        raise RuntimeError("Falta pyodbc para conectar por DSN.")
    dsn = str(dsn or "").strip()
    if not dsn or re.search(r"[;={}]", dsn):
        raise ValueError("Escribe el nombre del DSN de ODBC (ej. FiscalDB).")
    partes = ["DSN=%s" % dsn]
    if str(usuario or "").strip():
        partes += ["UID=%s" % usuario, "PWD={%s}" % str(clave or "").replace("}", "}}")]
    return pyodbc.connect(";".join(partes) + ";", autocommit=autocommit, timeout=10)


# ---------------------------------------------------------------------------------------------------------------
# nuevo 15/12/2026: secretos cifrados con DPAPI (solo sirven en este usuario de Windows y este equipo).
# Nunca se escribe el valor en claro; fuera de Windows no hay almacén seguro y se lanza NotImplementedError.
def _dpapi(datos, cifrar):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(datos, len(datos))
    entrada = BLOB(len(datos), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    salida = BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if cifrar else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(entrada), None, None, None, None, 0x01, ctypes.byref(salida)):
        raise OSError("DPAPI no pudo procesar el secreto")
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(salida.pbData)


def _ruta_secreto(nombre):
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,60}", str(nombre or "")):
        raise ValueError("nombre de secreto no valido")
    base = os.environ.get("SATCOM_DATOS", "")                    # la carpeta de datos de la sesion (portable) si existe
    if not (base and os.path.isdir(base)):
        base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "SatcomLa")
    return os.path.join(base, "secretos", nombre + ".dpapi")


def guardar_secreto(nombre, valor):
    """Guarda `valor` cifrado con DPAPI. Valor vacio = borra el secreto."""
    if not __import__("sys").platform.startswith("win"):
        raise NotImplementedError("Los secretos solo se guardan en Windows (DPAPI)")
    ruta_ = _ruta_secreto(nombre)
    if not valor:
        try:
            os.remove(ruta_)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(ruta_), exist_ok=True)
    with open(ruta_, "wb") as f:
        f.write(_dpapi(str(valor).encode("utf-8"), True))


def leer_secreto(nombre):
    """El secreto guardado, o '' si no hay (o no se puede descifrar: otro usuario/equipo)."""
    if not __import__("sys").platform.startswith("win"):
        raise NotImplementedError("Los secretos solo se guardan en Windows (DPAPI)")
    ruta_ = _ruta_secreto(nombre)
    try:
        with open(ruta_, "rb") as f:
            return _dpapi(f.read(), False).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
