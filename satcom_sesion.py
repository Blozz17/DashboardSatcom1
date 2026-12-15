#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
satcom_sesion.py - Sesión compartida de las herramientas SatcomLa (lo usan el dashboard y los módulos).

Qué resuelve:
    Modo portable      Cuando el .exe corre en el servidor de un cliente, todo lo que las herramientas escriben
                       (preferencias, bitácora, settings del reprocesador, logs de envío, perfil, incidentes) va a
                       UNA carpeta de sesión, no al registro de Windows ni a %TEMP%. Así se puede borrar al salir.
                       Se activa con --portable o con un archivo PORTABLE.txt junto al .exe / dashboard.
    Sanitizar y salir  Lista los rastros (carpeta de sesión, llaves HKCU, %TEMP%\\satcom_dashboard_*.log y los
                       archivos que esta sesión dejó junto al programa), permite guardar las evidencias en un ZIP
                       y los borra. Las copias *_BK_* de secuenciales en la BD del cliente NO se tocan.
    Candado            Solo lectura: mientras exista el archivo SOLO_LECTURA en la carpeta de datos, ningún módulo
                       hace POST al API ni UPDATE de secuenciales (restaurar una copia sí se permite).
    Perfil de sesión   Auto-descubrimiento al arrancar: servicios Satcom, mySatcom.config, cadenas de conexión
                       (sin claves), URLs del API y puertos. Queda en perfil_sesion.json para prellenar módulos.
    Incidente          Expediente del ticket (incidente.json): ticket, cliente, país, servidor, emisor y folios.
                       Los módulos lo leen para prellenar y le agregan evidencias; el dashboard arma la nota de cierre.
    Captura            Texto ASCII corto, de ancho fijo, para la captura de pantalla que pasa al ticket.

La comunicación entre procesos es por variables de entorno (SATCOM_DATOS, SATCOM_PORTABLE) que el dashboard
hereda a cada módulo, y por archivos en la carpeta de datos (candado e incidente activo), que se ven en vivo.

No importa PySide6 al cargarse: se puede usar desde la consola y desde las pruebas.
"""
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime

VERSION = "1.1"                                          # cambio: claves_web.json (Reproceso web) no viaja y se borra

ENV_DATOS = "SATCOM_DATOS"
ENV_PORTABLE = "SATCOM_PORTABLE"
ENV_INICIO = "SATCOM_INICIO"                 # marca de tiempo del arranque de la sesión (epoch)
ENV_REG_PREVIO = "SATCOM_REG_PREVIO"         # llaves HKCU que ya existían al arrancar (no se marcan para borrar)
MARCA_PORTABLE = "PORTABLE.txt"
CANDADO = "SOLO_LECTURA"
PUNTERO_INCIDENTE = "incidente_activo.json"
PERFIL = "perfil_sesion.json"
PREFIJO_SESION = "_sesion_"

# Archivos que los módulos dejan junto al programa (fuera del modo portable). Se borran al sanitizar
# solo si se modificaron durante esta sesión, para no tocar lo que venía en el ZIP.
JUNTO_AL_PROGRAMA = ("bitacora.jsonl", "reprocesador_settings.json", "reprocesador_errores.log", PERFIL,
                     PUNTERO_INCIDENTE, CANDADO)
CARPETAS_JUNTO = ("logs_envio", "incidentes")
REGISTRO = (r"Software\SatcomLa", r"Software\ReprocesoComprobantes")


# --------------------------------------------------------------------------
# Carpetas
# --------------------------------------------------------------------------
def carpeta_programa():
    """Junto al .exe cuando está congelado; si no, la carpeta de este archivo."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def es_portable():
    return os.environ.get(ENV_PORTABLE) == "1"


def carpeta_datos(defecto=None):
    """Donde escriben las herramientas: la de la sesión (portable), la que fijó el dashboard o 'defecto'."""
    d = os.environ.get(ENV_DATOS, "")
    if d and os.path.isdir(d):
        return d
    return defecto or carpeta_programa()


def ruta(nombre, defecto=None):
    return os.path.join(carpeta_datos(defecto), nombre)


def pedir_portable(base=None):
    """True si hay PORTABLE.txt junto al programa (el ZIP que se lleva al cliente lo trae)."""
    return os.path.isfile(os.path.join(base or carpeta_programa(), MARCA_PORTABLE))


def iniciar(portable=None, base=None):
    """Lo llama el dashboard al arrancar. Deja SATCOM_DATOS / SATCOM_PORTABLE en el entorno (los módulos que abre
    los heredan). Devuelve dict(portable, datos, nueva)."""
    base = base or carpeta_programa()
    if portable is None:
        portable = es_portable() or pedir_portable(base)
    os.environ.setdefault(ENV_INICIO, str(int(datetime.now().timestamp())))
    if ENV_REG_PREVIO not in os.environ:                 # llaves que ya existian: son del usuario, no de esta sesion
        os.environ[ENV_REG_PREVIO] = "|".join(k for k in REGISTRO if _registro_existe(k))
    if not portable:
        os.environ.setdefault(ENV_DATOS, base)
        return dict(portable=False, datos=carpeta_datos(base), nueva=False)
    actual = os.environ.get(ENV_DATOS, "")
    if es_portable() and actual and os.path.isdir(actual):
        return dict(portable=True, datos=actual, nueva=False)
    nombre = PREFIJO_SESION + datetime.now().strftime("%Y%m%d_%H%M%S")
    for padre in (base, tempfile.gettempdir()):          # si junto al .exe no se puede escribir, a %TEMP%
        d = os.path.join(padre, nombre)
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "LEEME.txt"), "w", encoding="utf-8") as f:
                f.write("Carpeta de sesion de las herramientas SatcomLa (modo portable).\n"
                        "Se borra con 'Sanitizar y salir' del Centro de herramientas.\n")
            break
        except OSError:
            continue
    else:
        raise OSError("No se pudo crear la carpeta de sesión ni junto al programa ni en %TEMP%.")
    os.environ[ENV_DATOS] = d
    os.environ[ENV_PORTABLE] = "1"
    return dict(portable=True, datos=d, nueva=True)


def ajustes(org, app):
    """QSettings: en modo portable, un .ini dentro de la sesión; si no, el registro de siempre."""
    from PySide6.QtCore import QSettings
    if es_portable():
        d = os.path.join(carpeta_datos(), "ajustes")
        os.makedirs(d, exist_ok=True)
        return QSettings(os.path.join(d, "%s_%s.ini" % (org, app)), QSettings.Format.IniFormat)
    return QSettings(org, app)


# --------------------------------------------------------------------------
# Candado de solo lectura
# --------------------------------------------------------------------------
class SoloLectura(RuntimeError):
    pass


def solo_lectura():
    return os.path.isfile(ruta(CANDADO))


def poner_solo_lectura(si):
    r = ruta(CANDADO)
    if si:
        with open(r, "w", encoding="utf-8") as f:
            f.write("Candado de solo lectura puesto %s\n" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    elif os.path.isfile(r):
        os.remove(r)
    return solo_lectura()


def exigir_escritura(accion):
    """Llamar justo antes de un POST al API o un UPDATE. Lanza SoloLectura si el candado está puesto."""
    if solo_lectura():
        raise SoloLectura("Candado de solo lectura activo: no se permite %s. Se quita desde el Centro de "
                          "herramientas (botón Candado)." % accion)


# --------------------------------------------------------------------------
# Texto para captura de pantalla
# --------------------------------------------------------------------------
def ascii(s):
    """Sin tildes ni símbolos raros (el teclado / la fuente del remoto no siempre los tiene)."""
    s = unicodedata.normalize("NFKD", str(s if s is not None else ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("·", "-").replace("—", "-").replace("–", "-").replace("…", "...").replace("→", "->")
    return s.encode("ascii", "replace").decode("ascii")


def para_captura(titulo, filas, ancho=100, max_lineas=28):
    """filas: lista de str o de tuplas (columnas). Devuelve texto ASCII que cabe en una captura.
    Si sobran filas, la última línea dice cuántas quedaron fuera."""
    out = ["== %s ==  %s" % (ascii(titulo), datetime.now().strftime("%Y-%m-%d %H:%M"))]
    tuplas = [f for f in filas if isinstance(f, (list, tuple))]
    anchos = []
    if tuplas:
        n = max(len(t) for t in tuplas)
        anchos = [min(max(len(ascii(t[i])) if i < len(t) else 0 for t in tuplas), 40) for i in range(n)]
    cuerpo = []
    for f in filas:
        if isinstance(f, (list, tuple)):
            partes = [ascii(v)[:anchos[i]].ljust(anchos[i]) if i < len(f) - 1 else ascii(v)
                      for i, v in enumerate(f)]
            linea = " ".join(partes).rstrip()
        else:
            linea = ascii(f)
        cuerpo.append(linea[:ancho])
    caben = max_lineas - 1
    if len(cuerpo) > caben:
        cuerpo = cuerpo[:caben - 1] + ["... y %d linea(s) mas" % (len(cuerpo) - caben + 1)]
    return "\n".join(out + cuerpo)


# --------------------------------------------------------------------------
# Perfil de sesión (auto-descubrimiento)
# --------------------------------------------------------------------------
PATRON_SERVICIO = r"satcom|mysatcom|envio\.?tramas|sender|api\.?integracion|pendientes|flip|ofis"
RAICES_CONFIG = (r"C:\MySatcom", r"D:\MySatcom", r"C:\SATCOM", r"D:\SATCOM", r"C:\DatosAPP")


def _powershell(script, espera=25):
    """Corre PowerShell sin ventana y devuelve stdout ('' si no se puede)."""
    if os.name != "nt":
        return ""
    kw = dict(capture_output=True, text=True, timeout=espera, encoding="utf-8", errors="replace")
    kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script], **kw)
        return r.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def servicios_satcom():
    """[dict(nombre, estado, inicio, ruta)] de los servicios Windows de Satcom (vacío fuera de Windows)."""
    txt = _powershell("Get-CimInstance Win32_Service | ?{$_.Name -match '%s' -and $_.Name -notmatch 'update'} | "
                      "select Name,State,StartMode,PathName | ConvertTo-Json -Compress" % PATRON_SERVICIO)
    try:
        datos = json.loads(txt) if txt.strip() else []
    except ValueError:
        return []
    if isinstance(datos, dict):
        datos = [datos]
    return [dict(nombre=d.get("Name", ""), estado=d.get("State", ""), inicio=d.get("StartMode", ""),
                 ruta=d.get("PathName", "") or "") for d in datos]


def _exe_de(path_name):
    p = (path_name or "").strip()
    if p.startswith('"'):
        return p[1:].split('"', 1)[0]
    m = re.match(r"(.+?\.exe)\b", p, re.I)
    return m.group(1) if m else p


def candidatos_config(servicios=None):
    """Rutas de mySatcom.config: subiendo desde el exe de cada servicio (hasta 4 niveles) y en las raíces típicas."""
    vistos, out = set(), []

    def agregar(r):
        k = os.path.normcase(os.path.abspath(r))
        if k not in vistos and os.path.isfile(r):
            vistos.add(k)
            out.append(r)
    for s in servicios or []:
        d = os.path.dirname(_exe_de(s.get("ruta")))
        for _ in range(5):
            if not d:
                break
            agregar(os.path.join(d, "mySatcom.config"))
            nd = os.path.dirname(d)
            if nd == d:
                break
            d = nd
    for raiz in RAICES_CONFIG:
        for patron in ("mySatcom.config", "*/mySatcom.config", "*/*/mySatcom.config"):
            for r in glob.glob(os.path.join(raiz, patron)):
                agregar(r)
    return out


def llaves_config(ruta_cfg):
    """{Nombre: (Valor, Encriptado)} de un mySatcom.config."""
    raiz = ET.parse(ruta_cfg).getroot()
    out = {}
    for k in raiz.iter("myKey"):
        n = (k.findtext("Nombre") or "").strip()
        if n:
            out[n] = ((k.findtext("Valor") or "").strip(), (k.findtext("Encriptado") or "").strip().lower() == "true")
    return out


def cadena_sin_clave(valor):
    p = {}
    for parte in (valor or "").split(";"):
        if "=" in parte:
            a, b = parte.split("=", 1)
            p[a.strip().lower()] = b.strip()
    sec = (p.get("integrated security") or p.get("trusted_connection") or "").lower()
    return dict(servidor=p.get("server") or p.get("data source") or "",
                base=p.get("initial catalog") or p.get("database") or "",
                usuario=p.get("user id") or p.get("uid") or "",
                win_auth=sec in ("true", "yes", "sspi"))


def _host_puerto(url, defecto=80):
    m = re.match(r"^\s*(?:(\w+)://)?([^/:\s]+)(?::(\d+))?", url or "")
    if not m:
        return "", 0
    esquema, host, puerto = m.groups()
    return host, int(puerto) if puerto else (443 if (esquema or "").lower() == "https" else defecto)


def probar_puerto(host, puerto, espera=1.5):
    try:
        with socket.create_connection((host, int(puerto)), timeout=espera):
            return True
    except (OSError, ValueError):
        return False


def perfil_desde_config(ruta_cfg, probar=True):
    """Lo útil del config para los módulos, sin claves."""
    k = llaves_config(ruta_cfg)
    conexiones = []
    for n in ("Transaccional", "PivotConsulta", "TransaccionalMySatcom"):
        if n in k and k[n][0]:
            c = dict(llave=n, encriptado=k[n][1])
            if not k[n][1]:
                c.update(cadena_sin_clave(k[n][0]))
            conexiones.append(c)
    urls = {n: k[n][0] for n in ("ApiClientUrl", "ApiDominio", "ApiUrl", "UrlLogs", "UrlNotificaciones") if k.get(n, ("",))[0]}
    destinos = []
    for n, u in urls.items():
        h, p = _host_puerto(u)
        if h and (h, p) not in [(d["host"], d["puerto"]) for d in destinos]:
            destinos.append(dict(nombre=n, host=h, puerto=p))
    if k.get("RabbitServer", ("",))[0]:
        p = k.get("RabbitPort", ("5672",))[0]
        destinos.append(dict(nombre="RabbitMQ", host=k["RabbitServer"][0], puerto=int(p) if p.isdigit() else 5672))
    srv = next((c["servidor"] for c in conexiones if c.get("servidor")), "")
    if srv:
        h = re.split(r"[\\,]", srv)[0].replace("tcp:", "")
        h = "127.0.0.1" if h in (".", "(local)", "localhost") else h
        m = re.search(r",(\d+)$", srv)
        if m or "\\" not in srv:                         # instancia nombrada sin puerto fijo: no se prueba
            destinos.append(dict(nombre="SQL Server", host=h, puerto=int(m.group(1)) if m else 1433))
    if probar:
        for d in destinos:
            d["ok"] = probar_puerto(d["host"], d["puerto"])
    amb = k.get("AmbientePruebas", ("",))[0]
    raiz = os.path.dirname(ruta_cfg)
    return dict(config=ruta_cfg, raiz=raiz, conexiones=conexiones, urls=urls, destinos=destinos,
                ambiente_pruebas=amb, prefijo_ambiente=k.get("PrefijoAmbiente", ("",))[0])


def descubrir(probar=True, servicios=None):
    """Perfil completo del servidor donde corre la herramienta. No guarda claves."""
    servicios = servicios_satcom() if servicios is None else servicios
    cands = candidatos_config(servicios)
    p = dict(creado=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), equipo=socket.gethostname(),
             servicios=servicios, configs=cands, config="", conexiones=[], urls={}, destinos=[], avisos=[])
    if cands:
        try:
            p.update(perfil_desde_config(cands[0], probar))
        except (ET.ParseError, OSError) as ex:
            p["avisos"].append("No se pudo leer %s: %s" % (cands[0], ex))
        if len(cands) > 1:
            p["avisos"].append("Hay %d mySatcom.config; se tomó el primero." % len(cands))
    else:
        p["avisos"].append("No se encontró mySatcom.config (servicios ni rutas típicas).")
    return p


def guardar_perfil(p):
    p = dict(p)
    if "tipo_cliente" not in p:                  # un descubrimiento nuevo no borra lo que Julian eligio
        previo = tipo_cliente()
        if previo:
            p["tipo_cliente"] = previo
    with open(ruta(PERFIL), "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
    return ruta(PERFIL)


TIPOS_CLIENTE = ("hosting", "inhouse")


def tipo_cliente(perfil_=None):
    """'hosting', 'inhouse' o '' (sin definir). Nunca lanza: archivo ausente o danado = ''."""
    try:
        d = perfil_ if perfil_ is not None else perfil()
        v = str((d or {}).get("tipo_cliente") or "").strip().lower()
    except Exception:
        return ""
    return v if v in TIPOS_CLIENTE else ""


def fijar_tipo_cliente(valor, ruta_=None):
    """Guarda hosting / inhouse (o '' para quitarlo) en perfil_sesion.json, sin tocar lo demas. Sin claves."""
    v = str(valor or "").strip().lower()
    if v and v not in TIPOS_CLIENTE:
        raise ValueError("tipo de cliente debe ser 'hosting' o 'inhouse'")
    destino = ruta_ or ruta(PERFIL)
    try:
        with open(destino, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    if v:
        d["tipo_cliente"] = v
    else:
        d.pop("tipo_cliente", None)
    with open(destino, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def perfil():
    try:
        with open(ruta(PERFIL), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def resumen_perfil(p):
    """Líneas cortas para mostrar en el dashboard."""
    if not p:
        return ["Sin perfil todavía."]
    out = ["Equipo %s" % p.get("equipo", "?")]
    if p.get("config"):
        out.append("Config: %s" % p["config"])
    for c in p.get("conexiones", []):
        out.append("%s -> %s" % (c["llave"], "encriptada" if c.get("encriptado") else
                                 "%s / %s (%s)" % (c.get("servidor"), c.get("base"), c.get("usuario") or "Windows")))
    for d in p.get("destinos", []):
        if "ok" in d:
            out.append("%-18s %s:%s %s" % (d["nombre"], d["host"], d["puerto"], "OK" if d["ok"] else "SIN RESPUESTA"))
    activos = [s for s in p.get("servicios", []) if s.get("estado") == "Running"]
    if p.get("servicios"):
        out.append("Servicios Satcom: %d de %d corriendo" % (len(activos), len(p["servicios"])))
    if str(p.get("ambiente_pruebas", "")).lower() == "true":
        out.append("AVISO: AmbientePruebas=true en este config")
    return out + list(p.get("avisos", []))


# --------------------------------------------------------------------------
# Incidente (expediente del ticket)
# --------------------------------------------------------------------------
CAMPOS_INCIDENTE = ("ticket", "cliente", "pais", "servidor", "emisor", "folios", "descripcion")


def _limpio(s):
    return re.sub(r"[^\w\-]+", "_", str(s or "")).strip("_")[:40] or "sin_ticket"


def nuevo_incidente(**campos):
    datos = {k: str(campos.get(k, "") or "").strip() for k in CAMPOS_INCIDENTE}
    ahora = datetime.now()
    d = os.path.join(carpeta_datos(), "incidentes", "%s_%s" % (ahora.strftime("%Y%m%d_%H%M"), _limpio(datos["ticket"])))
    os.makedirs(os.path.join(d, "evidencias"), exist_ok=True)
    datos.update(abierto=ahora.strftime("%Y-%m-%d %H:%M:%S"), cerrado="", evidencias=[], carpeta=d)
    r = os.path.join(d, "incidente.json")
    _escribir_json(r, datos)
    _escribir_json(ruta(PUNTERO_INCIDENTE), dict(ruta=r))
    return r


def _escribir_json(r, datos):
    tmp = r + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.replace(tmp, r)


def ruta_incidente():
    try:
        with open(ruta(PUNTERO_INCIDENTE), encoding="utf-8") as f:
            r = json.load(f).get("ruta", "")
        return r if os.path.isfile(r) else ""
    except (OSError, ValueError):
        return ""


def incidente_actual():
    r = ruta_incidente()
    if not r:
        return None
    try:
        with open(r, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def actualizar_incidente(**campos):
    r = ruta_incidente()
    inc = incidente_actual()
    if not inc:
        return None
    inc.update({k: str(v or "").strip() for k, v in campos.items() if k in CAMPOS_INCIDENTE})
    _escribir_json(r, inc)
    return inc


def anotar_evidencia(modulo, titulo, frase="", detalle="", archivos=()):
    """Agrega una evidencia al incidente activo (si hay). 'frase' va a la nota de cierre: en voz pasiva,
    p. ej. 'Se revisó el estado de los servicios de mySatcom en el servidor'. Los archivos (< 5 MB) se copian."""
    r = ruta_incidente()
    inc = incidente_actual()
    if not inc:
        return False
    copiados = []
    for a in archivos or ():
        if a.lower().endswith((".config", "settings.json")):      # traen claves: no van al expediente
            continue
        try:
            if os.path.isfile(a) and os.path.getsize(a) < 5 * 1024 * 1024:
                dst = os.path.join(inc["carpeta"], "evidencias", os.path.basename(a))
                shutil.copy2(a, dst)
                copiados.append(dst)
        except OSError:
            pass
    inc.setdefault("evidencias", []).append(dict(t=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), modulo=modulo,
                                                 titulo=titulo, frase=frase, detalle=detalle, archivos=copiados))
    _escribir_json(r, inc)
    return True


def cerrar_incidente():
    inc = incidente_actual()
    if inc:
        inc["cerrado"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _escribir_json(os.path.join(inc["carpeta"], "incidente.json"), inc)
    try:
        os.remove(ruta(PUNTERO_INCIDENTE))
    except OSError:
        pass
    return inc


PAIS_NOMBRE = {"CO": "Colombia", "EC": "Ecuador", "CR": "Costa Rica", "PA": "Panamá", "BO": "Bolivia"}


def nota_cierre(inc, bitacora=None):
    """Párrafos formales en voz pasiva (sin tablas: la herramienta de tickets no las acepta)."""
    if not inc:
        return ""
    pais = PAIS_NOMBRE.get(inc.get("pais", "").upper(), inc.get("pais", ""))
    p1 = "Se atendió el caso %s del cliente %s" % (inc.get("ticket") or "sin número", inc.get("cliente") or "indicado")
    if pais:
        p1 += " (%s)" % pais
    if inc.get("emisor"):
        p1 += ", emisor %s" % inc["emisor"]
    p1 += "."
    if inc.get("descripcion"):
        p1 += " El caso fue reportado por: %s." % inc["descripcion"].rstrip(".")
    if inc.get("folios"):
        p1 += " Los documentos involucrados fueron: %s." % ", ".join(re.split(r"[\s,;]+", inc["folios"].strip()))
    if inc.get("servidor"):
        p1 += " La revisión se realizó en el servidor %s." % inc["servidor"]
    frases = []
    for e in inc.get("evidencias", []):
        f = (e.get("frase") or "").strip()
        if f and f not in frases:
            frases.append(f.rstrip(".") + ".")
    inicio = inc.get("abierto", "")
    for e in reversed(bitacora or []):                   # la bitácora viene de la más nueva a la más vieja
        if inicio and e.get("t", "") >= inicio and e.get("nota"):
            frases.append(e["nota"].strip())
    p2 = " ".join(frases) if frases else "Se realizó la revisión técnica correspondiente."
    p3 = "Se deja constancia de las evidencias en el expediente del caso."
    return "\n\n".join([p1, p2, p3])


# --------------------------------------------------------------------------
# Rastros y sanitizar
# --------------------------------------------------------------------------
def _inicio():
    try:
        return float(os.environ.get(ENV_INICIO, "0"))
    except ValueError:
        return 0.0


def _registro_existe(llave):
    if os.name != "nt":
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, llave))
        return True
    except OSError:
        return False


def _borrar_registro(llave):
    import winreg

    def borrar(raiz, sub):
        with winreg.OpenKey(raiz, sub, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    hijo = winreg.EnumKey(k, 0)
                except OSError:
                    break
                borrar(raiz, sub + "\\" + hijo)
        winreg.DeleteKey(raiz, sub)
    borrar(winreg.HKEY_CURRENT_USER, llave)


def rastros(base=None):
    """[dict(tipo, ruta, detalle)] de lo que las herramientas dejaron en este equipo."""
    base = base or carpeta_programa()
    out = []
    datos = carpeta_datos(base)
    if es_portable() and os.path.isdir(datos):
        out.append(dict(tipo="carpeta", ruta=datos, detalle="carpeta de la sesión (ajustes, bitácora, incidentes, logs)"))
    for r in glob.glob(os.path.join(tempfile.gettempdir(), "satcom_dashboard_*.log")):
        out.append(dict(tipo="archivo", ruta=r, detalle="salida de un módulo"))
    t0 = _inicio()
    for n in JUNTO_AL_PROGRAMA:
        r = os.path.join(base, n)
        if os.path.isfile(r) and os.path.getmtime(r) >= t0 and os.path.normcase(r) != os.path.normcase(datos):
            out.append(dict(tipo="archivo", ruta=r, detalle="creado o cambiado en esta sesión"))
    r = os.path.join(base, "claves_web.json")             # nuevo v1.1: acceso recordado del Reproceso web, siempre
    if os.path.isfile(r) and os.path.normcase(os.path.dirname(r)) != os.path.normcase(datos):
        out.append(dict(tipo="archivo", ruta=r, detalle="usuarios y claves recordados del Reproceso web (cifrados)"))
    for n in CARPETAS_JUNTO:
        r = os.path.join(base, n)
        if os.path.isdir(r) and os.path.getmtime(r) >= t0:
            out.append(dict(tipo="carpeta", ruta=r, detalle="creada o cambiada en esta sesión"))
    for n in glob.glob(os.path.join(base, PREFIJO_SESION + "*")):
        if os.path.isdir(n) and os.path.normcase(n) != os.path.normcase(datos):
            out.append(dict(tipo="carpeta", ruta=n, detalle="sesión portable anterior"))
    if getattr(sys, "frozen", False):                    # los scripts que el .exe desplego junto a el
        d = os.path.join(carpeta_programa(), "Herramientas SatcomLa")
        if os.path.isdir(d):
            out.append(dict(tipo="carpeta", ruta=d, detalle="scripts que el .exe desplegó (se vuelven a crear al abrirlo)"))
    previas = set(filter(None, os.environ.get(ENV_REG_PREVIO, "").split("|")))
    for llave in REGISTRO:
        if _registro_existe(llave):
            ya = llave in previas
            out.append(dict(tipo="registro", ruta="HKCU\\" + llave, previo=ya,
                            detalle="preferencias de las herramientas" + (" (ya existían antes de esta sesión: "
                                                                          "desmarcadas)" if ya else "")))
    return out


NO_EXPORTAR = ("reprocesador_settings.json", "claves_web.json")   # claves cifradas: no viajan (cambio v1.1)


def guardar_evidencias(destino_zip, base=None):
    """ZIP con los incidentes y la bitácora de la sesión (sin settings con claves). Devuelve la ruta."""
    datos = carpeta_datos(base)
    with zipfile.ZipFile(destino_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for raiz, _, archivos in os.walk(datos):
            for a in archivos:
                if a in NO_EXPORTAR or a.endswith((".tmp", ".config")):     # los .config traen cadenas con clave
                    continue
                r = os.path.join(raiz, a)
                if os.path.abspath(r) == os.path.abspath(destino_zip):
                    continue
                z.write(r, os.path.relpath(r, datos))
    return destino_zip


def sanitizar(lista=None, base=None):
    """Borra los rastros (los de rastros() o los que se pasen). Devuelve (borrados, errores)."""
    lista = rastros(base) if lista is None else lista
    hechos, errores = [], []
    for r in lista:
        try:
            if r["tipo"] == "archivo":
                os.remove(r["ruta"])
            elif r["tipo"] == "carpeta":
                shutil.rmtree(r["ruta"])
            elif r["tipo"] == "registro":
                _borrar_registro(r["ruta"].split("\\", 1)[1])
            hechos.append(r["ruta"])
        except OSError as ex:
            errores.append("%s: %s" % (r["ruta"], ex))
    for v in (ENV_DATOS, ENV_PORTABLE):
        os.environ.pop(v, None)
    return hechos, errores


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Sesión de las herramientas SatcomLa (perfil, rastros, candado).")
    ap.add_argument("--descubrir", action="store_true", help="muestra el perfil de este servidor (sin claves)")
    ap.add_argument("--rastros", action="store_true", help="lista lo que las herramientas dejaron en este equipo")
    a = ap.parse_args(argv)
    if a.descubrir:
        print(para_captura("Perfil de sesion", resumen_perfil(descubrir())))
    if a.rastros:
        for r in rastros():
            print("%-8s %s  (%s)" % (r["tipo"], r["ruta"], r["detalle"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
