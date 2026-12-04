#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diagnostico_mysatcom.py - Diagnóstico de instalaciones mySatcom (Centro de herramientas SatcomLa).

Pestañas:
    1. Config      revisa un mySatcom.config: llaves que faltan (conexión, Rabbit, Redis, logs, API, ambiente,
                   colas), cadenas que apuntan a servidores distintos, ambiente de pruebas en produccion,
                   guest de Rabbit fuera de localhost, llaves repetidas... Compara con los appsettings.json de
                   ApiClientV5 / ApiV5 / BridgeV5 / ServicioPendientes (paso 3 de la actualizacion) y prueba
                   los puertos. Para servidores sin Python: arma el mismo chequeo en PowerShell (resultado en
                   una pantalla, sin mostrar claves).
    2. API         consulta comprobantes en el API Satcom.Client (por IdComprobante o por fechas) y descarga el
                   XML / PDF autorizado decodificando el Base64 (nunca guarda el JSON como .xml).
    3. Scripts SQL reproceso en fiscalDB.TRANSACCION_FE (TF_ESTADO = -1, con revisión antes y transaccion) y ver
                   la definicion de los SP que tocan el log del comprobante.
    0. Servidor    (v1.2) una sola conexion: lee el mySatcom.config, toma de ahi la cadena de la BD (clave solo en
                   memoria) y revisa todo junto: config, puertos, servicios / IIS / quien escucha cada puerto / visor de
                   eventos / caidas / LogError_ / disco de este equipo, bases y compatibilidad, consecutivos
                   (conciliador.py), rechazos de la BD y buckets desde log_tramas_flip (mapa_buckets.py). (v1.6) colas
                   Prod_* de RabbitMQ (API de administracion), Seq de UrlLogs y servicios del manual que faltan. Sin el .exe,
                   arma el PowerShell y el T-SQL equivalentes.

Las claves nunca se guardan en disco: las del config se usan solo en memoria.
"""
import base64
import binascii
import io
import json
import os
import re
import socket
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import OrderedDict
from datetime import datetime

import satcom_core as SC                                 # nuevo v1.8.4: núcleo común (config y ofuscación)

VERSION = "1.8.6"  # cambio 1.8.6 (04/12/2026): script de reproceso de fiscalDB con TF_ESTADO_COMPROBANTE y aviso de CR (MARINA). Antes 1.8.5:                                        # 03/12/2026 1.8.5: firma con fe_fecha_vigencia_firma (vía Pendientes). 1.8.4: config y ofuscación desde satcom_core. 02/12/2026 1.8.3: vencimiento de la firma electrónica (sc_firma_emisor). 1.8.2 cambio: --revisar con ruta mala o XML dañado da un mensaje, no traceback (revisión 27/11/2026)
# cambio v1.8.1: ajustes tras correrlo en el lab (400 = login OK, se_usuario en sat_seguridad, emisor real)
# cambio v1.8: prueba el login del API, revisa el usuario de Servicios y los bloqueos en SQL
# cambio v1.7: config clasico (sin Rabbit/Redis/Seq) y FLIP en ApiUrl

# ==========================================================================
# 1. mySatcom.config
# ==========================================================================
CONEXIONES = ("Transaccional", "PivotConsulta", "TransaccionalMySatcom")
COLAS_CONOCIDAS = ("DtoDetalleLog", "sat_mail_comprobantes", "DtoComprobante", "DtoComprobanteSender",
                   "DtoComprobanteApiLocal", "sat_proceso_cliente_local", "DtoLog")
# llave, grupo, exigencia ('si' obligatoria, 'flip' solo FLIP, 'rec' recomendada), para que sirve
LLAVES = [
    ("Transaccional", "Conexión", "si", "Cadena principal hacia sat_catalogo"),
    ("PivotConsulta", "Conexión", "si", "Cadena para consultas y catalogos"),
    ("TransaccionalMySatcom", "Conexión", "flip", "Cadena que usan FLIP y la sincronizacion"),
    ("MqService", "Colas", "si", "Motor de colas (Rabbit)"),
    ("RabbitServer", "Colas", "si", "Servidor de RabbitMQ"),
    ("RabbitPort", "Colas", "si", "Puerto de RabbitMQ (5672)"),
    ("RabbitUser", "Colas", "si", "Usuario de RabbitMQ"),
    ("RabbitPassword", "Colas", "si", "Clave de RabbitMQ"),
    ("ColasTrabajo", "Colas", "si", "Colas que atiende ServicioPendientes y cuantos hilos"),
    ("PrefijoAmbiente", "Colas", "rec", "Prefijo de las colas (Prod_ en produccion)"),
    ("RedisServer", "Cache", "si", "Servidor de Redis"),
    ("RedisPort", "Cache", "si", "Puerto de Redis (6379)"),
    ("RedisPassword", "Cache", "si", "Clave de Redis (puede ir vacía en instalaciones locales)"),
    ("TimeOutSQL", "Cache", "rec", "Tiempo máximo de las consultas SQL"),
    ("UrlLogs", "Servicios", "si", "Servidor de logs (Seq)"),
    ("ApiDominio", "Servicios", "si", "URL del API (ApiV5)"),
    ("ApiClientUrl", "Servicios", "si", "URL del ApiClient (ApiClientV5)"),
    ("UrlNotificaciones", "Servicios", "rec", "ApiClient para notificaciones de reporteria"),
    ("AmbientePruebas", "Ambiente", "si", "true = servicios de prueba; en produccion va false"),
]


class Hallazgo:
    def __init__(self, nivel, grupo, llave, mensaje, hacer=""):
        self.nivel, self.grupo, self.llave, self.mensaje, self.hacer = nivel, grupo, llave, mensaje, hacer

    def __repr__(self):
        return "%s %s %s: %s" % (self.nivel, self.grupo, self.llave, self.mensaje)


def leer_config(ruta):
    """Lista de (nombre, valor, encriptado) en el orden del archivo (incluye repetidas)."""
    return SC.leer_llaves(ruta)                                                            # cambio v1.8.4: núcleo común


def desofuscar(v):
    """UsuarioAPI / ClaveAPI: Base64 de cada letra seguida de 0/1."""
    return SC.desofuscar(v)                                                                # cambio v1.8.4: núcleo común


def cadena(valor):
    """'Server=x;User ID=y;...' -> dict sin la clave (solo dice si la trae)."""
    c = SC.parsear_cadena(valor)                                                           # cambio v1.8.4: núcleo común
    return {"servidor": c["servidor"], "usuario": c["usuario"], "base": c["base"],
            "windows": c["win_auth"], "tiene_clave": bool(c["clave"])}


def colas(valor):
    """'DtoDetalleLog:10,sat_mail:5|DtoLog' -> [(cola, hilos o None)]."""
    out = []
    for parte in re.split(r"[,|;]", valor or ""):
        parte = parte.strip()
        if not parte:
            continue
        n, _, h = parte.partition(":")
        out.append((n.strip(), int(h) if h.strip().isdigit() else None))
    return out


def _url_ok(v):
    u = urllib.parse.urlparse(v or "")
    return u.scheme in ("http", "https") and bool(u.netloc)


def _host_puerto(v, defecto=None):
    """URL o host -> (host, puerto)."""
    u = urllib.parse.urlparse(v if "://" in (v or "") else "tcp://" + (v or ""))
    puerto = u.port or defecto or (443 if u.scheme == "https" else 80)
    return u.hostname or "", puerto


def revisar_config(entradas, es_flip=True):
    """Devuelve (hallazgos, llaves) a partir de leer_config()."""
    H = []
    llaves = OrderedDict()
    vistas = {}
    for n, v, e in entradas:
        vistas[n.lower()] = vistas.get(n.lower(), 0) + 1
        llaves.setdefault(n, (v, e))
    low = {k.lower(): k for k in llaves}

    def val(n):
        k = low.get(n.lower())
        return llaves[k][0] if k else None

    def enc(n):
        k = low.get(n.lower())
        return llaves[k][1] if k else False

    for n, c in vistas.items():
        if c > 1:
            H.append(Hallazgo("ERROR", "Archivo", low[n], f"La llave aparece {c} veces: el servicio toma solo una y "
                              "no se sabe cual.", "Dejar una sola."))
    # nuevo v1.7: config "clasico" de produccion (cliente real 27/11/2026): Version 5, sin Rabbit, Redis, Seq ni
    # ApiClientUrl, y FLIP en ApiUrl (http://localhost:9010/). No es un error: se resume en una linea en vez de 14 avisos.
    sin = [n for n, g, _, _ in LLAVES if (g in ("Colas", "Cache") and n != "TimeOutSQL") or
           n in ("UrlLogs", "ApiDominio", "ApiClientUrl", "UrlNotificaciones")]
    clasico = all(val(n) is None for n in sin)
    if clasico:
        H.append(Hallazgo("INFO", "Config", "esquema clásico", "Sin RabbitMQ, Redis, Seq ni ApiClientUrl (config Version %s): "
                          "los servicios usan sus propios appsettings o no los necesitan. No se revisan esas llaves." % (
                              val("Version") or "?"),
                          "Si la instalación sí usa colas o Seq, comparar con los appsettings.json (carpeta SATCOM)."))
    if val("ApiClientUrl") is None and val("ApiUrl"):
        H.append(Hallazgo("INFO", "Servicios", "ApiUrl", "Sin ApiClientUrl: FLIP y el Reprocesador toman ApiUrl (%s)." % val("ApiUrl"),
                          "Confirmar con el paso «APIs (Swagger)» que ahí responde FLIP."))
    for n, grupo, exige, para in LLAVES:
        if clasico and n in sin:
            continue
        if val(n) is None:
            if grupo == "Conexión" and (exige == "si" or es_flip):
                H.append(Hallazgo("ERROR", grupo, n, f"Falta la llave ({para}).", "Agregarla con el servidor, usuario y "
                                  "clave de la instalación."))
            elif exige in ("si", "flip"):
                H.append(Hallazgo("AVISO", grupo, n, f"No esta en el config ({para}).",
                                  "Desde la v5 va en el mySatcom.config; si no, debe estar en el appsettings.json de cada "
                                  "app (elige la carpeta SATCOM para comparar)."))
            elif exige == "rec":
                H.append(Hallazgo("AVISO", grupo, n, f"No esta ({para}).", "Revisar si esta instalación la necesita."))
    # conexiones
    servidores = {}
    for n in CONEXIONES:
        v = val(n)
        if v is None:
            continue
        if enc(n):
            H.append(Hallazgo("INFO", "Conexión", n, "Va encriptada: no se puede revisar su contenido."))
            continue
        c = cadena(v)
        if not c["servidor"]:
            H.append(Hallazgo("ERROR", "Conexión", n, "La cadena no trae Server.", "Completar Server=INSTANCIA."))
            continue
        if not c["windows"] and not (c["usuario"] and c["tiene_clave"]):
            H.append(Hallazgo("ERROR", "Conexión", n, "La cadena no trae usuario y clave (ni seguridad integrada).",
                              "Completar User ID y Password."))
        if c["base"] and c["base"].lower() != "sat_catalogo":
            H.append(Hallazgo("AVISO", "Conexión", n, f"Initial Catalog es {c['base']} (lo normal es sat_catalogo)."))
        servidores[n] = (c["servidor"].lower(), c["usuario"].lower())
    if len(set(servidores.values())) > 1:
        H.append(Hallazgo("AVISO", "Conexión", "/".join(servidores), "Las cadenas no apuntan al mismo servidor / "
                          "usuario: " + ", ".join(f"{n}={s or '?'}@{u or 'windows'}"
                                                  for n, (s, u) in servidores.items()),
                          "Al cambiar de instancia hay que cambiarla en todas."))
    # ambiente
    amb = (val("AmbientePruebas") or "").lower()
    pref = val("PrefijoAmbiente")
    if amb == "true":
        H.append(Hallazgo("AVISO", "Ambiente", "AmbientePruebas", "Esta en true: trabaja contra servicios de PRUEBA.",
                          "Si es la salida en vivo / produccion, ponerla en false."))
    elif amb and amb != "false":
        H.append(Hallazgo("ERROR", "Ambiente", "AmbientePruebas", f"Valor raro: '{val('AmbientePruebas')}'.",
                          "Usar true o false."))
    if amb == "false" and pref is not None and pref.strip() == "":
        H.append(Hallazgo("AVISO", "Colas", "PrefijoAmbiente", "Produccion sin prefijo de colas.",
                          "Lo habitual en produccion es Prod_."))
    if amb == "true" and (pref or "").lower().startswith("prod"):
        H.append(Hallazgo("AVISO", "Colas", "PrefijoAmbiente", "Ambiente de pruebas con prefijo Prod_: las colas "
                          "se pueden cruzar con las de produccion."))
    # rabbit / redis
    for n in ("RabbitPort", "RedisPort", "TimeOutSQL"):
        v = val(n)
        if v is not None and not v.isdigit():
            H.append(Hallazgo("ERROR", "Colas" if "Rabbit" in n else "Cache", n, f"No es un numero: '{v}'."))
    rs = (val("RabbitServer") or "").lower()
    if (val("RabbitUser") or "").lower() == "guest" and rs and rs not in ("localhost", "127.0.0.1", "::1"):
        H.append(Hallazgo("ERROR", "Colas", "RabbitUser", f"guest no puede entrar a RabbitMQ desde otro equipo "
                          f"({val('RabbitServer')}): RabbitMQ solo lo deja por localhost.",
                          "Crear un usuario propio en RabbitMQ y ponerlo aquí."))
    elif (val("RabbitUser") or "").lower() == "guest":
        H.append(Hallazgo("INFO", "Colas", "RabbitUser", "Usa guest/guest (solo sirve con Rabbit en el mismo servidor)."))
    if val("MqService") is not None and val("MqService").lower() != "rabbit":
        H.append(Hallazgo("AVISO", "Colas", "MqService", f"MqService = {val('MqService')} (lo esperado es Rabbit)."))
    # colas de trabajo
    ct = val("ColasTrabajo")
    if ct is not None:
        lista = colas(ct)
        if not lista:
            H.append(Hallazgo("ERROR", "Colas", "ColasTrabajo", "Esta vacía: ServicioPendientes no atiende ninguna cola."))
        nombres = [c for c, _ in lista]
        for c in set(x for x in nombres if nombres.count(x) > 1):
            H.append(Hallazgo("AVISO", "Colas", "ColasTrabajo", f"La cola {c} esta repetida."))
        for c, h in lista:
            if h == 0:
                H.append(Hallazgo("AVISO", "Colas", "ColasTrabajo", f"La cola {c} tiene 0 hilos: no se procesa."))
        faltan = [c for c in COLAS_CONOCIDAS if c.lower() not in {x.lower() for x in nombres}]
        if faltan:
            H.append(Hallazgo("INFO", "Colas", "ColasTrabajo", "No atiende: " + ", ".join(faltan) +
                              " (puede ser normal segun la instalación)."))
    # URLs
    for n in ("UrlLogs", "ApiDominio", "ApiClientUrl", "ApiNominaUrl", "ApiUrl", "UrlNotificaciones"):
        v = val(n)
        if v and not _url_ok(v):
            H.append(Hallazgo("ERROR", "Servicios", n, f"No es una URL valida: '{v}'.", "Formato http://servidor:puerto/"))
    if val("UrlNotificaciones") and "localhost" in val("UrlNotificaciones").lower():
        H.append(Hallazgo("AVISO", "Servicios", "UrlNotificaciones", "Apunta a localhost: las notificaciones de "
                          "reporteria van al ApiClient del país (https://webapi-...).", "Confirmar con el cliente."))
    # credenciales del API
    if val("UsuarioAPI") is not None and val("ClaveAPI") is not None:
        H.append(Hallazgo("INFO", "Servicios", "UsuarioAPI", f"Usuario del API: {desofuscar(val('UsuarioAPI'))} "
                          "(la clave también esta; no se muestra)."))
    if not any(h.nivel in ("ERROR", "AVISO") for h in H):
        H.append(Hallazgo("OK", "Archivo", "-", "Sin problemas en las llaves revisadas."))
    orden = {"ERROR": 0, "AVISO": 1, "INFO": 2, "OK": 3}
    H.sort(key=lambda h: orden[h.nivel])
    return H, llaves


# ---- appsettings.json de las aplicaciones (paso 3 de la actualizacion)
APPS = ("ApiClientV5", "ApiV5", "BridgeV5", "ServicioPendientes", "SiteV5")
COMPARAR = ("UrlLogs", "RedisServer", "RedisPort", "RedisPassword", "RedisSSL", "TimeOutSQL")


def _json_flexible(texto):
    """appsettings.json como lo lee .NET: admite comentarios // y /* */ y comas finales (respetando los textos)."""
    out, i, n, en_texto = [], 0, len(texto), False
    while i < n:
        c = texto[i]
        if en_texto:
            out.append(c)
            if c == "\\":
                out.append(texto[i + 1:i + 2])
                i += 2
                continue
            if c == '"':
                en_texto = False
        elif c == '"':
            en_texto = True
            out.append(c)
        elif texto.startswith("//", i):
            j = texto.find("\n", i)
            i = n if j < 0 else j
            continue
        elif texto.startswith("/*", i):
            j = texto.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    limpio = re.sub(r",(\s*[}\]])", r"\1", "".join(out))             # comas finales
    return json.loads(limpio)


def _aplanar(d, out=None):
    out = {} if out is None else out
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(v, (dict, list)):
                _aplanar(v, out)
            else:
                out.setdefault(str(k).lower(), v)
    elif isinstance(d, list):
        for v in d:
            _aplanar(v, out)
    return out


def buscar_appsettings(carpeta):
    """{app: ruta de appsettings.json} buscando hasta 3 niveles dentro de 'carpeta'."""
    out = {}
    base_nivel = carpeta.rstrip("\\/").count(os.sep)
    for raiz, dirs, archivos in os.walk(carpeta):
        if raiz.count(os.sep) - base_nivel >= 3:
            dirs[:] = []
        for app in APPS:
            if app.lower() in raiz.lower().replace("\\", "/").split("/")[-1].lower() and "appsettings.json" in \
                    [a.lower() for a in archivos] and app not in out:
                nombre = next(a for a in archivos if a.lower() == "appsettings.json")
                out[app] = os.path.join(raiz, nombre)
    return out


def comparar_appsettings(llaves, rutas):
    """Diferencias entre el config y los appsettings.json en las llaves que deben coincidir."""
    H = []
    low = {k.lower(): v[0] for k, v in llaves.items()}
    for app, ruta in rutas.items():
        try:
            datos = _aplanar(_json_flexible(open(ruta, encoding="utf-8-sig").read()))
        except Exception as ex:
            H.append(Hallazgo("ERROR", "appsettings", app, f"No se pudo leer {ruta}: {ex}"))
            continue
        for k in COMPARAR:
            en_app, en_cfg = datos.get(k.lower()), low.get(k.lower())
            if en_app is None:
                continue
            a = str(en_app).strip().lower().rstrip("/")
            if en_cfg is None:
                H.append(Hallazgo("AVISO", "appsettings", f"{app}: {k}", f"Esta en el appsettings ({en_app if 'password' not in k.lower() else '***'}) "
                                  "pero no en el mySatcom.config.", "Pasarla al mySatcom.config (v5 centraliza ahí)."))
            elif a != str(en_cfg).strip().lower().rstrip("/"):
                mostrar = "***" if "password" in k.lower() else f"{en_app} vs config {en_cfg}"
                H.append(Hallazgo("AVISO", "appsettings", f"{app}: {k}", f"Distinto al config ({mostrar}).",
                                  "Dejar el mismo valor (compara con el appsettings de respaldo)."))
    if rutas and not H:
        H.append(Hallazgo("OK", "appsettings", ", ".join(rutas), "Coinciden con el config en " + ", ".join(COMPARAR) + "."))
    return H


# ---- puertos
def destinos(llaves):
    """[(nombre, host, puerto)] a probar segun el config."""
    low = {k.lower(): v[0] for k, v in llaves.items()}
    out = []
    if low.get("rabbitserver"):
        out.append(("RabbitMQ", low["rabbitserver"], int(low.get("rabbitport") or 5672) if str(low.get("rabbitport") or "5672").isdigit() else 5672))
    if low.get("redisserver"):
        out.append(("Redis", low["redisserver"], int(low.get("redisport") or 6379) if str(low.get("redisport") or "6379").isdigit() else 6379))
    for n in ("UrlLogs", "ApiDominio", "ApiClientUrl", "ApiNominaUrl", "ApiUrl"):
        v = low.get(n.lower())
        if v and _url_ok(v):
            h, p = _host_puerto(v)
            if (n, h, p) not in out and not any(x[1:] == (h, p) for x in out):
                out.append((n, h, p))
    return out


def probar_puerto(host, puerto, espera=2.0):
    t0 = datetime.now()
    try:
        with socket.create_connection((host, puerto), timeout=espera):
            return True, "abierto (%d ms)" % ((datetime.now() - t0).total_seconds() * 1000)
    except OSError as ex:
        return False, str(ex)[:80] or "cerrado"


def sondear_seq(url, espera=4):                                                              # nuevo v1.6
    """(nivel, detalle) del servidor de logs de UrlLogs: Seq contesta /api con JSON que trae Version."""
    base = (url or "").rstrip("/")
    cod, txt = _get(base + "/api", espera)
    if cod == 200 and txt.lstrip().startswith("{"):
        try:
            v = json.loads(txt).get("Version") or ""
        except ValueError:
            v = ""
        return "OK", "Seq %s responde en %s" % (v, base) if v else "Responde en %s (no se identificó como Seq)" % base
    if cod in (401, 403):
        return "OK", "Seq responde en %s (pide clave)" % base
    if cod:
        return "AVISO", "%s contesta HTTP %s en /api (¿es Seq?)" % (base, cod)
    return "ERROR", "No responde %s: %s" % (base, txt)


# ---- colas de RabbitMQ (nuevo v1.6): API de administracion (rabbitmq_management, puerto 15672)
COLAS_SIEMPRE = ("DtoFileTransfer", "DtoDetalleLog")      # las nombra el manual (SARA), ademas de ColasTrabajo
RABBIT_ADMIN = 15672
COLA_ACUMULADA = 200                                      # mensajes en espera desde los que se avisa


def _llave(llaves, n):
    v = (llaves or {}).get(n)
    return (v[0] if isinstance(v, (tuple, list)) else v) or ""


def colas_esperadas(llaves):
    """Nombres con el prefijo del ambiente: COLAS_SIEMPRE + las de ColasTrabajo, sin repetir."""
    pre = _llave(llaves, "PrefijoAmbiente")
    nombres = list(COLAS_SIEMPRE) + [c for c, _ in colas(_llave(llaves, "ColasTrabajo"))]
    return [pre + n if pre and not n.startswith(pre) else n for n in dict.fromkeys(nombres)]


def leer_colas_rabbit(llaves, espera=6):
    """[dict(name, messages, messages_ready, consumers, state)] del API de administracion de Rabbit.
    Usuario y clave del config (en memoria; se desofuscan si vienen ofuscadas). Lanza RuntimeError si no se puede."""
    host = _llave(llaves, "RabbitServer") or "localhost"
    usuario = desofuscar(_llave(llaves, "RabbitUser"))
    clave = desofuscar(_llave(llaves, "RabbitPassword"))
    if not usuario:
        raise RuntimeError("El config no trae RabbitUser.")
    url = "http://%s:%d/api/queues?columns=name,messages,messages_ready,consumers,state" % (host, RABBIT_ADMIN)
    pedido = urllib.request.Request(url, headers={"Authorization": "Basic " + base64.b64encode(
        ("%s:%s" % (usuario, clave)).encode("utf-8")).decode("ascii")})
    try:
        with urllib.request.urlopen(pedido, timeout=espera) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise RuntimeError("El API de Rabbit contestó HTTP %s (usuario %s: %s)" % (
            e.code, usuario, "clave incorrecta o sin la etiqueta monitoring" if e.code in (401, 403) else "revisar"))
    except (OSError, ValueError) as ex:
        raise RuntimeError("No responde el API de administración en %s:%d (%s)" % (host, RABBIT_ADMIN, str(ex)[:60]))


def revisar_colas(llaves, lista=None):
    """[Hallazgo] de las colas: faltantes, sin consumidor con mensajes y acumuladas. lista = resultado de Rabbit."""
    H = []
    if lista is None:
        try:
            lista = leer_colas_rabbit(llaves)
        except RuntimeError as ex:
            return [Hallazgo("INFO", "Colas", "RabbitMQ", str(ex),
                             "Activar rabbitmq_management o revisar en el servidor: rabbitmqctl list_queues name messages consumers")]
    pre = _llave(llaves, "PrefijoAmbiente")
    por_nombre = {q.get("name", ""): q for q in lista}
    for n in colas_esperadas(llaves):
        if n not in por_nombre:
            H.append(Hallazgo("AVISO", "Colas", n, "No existe en RabbitMQ",
                              "La crea ServicioPendientes al arrancar: revisar que esté corriendo y el PrefijoAmbiente"))
    for q in sorted(lista, key=lambda x: -(x.get("messages") or 0)):
        n = q.get("name", "")
        if pre and not n.startswith(pre):
            continue
        msj, cons = int(q.get("messages") or 0), int(q.get("consumers") or 0)
        det = "%d mensaje(s), %d consumidor(es)%s" % (msj, cons, "" if q.get("state", "running") == "running" else ", " + q["state"])
        if msj and not cons:
            H.append(Hallazgo("ERROR", "Colas", n, det, "Nadie la consume: iniciar ServicioPendientes / el servicio de esa cola"))
        elif msj >= COLA_ACUMULADA:
            H.append(Hallazgo("AVISO", "Colas", n, det, "Se está acumulando: revisar el LogError_ del servicio que la consume"))
        else:
            H.append(Hallazgo("OK", "Colas", n, det))
    if not pre:
        H.append(Hallazgo("INFO", "Colas", "PrefijoAmbiente", "El config no trae prefijo: se revisaron todas las colas", ""))
    return H


# ---- mismo chequeo en PowerShell (servidores sin Python)
def script_powershell(ruta_config=""):
    """Script corto (para transcribir o pegar) que revisa el config y los puertos en el servidor."""
    ruta = ruta_config.replace("'", "''")
    llaves = ",".join("'%s'" % n for n, _, exige, _ in LLAVES if exige in ("si", "flip"))
    return "\n".join([
        "# Diagnostico mySatcom.config (no muestra claves)",
        "$r='%s'" % ruta if ruta else
        "$r=@('C:\\MySatcom','D:\\MySatcom','C:\\SATCOM','D:\\SATCOM')|%{gci $_ -Filter mySatcom.config -Rec -EA 0}|select -f 1 -Exp FullName",
        "[xml]$x=gc $r -Raw; $k=@{}; $d=@()",
        "foreach($m in $x.myConfig.Keys.myKey){if($k.ContainsKey($m.Nombre)){$d+=$m.Nombre}; $k[$m.Nombre]=$m.Valor}",
        "\"Archivo: $r\"",
        "$f=@(%s)|?{!$k.ContainsKey($_)}; if($f){\"FALTAN: $($f -join ', ')\"}else{'Llaves: completas'}" % llaves,
        "if($d){\"REPETIDAS: $($d -join ', ')\"}",
        "\"AmbientePruebas=$($k.AmbientePruebas)  Prefijo=$($k.PrefijoAmbiente)\"",
        "'Transaccional','PivotConsulta','TransaccionalMySatcom'|%{if($k[$_]){\"$_ -> \"+(($k[$_] -split ';')|?{$_ -match '^(Server|Data Source|User ID)='}) -join ' '}}",
        "\"Colas: $($k.ColasTrabajo)\"",
        "$p=@(@('Rabbit',$k.RabbitServer,$k.RabbitPort),@('Redis',$k.RedisServer,$k.RedisPort))",
        "'UrlLogs','ApiDominio','ApiClientUrl'|%{if($k[$_]){$u=[uri]$k[$_];$p+=,@($_,$u.Host,$u.Port)}}",
        "foreach($q in $p){if($q[1]){$t=New-Object Net.Sockets.TcpClient;try{$ok=$t.ConnectAsync($q[1],[int]$q[2]).Wait(2000)}catch{$ok=$false};$t.Close();"
        "\"{0,-13}{1}:{2} {3}\" -f $q[0],$q[1],$q[2],$(if($ok){'OK'}else{'SIN RESPUESTA'})}}",
    ])


# ==========================================================================
# 2. API Satcom.Client
# ==========================================================================
RUTA_API = "/api/integraciones/Comprobante/"


class ClienteSatcom:
    """Consultas al API Satcom.Client con Basic auth. Las credenciales solo viven en memoria."""

    def __init__(self, base, usuario, clave, espera=60):
        self.base = (base or "").rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{usuario}:{clave}".encode("utf-8")).decode("ascii")
        self.espera = espera

    def _get(self, metodo, **params):
        url = self.base + RUTA_API + metodo + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": self.auth, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.espera) as r:
                cuerpo = r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            texto = e.read().decode("utf-8", errors="replace")[:400]
            if e.code == 401:
                raise RuntimeError("401: el API rechazo el usuario / clave.")
            raise RuntimeError(f"HTTP {e.code}: {texto or e.reason}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"No se pudo conectar con {self.base}: {e.reason}")
        try:
            return json.loads(cuerpo) if cuerpo.strip() else None
        except ValueError:
            raise RuntimeError("El API no devolvio JSON: " + cuerpo[:200])

    def por_ids(self, ids):
        r = self._get("ConsultarComprobantesSenderPorId", comprobantes=",".join(ids))
        return r if isinstance(r, list) else ([r] if r else [])

    def por_fechas(self, desde, hasta):
        r = self._get("ConsultaComprobanteFechas", fechaDesde=desde.strftime("%d/%m/%Y"),
                      fechaHasta=hasta.strftime("%d/%m/%Y")) or {}
        lista = _campo(r, "ComprobantesRecibidos") if isinstance(r, dict) else r
        return lista if isinstance(lista, list) else []

    def archivo(self, id_comprobante, pdf=False):
        return self._get("ConsultarPDFAutorizado" if pdf else "ConsultarArchivoAutorizado", IdComprobante=str(id_comprobante))


def _campo(d, nombre, defecto=None):
    """Lee una propiedad sin importar mayusculas (IdComprobante / idComprobante)."""
    if not isinstance(d, dict):
        return defecto
    for k, v in d.items():
        if k.lower() == nombre.lower():
            return v
    return defecto


def guardar_archivo(resp, carpeta, id_comprobante, pdf=False):
    """Decodifica el Base64 de 'Archivo' y lo guarda con el nombre de NombreArchivo. Si es ZIP, también lo
    descomprime. Devuelve (rutas, mensaje). Nunca guarda el JSON como .xml/.pdf."""
    datos = _campo(resp, "Archivo")
    if not datos:
        est, err = _campo(resp, "EstadoComprobante", ""), _campo(resp, "MensajeError", "")
        return [], f"Sin archivo (estado: {est or '?'}{' · ' + str(err) if err else ''})"
    try:
        crudo = base64.b64decode(datos)
    except (binascii.Error, ValueError):
        return [], "El campo Archivo no es Base64 valido"
    nombre = os.path.basename(str(_campo(resp, "NombreArchivo") or ""))
    if not nombre:
        nombre = f"{id_comprobante}." + ("pdf" if pdf else ("zip" if crudo[:2] == b"PK" else "xml"))
    nombre = re.sub(r'[<>:"/\\|?*]+', "_", nombre)
    os.makedirs(carpeta, exist_ok=True)
    ruta = os.path.join(carpeta, nombre)
    with open(ruta, "wb") as f:
        f.write(crudo)
    rutas = [ruta]
    if crudo[:2] == b"PK":                               # varios XML: vienen en un ZIP
        destino = os.path.join(carpeta, os.path.splitext(nombre)[0])
        try:
            with zipfile.ZipFile(io.BytesIO(crudo)) as z:
                for m in z.namelist():
                    if m.endswith("/") or ".." in m or m.startswith(("/", "\\")):
                        continue
                    z.extract(m, destino)
                    rutas.append(os.path.join(destino, m))
        except zipfile.BadZipFile:
            return rutas, "ZIP danado (se guardo tal cual)"
    if pdf and crudo[:4] != b"%PDF":
        return rutas, "Guardado, pero no parece un PDF valido"
    return rutas, "Guardado"


def powershell_consulta(base, ids):
    """Consulta por IdComprobante para correr en el servidor del cliente (pide la clave, no la escribe)."""
    lista = ",".join(re.sub(r"[^\w\-]", "", i) for i in ids)
    return "\n".join([
        "$c=Get-Credential -Message 'Usuario del API mySatcom'",
        "$h=@{Authorization='Basic '+[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($c.UserName+':'+$c.GetNetworkCredential().Password))}",
        f"$u='{(base or '').rstrip('/')}{RUTA_API}ConsultarComprobantesSenderPorId?comprobantes={lista}'",
        "Invoke-RestMethod $u -Headers $h|ft IdComprobante,Estatus,NumComprobante -Auto",
    ])


# ==========================================================================
# 3. Scripts SQL
# ==========================================================================
def separar(texto):
    return [x for x in re.split(r"[\s,;]+", texto or "") if x]


def sql_reproceso_fiscaldb(documentos, solo_error=True):
    """Pone en cola de reproceso (TF_ESTADO = -1) en fiscalDB.TRANSACCION_FE. Revisa antes, transaccion y conteo."""
    lit = ",".join("'%s'" % d.replace("'", "''") for d in documentos)
    filtro = " AND TF_ESTADO=1" if solo_error else ""
    return "\n".join([
        "USE fiscalDB;",
        "-- 1. Revisar (0 enviado, 1 error, -1 pendiente). OJO: 0 NO es autorizado: mirar TF_ESTADO_COMPROBANTE.",
        "--    Rechazado por el ente: corregir primero; en Costa Rica va con consecutivo NUEVO (Reemision CR), no con -1.",
        "SELECT TF_NUMERO_DOCUMENTO,TF_ESTADO,TF_ESTADO_COMPROBANTE,TF_NUMERO_REPROCESOS,TF_FECHA_ENVIO,TF_FECHA_RESPUESTA",
        f"FROM dbo.TRANSACCION_FE WHERE TF_NUMERO_DOCUMENTO IN ({lit});",
        "-- 2. Poner en cola (revisa el conteo antes del COMMIT)",
        "BEGIN TRAN;",
        f"UPDATE dbo.TRANSACCION_FE SET TF_ESTADO=-1 WHERE TF_NUMERO_DOCUMENTO IN ({lit}){filtro};",
        "SELECT @@ROWCOUNT AS filas;",
        "-- COMMIT;  -- si el numero de filas es el esperado",
        "-- ROLLBACK;",
    ])


SPS_LOG = ("spco_crear_actualizar_log_comprobante_xml", "splog_consultar_tramas_flip",
           "sphis_consulta_comprobantes_v5_bitacora")


def sql_ver_sp(base, sp):
    sp = re.sub(r"[^\w\.]", "", sp)
    base = re.sub(r"[^\w]", "", base)
    return "USE %s;\nEXEC sp_helptext '%s';" % (base, sp)


# ==========================================================================
# 4. Pulso del servidor (nuevo v1.1): triaje de servicios, IIS, puertos, eventos, LogError_ y disco
#    Un solo script PowerShell 5.1 (solo lectura, ASCII) que sirve igual para:
#      - correrlo aqui mismo cuando el .exe esta en el servidor (la herramienta lee su salida), y
#      - pegarlo en el servidor sin Python: la salida cabe en una captura.
#    Cada linea:  NIVEL| GRUPO   | ELEMENTO                      | DETALLE
# ==========================================================================
SERVICIOS_PULSO = r"satcom|mysatcom|envio|sender|integracion|pendientes|flip|ofis|rabbit|mssql|listener|fiscal"   # cambio v1.6
# nuevo v1.6: servicios que nombra el manual (SARA). (patron sobre Name o DisplayName, nivel si falta, para que sirve)
SERVICIOS_ESPERADOS = [("EnvioTramas", "AVISO", "envia los comprobantes al ente fiscal"),
                       ("Pendientes", "AVISO", "crea y consume las colas de Rabbit"),
                       ("Integracion", "AVISO", "Satcom.Api.Integracion"),
                       ("sender", "AVISO", "mysatcom.sender: correos"),
                       ("ListenerFTP", "INFO", "vigila C:\\MySatcom\\FTP (Opera / Micros por archivo)"),
                       ("FiscalService", "INFO", "AutoImpresionBridge (impresoras fiscales / Micros Bolivia)"),
                       ("FiscalXMLSender", "INFO", "Monitor de Simphony: reintenta los payloads no enviados")]


def script_pulso(raiz="", horas=24, solo_problemas=False):                                     # nuevo
    """PowerShell de solo lectura. raiz = carpeta de mySatcom (de ahi saca Temp\\<hoy>\\ErroresTXTLogsAPP)."""
    raiz = (raiz or r"C:\MySatcom").replace("'", "''")
    return "\n".join([
        "# Pulso del servidor mySatcom - solo lectura",
        "$R='%s';$H=%d;$S=$%s" % (raiz, int(horas), "true" if solo_problemas else "false"),
        "function L($n,$g,$i,$d){if(!($S -and $n -eq 'OK')){'{0,-5}| {1,-8}| {2,-30}| {3}' -f $n,$g,\"$i\".Substring(0,[Math]::Min(30,\"$i\".Length)),$d}}",
        "function C($t,$n){$t=\"$t\" -replace '\\s+',' ';$t.Substring(0,[Math]::Min($n,$t.Length))}",
        "$sv=Get-WmiObject Win32_Service -EA 0|?{$_.Name -match '%s' -and $_.Name -notmatch 'update'}" % SERVICIOS_PULSO,
        "foreach($s in $sv){L $(if($s.State -eq 'Running'){'OK'}elseif($s.StartMode -eq 'Disabled'){'INFO'}else{'ERROR'}) 'Servicio' $s.Name \"$($s.State) / $($s.StartMode)\"}",
        "if(!$sv){L 'AVISO' 'Servicio' '(ninguno)' 'No hay servicios de Satcom'}",
        "$all=Get-WmiObject Win32_Service -EA 0",                                        # nuevo v1.6
        "%s|%%{$e=$_ -split '\\|';if(!($all|?{$_.Name -match $e[0] -or $_.DisplayName -match $e[0]})){L $e[1] 'Servicio' $e[0] \"No instalado ($($e[2]))\"}}" % (
            "@(" + ",".join("'%s|%s|%s'" % (p, n, d.replace("'", "")) for p, n, d in SERVICIOS_ESPERADOS) + ")"),
        "$pt=@()",
        "if(Get-Module -List WebAdministration){Import-Module WebAdministration -EA 0",
        " foreach($w in Get-Website){$b=@($w.bindings.Collection|%{$_.bindingInformation});$pt+=$b|%{($_ -split ':')[1]}",
        "  $p=(Get-WebAppPoolState $w.applicationPool -EA 0).Value",
        "  L $(if($w.State -eq 'Started' -and $p -eq 'Started'){'OK'}else{'ERROR'}) 'IIS' $w.Name \"sitio $($w.State) / pool $($w.applicationPool) $p / $($b -join ' ')\"}",
        "}else{L 'INFO' 'IIS' 'WebAdministration' 'No esta instalado'}",
        "foreach($q in ($pt|?{$_}|select -u)){$c=Get-NetTCPConnection -LocalPort $q -State Listen -EA 0|select -f 1",
        " if(!$c){L 'ERROR' 'Puerto' $q 'Nadie escucha'}else{$o=(Get-Process -Id $c.OwningProcess -EA 0).ProcessName",
        "  L $(if($o -match '^(System|w3wp)$'){'OK'}else{'ERROR'}) 'Puerto' $q \"escucha $o (PID $($c.OwningProcess))\"}}",
        "foreach($q in ($pt|?{$_}|select -u)){try{$j=(Invoke-WebRequest \"http://localhost:$q/swagger/v1/swagger.json\" -UseBasicParsing -TimeoutSec 4).Content|ConvertFrom-Json;$f=@($j.paths.PSObject.Properties.Name|?{$_ -match 'flip/integracion'}|%{($_ -split '/')[-1]})",
        " L 'OK' 'Swagger' $q \"$($j.info.title) $($j.info.version)$(if($f){' - FLIP: '+($f -join ',')}else{' - sin FLIP'})\"}catch{}}",
        "$ev=@(Get-WinEvent -FilterHashtable @{LogName='Application';Level=1,2;StartTime=(Get-Date).AddHours(-$H)} -MaxEvents 300 -EA 0)",
        "if(!$ev){L 'OK' 'Eventos' 'Application' \"Sin errores en $H h\"}",
        "$ev|group ProviderName|sort Count -Desc|select -f 6|%{L $(if($_.Name -match 'ASP|NET|IIS|Satcom|MSSQL|Rabbit'){'ERROR'}else{'AVISO'}) 'Eventos' $_.Name \"$($_.Count) en $H h: $(C $_.Group[0].Message 70)\"}",
        "Get-WinEvent -FilterHashtable @{LogName='System';Id=7031,7034;StartTime=(Get-Date).AddHours(-$H)} -EA 0|group{$_.Properties[0].Value}|%{L 'ERROR' 'Caida' $_.Name \"se detuvo inesperadamente $($_.Count) vez/veces en $H h\"}",
        "$d=Join-Path $R ('Temp\\'+(Get-Date -f yyyyMMdd)+'\\ErroresTXTLogsAPP')",
        "if(Test-Path $d){gci $d -Filter 'LogError_*.txt'|%{$x=@(gc $_.FullName -Tail 400 -EA 0|?{$_ -match 'Exception|Error'})",
        " L $(if($x){'AVISO'}else{'OK'}) 'LogError' $_.BaseName \"$($x.Count) lin. con error; ultima: $(C ($x|select -l 1) 80)\"}}else{L 'INFO' 'LogError' 'hoy' \"No existe $d\"}",
        "Get-PSDrive -PSProvider FileSystem|?{$_.Free -ne $null -and ($_.Used+$_.Free) -gt 0}|%{$g=[math]::Round($_.Free/1GB,1);$c=[math]::Round(100*$_.Free/($_.Used+$_.Free))",
        " L $(if($g -lt 2 -or $c -lt 5){'ERROR'}elseif($g -lt 10 -or $c -lt 10){'AVISO'}else{'OK'}) 'Disco' \"$($_.Name):\" \"$g GB libres ($c%)\"}",
        "$f=gci $R -Filter mySatcom.config -Rec -Depth 2 -EA 0|select -f 1",
        "if($f){[xml]$x=gc $f.FullName -Raw;$a=($x.myConfig.Keys.myKey|?{$_.Nombre -eq 'AmbientePruebas'}).Valor",
        " L $(if($a -eq 'true'){'AVISO'}else{'OK'}) 'Config' 'AmbientePruebas' \"$a ($($f.FullName))\"}else{L 'AVISO' 'Config' 'mySatcom.config' \"No esta en $R\"}",
    ])


_LINEA_PULSO = re.compile(r"^\s*(OK|INFO|AVISO|ERROR)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*(.*)$")

# (patron sobre "grupo elemento detalle", que hacer). La primera que coincida manda.        # nuevo
REGLAS_PULSO = [
    (r"^Servicio .*(Stopped|Detenido)", "Iniciar el servicio (services.msc) y revisar su LogError_ del dia."),
    (r"^Caida ", "El servicio se cayo solo: revisar el LogError_ y el visor de eventos a esa hora."),
    (r"^Servicio .*No instalado", "Confirmar si esta instalacion lo usa; si si, instalarlo con el paquete de la version."),   # nuevo v1.6
    (r"^IIS .*sitio Stopped", "Iniciar el sitio en IIS Manager (o Start-Website)."),
    (r"^IIS .*pool .* Stopped", "Iniciar el grupo de aplicaciones (Start-WebAppPool); si se vuelve a detener, ver Eventos."),
    (r"^Puerto .*Nadie escucha", "El binding existe pero nadie escucha: sitio detenido o puerto bloqueado."),
    (r"^Puerto .*escucha (?!System|w3wp)", "Otro programa tiene el puerto del sitio: moverlo o cambiar el binding "
                                          "(caso Logitech G HUB en 9010)."),
    (r"IIS AspNetCore Module|500\.19|0x8007000d", "Falta o fallo el ASP.NET Core Hosting Bundle; activar stdoutLog del sitio."),
    (r"NullReference.*ObtenerRequerimiento", "El usuario de servicios no es del emisor que factura (login&NEMONICO)."),
    (r"SqlException|Login failed|error: 40|error: 26", "Conexion a SQL Server: revisar la cadena del config, el usuario y la instancia."),
    (r"BrokerUnreachable|RabbitMQ|AMQP", "RabbitMQ caido o credenciales de Rabbit del config."),
    (r"\b401\b|Unauthorized|no autorizado", "Credenciales del API (UsuarioAPI / ClaveAPI) o usuario de servicios."),
    (r"Timeout|tiempo de espera", "Tiempos de espera: revisar TimeOutSQL, bloqueos en SQL o el ente fiscal."),
    (r"^Eventos .*\.NET Runtime", "Excepcion no controlada en un servicio: el detalle esta en su LogError_."),
    (r"^Disco ", "Liberar espacio (Temp, logs viejos, respaldos) antes de que dejen de escribir los servicios."),
    (r"^Config AmbientePruebas true", "El config apunta a pruebas: confirmar que no es un servidor de produccion."),
]


def interpretar_pulso(texto):                                                               # nuevo
    """Salida del script -> [Hallazgo] (grupo, elemento, detalle, que hacer). Ignora lo que no es una linea del pulso."""
    out = []
    for linea in (texto or "").splitlines():
        m = _LINEA_PULSO.match(linea)
        if not m:
            continue
        nivel, grupo, item, det = (x.strip() for x in m.groups())
        hacer = ""
        if nivel in ("AVISO", "ERROR"):
            clave = "%s %s %s" % (grupo, item, det)
            hacer = next((h for p, h in REGLAS_PULSO if re.search(p, clave, re.I)), "")
        out.append(Hallazgo(nivel, grupo, item, det, hacer))
    orden = {"ERROR": 0, "AVISO": 1, "INFO": 2, "OK": 3}
    return sorted(out, key=lambda h: orden.get(h.nivel, 9))


def correr_pulso(raiz="", horas=24, espera=90):                                               # nuevo
    """Corre el script aqui mismo (el .exe esta en el servidor). Devuelve (texto, [Hallazgo])."""
    if os.name != "nt":
        raise RuntimeError("El pulso se corre en Windows (en el servidor). Aqui solo se puede generar el script.")
    import subprocess
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script_pulso(raiz, horas)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=espera,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    texto = (r.stdout or "") + (("\n" + r.stderr) if r.stderr.strip() else "")
    return texto, interpretar_pulso(r.stdout)


# ==========================================================================
# APIs (nuevo v1.4): en que puerto esta cada API y cual es la de FLIP (Swagger)
# ==========================================================================
PUERTOS_API = (9010, 9011, 9020, 9040, 9041, 442, 444)  # los de siempre en mySatcom (+ HTTPS) y el mock del lab
# Sitios estandar de mySatcom en IIS (nuevo v1.5): puerto -> (sitio, carpeta, pool, para que)
SITIOS_IIS = {9010: ("API", r"C:\MySatcom\ApiV5", "PoolAPI", "núcleo interno (no recibe FLIP)"),
              444: ("API (HTTPS)", r"C:\MySatcom\ApiV5", "PoolAPI", "núcleo interno (no recibe FLIP)"),
              9040: ("APICLIENT", r"C:\MySatcom\ApiClientV5", "PoolApiClient", "integraciones ERP/POS y FLIP, Swagger"),
              442: ("APICLIENT (HTTPS)", r"C:\MySatcom\ApiClientV5", "PoolApiClient", "integraciones ERP/POS y FLIP, Swagger"),
              9020: ("SITE", r"C:\MySatcom\SiteV5", "", "portal web")}
URLS_API = ("ApiClientUrl", "ApiDominio", "ApiUrl", "ApiNominaUrl", "UrlNotificaciones")
RUTA_FLIP = "/api/flip/integracion/procesar"


def _get(url, espera=4):
    """(codigo HTTP, texto) sin lanzar por 4xx/5xx; (0, error) si no responde."""
    import ssl
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=espera,
                                    context=ssl._create_unverified_context()) as r:
            return r.status, r.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as ex:
        return 0, str(ex)[:80]


def ofuscar(v):                                                                            # nuevo v1.8
    """Inverso de desofuscar (ClsString.OfuscarCadena). Si ya viene ofuscado se deja igual."""
    return SC.ofuscar((v or "").strip())                                                   # cambio v1.8.4: núcleo común


RUTA_CONSULTA_FLIP = "/api/flip/integracion/consultaTramasFiltro"


def probar_login_flip(base, usuario_api, clave_api, espera=8):                              # nuevo v1.8
    """GET de solo lectura a consultaTramasFiltro con el Basic que usa FLIP (usuario y clave OFUSCADOS,
    como en el config: en claro el API responde 401 sin mirar la BD). Devuelve (nivel, detalle, que_hacer)."""
    import ssl
    usr = desofuscar(usuario_api)
    tok = base64.b64encode(("%s:%s" % (ofuscar(usuario_api), ofuscar(clave_api))).encode("utf-8")).decode("ascii")
    url = "%s%s?codigo_hotel=DIAGNOSTICO&fecha_emision=%s" % (base.rstrip("/"), RUTA_CONSULTA_FLIP,   # cambio v1.8.1
                                                              datetime.now().strftime("%Y-%m-%d"))
    req = urllib.request.Request(url, headers={"Authorization": "Basic " + tok, "Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=espera, context=ssl._create_unverified_context()) as r:
            cod = r.status
    except urllib.error.HTTPError as e:
        cod = e.code
    except Exception as ex:
        return "AVISO", "No respondió: %s" % str(ex)[:80], "Revisar el sitio de FLIP en IIS"
    if cod in (200, 400):                                # cambio v1.8.1: 400 = pasó el login y se quejó de los filtros
        return "OK", "El API acepta el usuario %s (HTTP %d)" % (usr, cod), ""
    if cod in (401, 403):
        return ("ERROR", "El API rechaza el usuario %s (HTTP %d): FLIP y el Reprocesador no van a poder enviar" % (usr, cod),
                "El usuario debe existir en se_usuario con us_tipo_usuario = 5 (Servicios) y us_estado = 0, su clave "
                "guardada igual a ClaveAPI, y el NEMONICO de un emisor activo. Ver el paso «Usuario del API». "
                "Tras corregir: redis-cli flushall (o Refrescar Caché) e iisreset.")
    if cod == 404:
        return "AVISO", "La ruta de consulta no existe en esta versión (HTTP 404): no se pudo probar el login", ""
    return "AVISO", "Respuesta HTTP %d al probar el login" % cod, ""


def puertos_iis():
    """Puertos de los bindings de IIS de este equipo (vacio fuera de Windows o sin WebAdministration)."""
    if os.name != "nt":
        return []
    import subprocess
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "Import-Module WebAdministration -EA 0; Get-WebBinding | %{ $_.protocol + '|' + $_.bindingInformation }"],
                           capture_output=True, text=True, timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for l in (r.stdout or "").splitlines():
        m = re.match(r"(https?)\|[^:]*:(\d+):", l.strip())
        if m:
            out.append((m.group(1), int(m.group(2))))
    return out


def candidatos_api(llaves=None):
    """[(esquema, host, puerto, origen)] sin repetir: URLs del config, bindings de IIS y los puertos de siempre."""
    vistos, out = set(), []

    def poner(esq, host, puerto, origen):
        h = host.lower()
        k = ("localhost" if h in ("127.0.0.1", "::1", ".", socket.gethostname().lower()) else h, int(puerto))
        if k not in vistos:
            vistos.add(k)
            out.append((esq, host, int(puerto), origen))
    for n in URLS_API:
        v = ((llaves or {}).get(n) or ("",))[0]
        m = re.match(r"^\s*(https?)://([^/:\s]+)(?::(\d+))?", v or "", re.I)
        if m:
            poner(m.group(1).lower(), m.group(2), m.group(3) or (443 if m.group(1).lower() == "https" else 80), n)
    for esq, p in puertos_iis():
        poner(esq, "localhost", p, "IIS")
    for p in PUERTOS_API:
        poner("https" if p in (442, 444) else "http", "localhost", p, "de siempre")
    return out


def sondear_api(esq, host, puerto, espera=4):
    """dict(puerto, host, abierto, swagger, titulo, version, flip=[rutas], tipo, detalle)."""
    base = "%s://%s:%d" % (esq, host, puerto)
    d = dict(esquema=esq, host=host, puerto=puerto, base=base, abierto=False, swagger=False, titulo="", version="",
             flip=[], tipo="", detalle="")
    try:
        socket.create_connection((host, puerto), timeout=1.5).close()
        d["abierto"] = True
    except OSError:
        d["detalle"] = "cerrado"
        return d
    cod, txt = _get(base + "/swagger/v1/swagger.json", espera)
    if cod == 200 and txt.lstrip().startswith("{"):
        try:
            js = json.loads(txt)
            d.update(swagger=True, titulo=str((js.get("info") or {}).get("title", "")),
                     version=str((js.get("info") or {}).get("version", "")))
            rutas = list((js.get("paths") or {}).keys())
            d["flip"] = [r.rsplit("/", 1)[-1] for r in rutas if "/flip/integracion" in r.lower()]
            d["rutas"] = len(rutas)
        except ValueError:
            pass
    if not d["flip"]:                                    # sin Swagger (o apagado): se prueba la ruta de FLIP
        cod, _ = _get(base + RUTA_FLIP, espera)
        if cod == 405:                                   # existe y solo acepta POST
            d["flip"] = ["procesar"]
    if d["flip"]:
        d["tipo"] = "FLIP (ApiClientV5)"
    elif d["swagger"]:
        d["tipo"] = "API sin rutas de FLIP"
    else:
        d["tipo"] = "abierto, sin Swagger"
    return d


def mapa_apis(llaves=None, espera=4):
    return [dict(sondear_api(e, h, p, espera), origen=o) for e, h, p, o in candidatos_api(llaves)]


# ==========================================================================
# 0. Chequeo integral (nuevo v1.2): una sola conexion (mySatcom.config + BD) y todos los chequeos con ella
# ==========================================================================
PASOS = OrderedDict([("config", "mySatcom.config"), ("puertos", "Puertos del config"), ("apis", "APIs (Swagger)"),
                     ("colas", "Colas RabbitMQ"), ("pulso", "Servidor (este equipo)"),   # cambio v1.6: colas
                     ("bd", "Base de datos"), ("usuario_api", "Usuario del API"),   # nuevo v1.8
                     ("consecutivos", "Consecutivos"), ("rechazos", "Rechazos BD"),
                     ("buckets", "Buckets (log_tramas_flip)")])
BASES_SATCOM = ("sat_catalogo", "sat_comprobante", "sat_logging", "sat_seguridad")
HACER_CONSEC = {"NUMERO REPETIDO": "Revisar en mySatcom cuál quedó autorizado: posible factura duplicada.",
                "FOLIO DOBLE": "El folio se facturó con dos números: anular la sobrante con su nota de crédito.",
                "SOBRE EL SIGUIENTE": "Subir ed_num_siguiente por encima del mayor emitido (con copia antes) o la próxima choca.",
                "FUERA DE RANGO": "Usar la resolución vigente del punto (sc_emision_documento).",
                "HUECO": "Números consumidos sin comprobante (procesar de más u otro canal): justificar o reutilizar.",
                "POR REPROCESAR": "Conciliador > «Guardar lista para el lote» > Extractor RX > Reproceso en lote.",
                "SIN NUMERO": "Falló antes de numerar (SP del emisor): revisar con el Extractor RX / Doctor.",
                "PENDIENTE": "Revisar EnvioTramas / Servicio Pendientes y la cola.",
                "NO LLEGO A FLIP": "Revisar la interfaz OPERA -> OFIS (no llegó a log_tramas_flip)."}


SQL_BLOQUEOS = """
SELECT s.session_id, ISNULL(s.program_name, ''), ISNULL(s.host_name, ''), ISNULL(s.login_name, ''), s.status,
       DATEDIFF(SECOND, MIN(at.transaction_begin_time), GETDATE()),
       (SELECT COUNT(*) FROM sys.dm_exec_requests r WHERE r.blocking_session_id = s.session_id),
       ISNULL(STUFF((SELECT DISTINCT ', ' + DB_NAME(dt.database_id) FROM sys.dm_tran_database_transactions dt
                     JOIN sys.dm_tran_session_transactions st2 ON st2.transaction_id = dt.transaction_id
                     WHERE st2.session_id = s.session_id AND dt.database_id > 4 FOR XML PATH('')), 1, 2, ''), '')
FROM sys.dm_tran_session_transactions st
JOIN sys.dm_tran_active_transactions at ON at.transaction_id = st.transaction_id
JOIN sys.dm_exec_sessions s ON s.session_id = st.session_id
WHERE s.session_id <> @@SPID AND s.is_user_process = 1
GROUP BY s.session_id, s.program_name, s.host_name, s.login_name, s.status
HAVING DATEDIFF(SECOND, MIN(at.transaction_begin_time), GETDATE()) > 60
    OR (SELECT COUNT(*) FROM sys.dm_exec_requests r WHERE r.blocking_session_id = s.session_id) > 0
ORDER BY 7 DESC, 6 DESC"""                                                                  # nuevo v1.8


def _duracion(seg):
    seg = int(seg or 0)
    return "%d s" % seg if seg < 120 else ("%d min" % (seg // 60) if seg < 7200 else "%.1f h" % (seg / 3600.0))


def _col(cols, *preferidas, contiene=None, excluir=()):
    """Primera columna que coincide (sin importar mayúsculas); si no, la primera que contiene el texto."""
    bajas = {c.lower(): c for c in cols}
    for p in preferidas:
        if p in bajas:
            return bajas[p]
    if contiene:
        for c in cols:
            cl = c.lower()
            if contiene in cl and not any(e in cl for e in excluir):
                return c
    return None


def revisar_usuario_api(consultar, usuario_api, clave_api):                                 # nuevo v1.8
    """Valida en la BD el usuario de Servicios del config, como lo hace FLIP (LogicaUsuarios.ValidarCredencialesBasicAuth,
    6.5.3): existe, us_tipo_usuario = 5, us_estado = 0, clave guardada = ClaveAPI ofuscada, y emisor del NEMONICO.
    'consultar(base, sql, params)' -> (cols, filas). Las columnas se detectan: no se fijan nombres."""
    H, grupo = [], "Usuario API"
    plano = desofuscar(usuario_api)
    if "&" not in plano:
        H.append(Hallazgo("ERROR", grupo, "formato", "UsuarioAPI es «%s»: falta el &NEMONICO" % plano,
                          "Formato usuario&NEMONICO del emisor, p. ej. serviciossat2&SCOL, ofuscado"))
        return H
    usuario, nemonico = [x.strip() for x in plano.split("&", 1)]
    if desofuscar(usuario_api) == usuario_api.strip():
        H.append(Hallazgo("AVISO", grupo, "UsuarioAPI en claro", "UsuarioAPI no está ofuscado en el config",
                          "FLIP lo espera ofuscado (como ClaveAPI); en claro da 401"))
    bd_u, tablas = "", []
    for bd_u in ("sat_seguridad", "sat_catalogo"):       # cambio v1.8.1: en 6.5.3 se_usuario vive en sat_seguridad
        try:
            _, tablas = consultar(bd_u, "SELECT TABLE_SCHEMA + '.' + TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                                        "WHERE TABLE_NAME IN ('se_usuario', 'sc_usuario') ORDER BY TABLE_NAME DESC")
        except Exception:
            tablas = []
        if tablas:
            break
    if not tablas:
        H.append(Hallazgo("INFO", grupo, "tabla", "No se encontró se_usuario en sat_seguridad ni sat_catalogo: no se pudo validar", ""))
        return H
    tabla = tablas[0][0]
    esq, nom = tabla.split(".", 1)
    _, cs = consultar(bd_u, "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = ? "
                                      "AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION", (esq, nom))
    cols = [c[0] for c in cs]
    c_login = _col(cols, "us_usuario", "us_login", "us_nombre_usuario", "us_nick", contiene="usuario",
                   excluir=("tipo", "id_", "_id", "fecha", "creacion", "modific"))
    c_tipo = _col(cols, "us_tipo_usuario", contiene="tipo")
    c_estado = _col(cols, "us_estado", contiene="estado")
    c_clave = _col(cols, "us_clave", "us_password", "us_contrasena", contiene="clave")
    if not c_login:
        H.append(Hallazgo("INFO", grupo, "columnas", "No se reconoció la columna del login en %s (%s)" % (tabla, ", ".join(cols[:12])), ""))
        return H
    q = lambda c: "[%s]" % c
    sel = ", ".join("CAST(%s AS nvarchar(50))" % q(c) if c else "NULL" for c in (c_tipo, c_estado))
    cmp_clave = ("CASE WHEN %s = ? THEN 1 ELSE 0 END" % q(c_clave)) if c_clave else "NULL"
    params = ((clave_api.strip(),) if c_clave else ()) + (usuario,)
    _, filas = consultar(bd_u, "SELECT %s, %s FROM %s WITH (NOLOCK) WHERE %s = ?" % (
        sel, cmp_clave, "%s.%s" % (q(esq), q(nom)), q(c_login)), params)
    if not filas:
        H.append(Hallazgo("ERROR", grupo, usuario, "No existe en %s.%s: el API responde 401" % (bd_u, tabla),
                          "Crear el usuario de Servicios (tipo 5, estado 0) con la misma clave que ClaveAPI, o poner en el "
                          "config uno que exista. Luego Refrescar Caché / redis-cli flushall"))
        return H
    tipo, estado, clave_ok = filas[0]
    if len(filas) > 1:
        H.append(Hallazgo("AVISO", grupo, usuario, "Hay %d usuarios con ese login" % len(filas), "Dejar uno solo"))
    if c_tipo:
        ok = str(tipo).strip() == "5"
        H.append(Hallazgo("OK" if ok else "ERROR", grupo, "%s · tipo" % usuario,
                          "%s = %s%s" % (c_tipo, tipo, "" if ok else " (debe ser 5 = Servicios; Root/otros no sirven para el API)"),
                          "" if ok else "UPDATE con respaldo antes: tipo 5 (Servicios), o usar un usuario de Servicios"))
    if c_estado:
        ok = str(estado).strip() == "0"
        H.append(Hallazgo("OK" if ok else "ERROR", grupo, "%s · estado" % usuario,
                          "%s = %s%s" % (c_estado, estado, "" if ok else " (FLIP exige 0)"),
                          "" if ok else "Activar el usuario (estado 0) o usar otro"))
    if c_clave:
        ok = str(clave_ok) == "1"
        H.append(Hallazgo("OK" if ok else "ERROR", grupo, "%s · clave" % usuario,
                          "la clave guardada %s a ClaveAPI del config" % ("es igual" if ok else "NO es igual"),
                          "" if ok else "La clave del usuario debe ser exactamente el valor ofuscado de ClaveAPI"))
    # emisor del NEMONICO: el API procesa todas las tramas con ESE emisor
    _, ems = consultar("sat_catalogo", "SELECT TOP 1 TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                                       "WHERE COLUMN_NAME LIKE '%nemonico%' AND TABLE_NAME LIKE '%emisor%' "
                                       "AND TABLE_NAME NOT LIKE '%temp%' AND TABLE_NAME NOT LIKE 'zz[_]%' "   # cambio v1.8.1
                                       "ORDER BY CASE WHEN TABLE_NAME = 'sc_emisor' THEN 0 ELSE 1 END, TABLE_NAME")
    if ems:
        e_esq, e_tab, e_col = ems[0]
        _, cse = consultar("sat_catalogo", "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = ? "
                                           "AND TABLE_NAME = ?", (e_esq, e_tab))
        ce = [c[0] for c in cse]
        e_estado = _col(ce, "em_estado", contiene="estado")
        e_nombre = _col(ce, "em_nombre_comercial", "em_razon_social", "em_nombre", contiene="nombre")
        _, fe = consultar("sat_catalogo", "SELECT %s, %s FROM %s.%s WITH (NOLOCK) WHERE %s = ?" % (
            "CAST(%s AS nvarchar(20))" % q(e_estado) if e_estado else "NULL",
            "CAST(%s AS nvarchar(120))" % q(e_nombre) if e_nombre else "NULL", q(e_esq), q(e_tab), q(e_col)), (nemonico,))
        if not fe:
            H.append(Hallazgo("ERROR", grupo, "emisor %s" % nemonico, "No hay emisor con %s = %s" % (e_col, nemonico),
                              "Corregir el NEMONICO de UsuarioAPI"))
        else:
            H.append(Hallazgo("INFO", grupo, "emisor %s" % nemonico,
                              "%s%s. El API procesa TODAS las tramas con este emisor: las de otro emisor salen con HTTP 200 y "
                              "número fiscal «--»" % (fe[0][1] or nemonico, " · %s = %s" % (e_estado, fe[0][0]) if e_estado else ""),
                              "Para reprocesar tramas de otro emisor, usar un usuario de Servicios de ese emisor"))
    return H


def txt_dias(dias):                                      # nuevo v1.5
    return "%d días" % dias if dias else "todo el historial"


def conexion_de_config(ruta_cfg):                                                           # nuevo
    """(dict de conexion con la clave en memoria, aviso). Toma la primera cadena sin encriptar del config."""
    entradas = leer_config(ruta_cfg)
    llaves = OrderedDict()
    for e in entradas:
        llaves.setdefault(e[0], (e[1], e[2]))
    for n in CONEXIONES:
        if n in llaves and llaves[n][0]:
            if llaves[n][1]:
                return None, "La cadena %s está encriptada: escribe servidor, usuario y clave." % n
            p = {}
            for parte in llaves[n][0].split(";"):
                if "=" in parte:
                    a, b = parte.split("=", 1)
                    p[a.strip().lower()] = b.strip()
            sec = (p.get("integrated security") or p.get("trusted_connection") or "").lower()
            return dict(servidor=p.get("server") or p.get("data source") or "", usuario=p.get("user id") or p.get("uid") or "",
                        clave=p.get("password") or p.get("pwd") or "", win_auth=sec in ("true", "yes", "sspi")), \
                "Conexión tomada de %s (%s)" % (os.path.basename(ruta_cfg), n)
    return None, "El config no trae una cadena de conexión."


def chequeo_integral(ruta_cfg, conn=None, pasos=None, dias=7, raiz_satcom="", aviso=None):   # nuevo
    """Corre los pasos elegidos y devuelve dict(hallazgos=[Hallazgo], extra={...}). Cada paso falla solo:
    si uno no se puede, queda como ERROR y siguen los demas. 'aviso(texto)' informa el avance."""
    pasos = list(pasos or PASOS)
    aviso = aviso or (lambda _t: None)
    H, extra = [], {}

    def paso(clave, fn):
        if clave not in pasos:
            return
        aviso("Revisando %s..." % PASOS[clave])
        try:
            fn()
        except (Exception, SystemExit) as ex:            # un paso caido no tumba el chequeo (SystemExit: falta una libreria)
            H.append(Hallazgo("ERROR", PASOS[clave], "no se pudo revisar", str(ex)[:200], ""))

    llaves = OrderedDict()

    def p_config():
        h, ll = revisar_config(leer_config(ruta_cfg), True)
        llaves.update(ll)
        if raiz_satcom and os.path.isdir(raiz_satcom):
            rutas = buscar_appsettings(raiz_satcom)
            if rutas:
                h += comparar_appsettings(ll, rutas)
        for x in h:
            x.grupo = "Config · " + x.grupo
        H.extend(h or [Hallazgo("OK", "Config", os.path.basename(ruta_cfg), "sin observaciones")])

    def p_puertos():
        if not llaves:
            llaves.update(revisar_config(leer_config(ruta_cfg), True)[1])
        for n, h, p in destinos(llaves):
            ok, txt = probar_puerto(h, p)
            H.append(Hallazgo("OK" if ok else "ERROR", "Puertos", "%s %s:%s" % (n, h, p), txt,
                              "" if ok else "Revisar que el servicio esté arriba y el firewall"))
        if _url_ok(_llave(llaves, "UrlLogs")):           # nuevo v1.6: que lo que escucha sea Seq
            nivel, det = sondear_seq(_llave(llaves, "UrlLogs"))
            H.append(Hallazgo(nivel, "Puertos", "Seq (UrlLogs)", det,
                              "" if nivel == "OK" else "Revisar el servicio Seq y UrlLogs; sin Seq los servicios no dejan log central"))

    def p_colas():                                       # nuevo v1.6
        if not llaves:
            llaves.update(revisar_config(leer_config(ruta_cfg), True)[1])
        H.extend(revisar_colas(llaves))

    def p_apis():                                        # nuevo v1.4
        if not llaves:
            llaves.update(revisar_config(leer_config(ruta_cfg), True)[1])
        apis = [a for a in mapa_apis(llaves) if a["abierto"]]
        extra["apis"] = apis
        flip = [a for a in apis if a["flip"]]
        for a in apis:
            det = ("Swagger «%s» %s · " % (a["titulo"], a["version"]) if a["swagger"] else "") + a["tipo"]
            std = SITIOS_IIS.get(a["puerto"])                # nuevo v1.5: lo que debería haber en ese puerto
            if std:
                det += " · estándar: sitio %s, pool %s (%s)" % (std[0], std[2] or "-", std[3])
                if a["flip"] and std[0].startswith("API") and not std[0].startswith("APICLIENT"):
                    det += " · OJO: aquí responde FLIP y por estándar es el núcleo"
            if a["flip"]:
                det += ": " + ", ".join(dict.fromkeys(a["flip"]))
            H.append(Hallazgo("OK" if a["flip"] or a["swagger"] else "INFO", "APIs", "%s:%d (%s)" % (a["host"], a["puerto"], a["origen"]),
                              det, ("URL de envío del Reprocesador: %s%s" % (a["base"], RUTA_FLIP)) if a["flip"] else ""))
        cfg_url = (llaves.get("ApiClientUrl") or ("",))[0]
        api_url = (llaves.get("ApiUrl") or llaves.get("ApiDominio") or ("",))[0]
        if api_url and any(":%d" % a["puerto"] in api_url for a in flip) and cfg_url and api_url != cfg_url:
            H.append(Hallazgo("INFO", "APIs", "ApiUrl / ApiDominio", "Apunta al mismo puerto que FLIP (%s)" % api_url,
                              "Según el manual ApiV5 (núcleo) va en 9010/444 y ApiClientV5 (FLIP) en 9040/442, pero en producción "   # cambio v1.6
                              "se ha visto FLIP en 9010: manda el puerto donde responde FLIP en este servidor"))
        u_api, c_api = (llaves.get("UsuarioAPI") or ("",))[0], (llaves.get("ClaveAPI") or ("",))[0]
        locales = ("localhost", "127.0.0.1", "::1", socket.gethostname().lower())
        for a in [x for x in flip if x["host"].lower() in locales][:2]:   # nuevo v1.8 / v1.8.1: el login solo en este equipo
            if not (u_api and c_api):
                H.append(Hallazgo("AVISO", "APIs", "login FLIP", "El config no trae UsuarioAPI / ClaveAPI: no se puede probar el login",
                                  "Poner el usuario de Servicios (usuario&NEMONICO) ofuscado en UsuarioAPI y su clave en ClaveAPI"))
                break
            nivel, det, hacer = probar_login_flip(a["base"], u_api, c_api)
            H.append(Hallazgo(nivel, "APIs", "login FLIP :%d" % a["puerto"], det, hacer))
        for a in [x for x in flip if x["host"].lower() not in locales][:3]:
            H.append(Hallazgo("INFO", "APIs", "login FLIP %s" % a["host"], "No se prueba el login fuera de este equipo "
                              "(no se mandan las credenciales del config a otro servidor)", ""))
        if not flip:
            H.append(Hallazgo("AVISO", "APIs", "FLIP", "Ningún puerto responde la ruta %s" % RUTA_FLIP,
                              "Revisar el sitio ApiClientV5 en IIS (Get-WebBinding) y su pool"))
        elif cfg_url and not any(":%d" % a["puerto"] in cfg_url for a in flip):
            H.append(Hallazgo("AVISO", "APIs", "ApiClientUrl", "El config apunta a %s pero FLIP responde en %s" % (
                cfg_url, ", ".join(str(a["puerto"]) for a in flip)), "Corregir ApiClientUrl en el mySatcom.config"))

    def p_pulso():
        if os.name != "nt":
            H.append(Hallazgo("INFO", "Servidor", "pulso", "Solo corre en Windows (en el servidor)", ""))
            return
        _, hp = correr_pulso(os.path.dirname(ruta_cfg))
        for x in hp:
            if not (x.grupo == "Config" and x.llave == "AmbientePruebas"):   # ya lo revisa el paso del config
                x.grupo = "Servidor · " + x.grupo
                H.append(x)

    def con():
        if not conn:
            raise RuntimeError("Sin conexión a la BD (el config no la trae o está encriptada).")
        return conn

    def p_bd():
        con()
        import conciliador as CN
        RP = CN._rp()
        _, r = RP.consultar(con(), "master", "SELECT @@SERVERNAME, CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(40)), "
                                             "SUSER_SNAME()")
        H.append(Hallazgo("OK", "BD", "conexión", "%s · SQL %s · usuario %s" % tuple(r[0]), ""))
        _, bases = RP.consultar(con(), "master", "SELECT name, compatibility_level, state_desc FROM sys.databases")
        info = {b[0].lower(): b for b in bases}
        for b in BASES_SATCOM:
            x = info.get(b)
            if not x:
                H.append(Hallazgo("ERROR" if b != "sat_seguridad" else "AVISO", "BD", b, "no existe o no hay permiso", ""))
            elif x[2] != "ONLINE":
                H.append(Hallazgo("ERROR", "BD", b, "estado %s" % x[2], "Ponerla ONLINE"))
            elif b == "sat_logging" and int(x[1] or 0) < 130:
                H.append(Hallazgo("AVISO", "BD", b, "compatibilidad %s" % x[1],
                                  "Con menos de 130 no corren DECOMPRESS/OPENJSON del T-SQL de tramas y buckets"))
            else:
                H.append(Hallazgo("OK", "BD", b, "ONLINE · compatibilidad %s" % x[1], ""))
        bloqueos_sql(RP)                                 # nuevo v1.8
        firmas_emisor()                                  # nuevo 02/12/2026

    def firmas_emisor():                                 # nuevo 02/12/2026: antes de que deje de firmar
        try:
            import pendientes as PN
            avisos = PN.avisos_firma(PN.leer_firmas(con()))
        except Exception as ex:
            H.append(Hallazgo("INFO", "BD", "firma electrónica", "no se pudo revisar: %s" % str(ex)[:90], ""))
            return
        if not avisos:
            H.append(Hallazgo("INFO", "BD", "firma electrónica", "no encontré sc_firma_emisor con fecha de vencimiento "
                              "(expiración o vigencia)",                        # cambio 03/12/2026 1.8.5
                              "Revisar la vigencia del .p12 en la web de mySatcom"))
        for nivel, emisor, texto in avisos:
            H.append(Hallazgo({"VENCIDA": "ERROR", "POR VENCER": "AVISO"}.get(nivel, "OK"), "BD",
                              "firma emisor %s" % emisor, texto,
                              "" if nivel == "OK" else "Pedir al cliente la firma renovada (.p12 y clave) y cargarla en "
                                                       "mySatcom antes de que venza"))

    def bloqueos_sql(RP):                                # nuevo v1.8: lo que colgaba el Reprocesador en Metrotel
        try:
            _, filas = RP.consultar(con(), "master", SQL_BLOQUEOS)
        except Exception as ex:
            H.append(Hallazgo("INFO", "BD", "bloqueos", "no se pudieron ver (falta VIEW SERVER STATE): %s" % str(ex)[:90],
                              "En SSMS: EXEC sp_who2 y mirar la columna BlkBy"))
            return
        if not filas:
            H.append(Hallazgo("OK", "BD", "bloqueos", "ninguna sesión bloqueando ni con transacciones abiertas viejas", ""))
        for f in filas[:8]:
            sid, prog, equipo, usuario, estado, seg, bloquea, bases = f
            desc = "sesión %s · %s en %s (%s) · %s · transacción abierta hace %s · bases: %s" % (
                sid, prog or "sin nombre", equipo or "?", usuario or "?", estado, _duracion(seg), bases or "?")
            if bloquea:
                H.append(Hallazgo("ERROR", "BD", "bloqueo sesión %s" % sid, desc + " · BLOQUEA a %d sesión(es)" % bloquea,
                                  "Si es SSMS: COMMIT o ROLLBACK en esa ventana. Si es un servicio: revisar que no esté colgado. "
                                  "Último recurso, con el DBA: KILL %s" % sid))
            else:
                H.append(Hallazgo("AVISO", "BD", "transacción abierta %s" % sid, desc,
                                  "Una transacción abierta mucho tiempo puede bloquear secuenciales y colas: cerrarla"))

    def p_usuario_api():                                 # nuevo v1.8
        con()
        import conciliador as CN
        RP = CN._rp()
        if not llaves:
            llaves.update(revisar_config(leer_config(ruta_cfg), True)[1])
        u_raw, c_raw = (llaves.get("UsuarioAPI") or ("",))[0], (llaves.get("ClaveAPI") or ("",))[0]
        if not u_raw:
            H.append(Hallazgo("AVISO", "Usuario API", "UsuarioAPI", "El config no trae UsuarioAPI", ""))
            return
        for x in revisar_usuario_api(lambda base, sql, params=(): RP.consultar(con(), base, sql, params), u_raw, c_raw):
            H.append(x)

    def p_consec():
        con()
        import conciliador as CN
        filas = CN.leer_flip(con(), dias)
        try:
            sec, tabla = CN.leer_secuenciales(con())
        except Exception as ex:
            sec, tabla = [], ""
            H.append(Hallazgo("AVISO", "Consecutivos", "secuenciales", "no se pudo leer la tabla: %s" % str(ex)[:120], ""))
        res = CN.conciliar(filas, sec)
        extra["conciliacion"] = res
        for x in res["hallazgos"]:
            num = "" if re.fullmatch(r"[-\s]*|NULL", x["numero"] or "") else x["numero"]      # cambio v1.3: sin '--'
            H.append(Hallazgo(x["nivel"], "Consecutivos", ("%s %s" % (x["tipo"], num or x["serie"])).strip()[:60],
                              ("folio %s · " % x["id_externo"] if x["id_externo"] else "") + x["detalle"],
                              HACER_CONSEC.get(x["tipo"], "")))
        viejo = CN.aviso_fuera(con(), dias)              # nuevo v1.5: no esconder lo que quedó fuera del rango
        if viejo:
            H.append(Hallazgo("INFO", "Consecutivos", "fuera del rango", viejo, "Cambiar Días a «Todo» (o más días)"))
        if not res["hallazgos"]:
            H.append(Hallazgo("OK", "Consecutivos", "%d folio(s) en %s" % (res["folios"], txt_dias(dias)),
                              "sin repetidos, huecos ni pendientes%s" % (" · %s" % tabla if tabla else ""), ""))

    def p_rechazos():
        con()
        import conciliador as CN
        disp = CN.columnas_rechazos(con())
        if not disp:                                     # cambio 03/12/2026 1.8.5: en el lab la tabla no existe
            H.append(Hallazgo("INFO", "Rechazos BD", "co_comprobante_rechazado", "la tabla no existe en este servidor "
                              "(los rechazos se ven en log_tramas_flip y en la web)", ""))
            return
        cols = CN.columnas_guardadas(disp) or CN.adivinar_columnas(disp)   # cambio v1.3: primero la elección manual
        if not (cols.get("mensaje") or cols.get("codigo")):
            H.append(Hallazgo("INFO", "Rechazos BD", "columnas", "no se reconocieron las columnas de co_comprobante_rechazado",
                              "Pestaña «Consecutivos y rechazos» > «Leer columnas» y elegirlas una vez (quedan guardadas)"))
            return
        g = CN.agrupar_rechazos(CN.leer_rechazos(con(), cols, dias))
        extra["rechazos"] = g
        try:
            import satcom_sesion
            CN.radar_bd(g, satcom_sesion.ruta("radar_bd.json"))
        except ImportError:
            pass
        for x in g[:10]:
            H.append(Hallazgo("AVISO", "Rechazos BD", ("%s %s" % (x["emisor"], x["codigo"])).strip()[:60],
                              "%d en %s · último %s · %s" % (x["cantidad"], txt_dias(dias), x["ultimo"], x["ejemplo"][:90]),
                              x["accion"] or x["causa"]))
        if not g:
            H.append(Hallazgo("OK", "Rechazos BD", txt_dias(dias), "sin rechazos registrados", ""))

    def p_buckets():
        con()
        import conciliador as CN
        import mapa_buckets as MB
        m = MB.mapear(CN.txs_de_tramas(CN.leer_tramas(con(), dias)))
        extra["buckets"] = m
        malos = [f for f in MB.filas(m) if f["estado"] != "OK"]
        for f in malos[:12]:
            H.append(Hallazgo("ERROR" if f["estado"] in ("SIN GRUPO", "MEZCLA IMPUESTOS") else "AVISO", "Buckets",
                              "%s %s" % (f["hotel"], f["codigo"]), "%s · %s · %d folio(s)" % (f["estado"], f["descripcion"], f["folios_sin"]),
                              "Mapa de buckets: GruposExtra y mensaje al hotel"))
        if not malos:
            H.append(Hallazgo("OK", "Buckets", "%d folio(s)" % m["folios"], "todos los TrxCode tienen grupo", ""))

    for clave, fn in (("config", p_config), ("puertos", p_puertos), ("apis", p_apis), ("colas", p_colas), ("pulso", p_pulso), ("bd", p_bd),
                      ("usuario_api", p_usuario_api),
                      ("consecutivos", p_consec), ("rechazos", p_rechazos), ("buckets", p_buckets)):
        paso(clave, fn)
    orden = {"ERROR": 0, "AVISO": 1, "INFO": 2, "OK": 3}
    H.sort(key=lambda h: orden.get(h.nivel, 9))
    return dict(hallazgos=H, extra=extra)


def captura_pulso(H, equipo=""):                                                            # nuevo
    """Resumen corto (ASCII) de los hallazgos, problemas primero."""
    filas = [(h.nivel, h.grupo, h.llave, h.mensaje) for h in H if h.nivel in ("ERROR", "AVISO")]
    ok = sum(1 for h in H if h.nivel == "OK")
    filas.append("%d OK, %d aviso(s), %d error(es)" % (ok, sum(1 for h in H if h.nivel == "AVISO"),
                                                      sum(1 for h in H if h.nivel == "ERROR")))
    try:
        import satcom_sesion
        return satcom_sesion.para_captura("Pulso %s" % equipo, filas)
    except ImportError:
        return "\n".join(" | ".join(f) if isinstance(f, tuple) else f for f in filas)


# ==========================================================================
# Interfaz
# ==========================================================================
try:
    import satcom_theme as ST
except ImportError:
    ST = None
try:                                                     # nuevo: perfil de sesion e incidente (satcom_sesion.py)
    import satcom_sesion as SS
except ImportError:
    SS = None

QSS = """
#tarjeta { background: @surface; border: 1px solid @line; border-radius: 16px; }
#etiqueta { color: @muted; }
#conteo { color: @ink_alto; font-weight: 600; }
QComboBox, QDateEdit { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; min-height: 18px; }
QComboBox:focus, QDateEdit:focus { border-color: @accent; }
QComboBox QAbstractItemView { background: @surface2; border: 1px solid @line_fuerte; selection-background-color: @accent_soft; }
QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; font-family: @f_mono;
                 font-size: 12px; color: @ink; }
QTabWidget::pane { border: none; top: -1px; }
QTabBar::tab { background: transparent; color: @muted; border: 1px solid transparent; border-radius: 14px; padding: 7px 16px;
               margin: 0 6px 8px 0; font-weight: 500; }
QTabBar::tab:selected { background: @accent_soft; color: @accent_hover; border-color: @accent; font-weight: 600; }
QTableWidget { background: @surface; border: 1px solid @line; border-radius: 12px; gridline-color: transparent; outline: none; }
QTableWidget::item { padding: 0 8px; border-bottom: 1px solid @line; }
QTableWidget::item:selected { background: @accent_soft; color: @ink_alto; }
QHeaderView::section { background: @surface2; color: @eyebrow; border: none; border-bottom: 1px solid @line; padding: 8px;
                       font-family: @f_mono; font-size: 11px; font-weight: 600; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid @line_fuerte; border-radius: 4px; background: @surface2; }
QCheckBox::indicator:checked { background: @accent; border-color: @accent_hover; }
QRadioButton { spacing: 8px; }
QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid @line_fuerte; border-radius: 8px; background: @surface2; }
QRadioButton::indicator:checked { background: @accent; border-color: @accent_hover; }
QScrollArea { border: none; background: transparent; }
"""


def gui(ejecutar=True, pulso=False):                     # cambio: pulso abre la pestaña 4
    from PySide6.QtCore import QDate, QObject, QRect, QSize, Qt, Signal
    from PySide6.QtGui import QColor, QKeySequence, QShortcut
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit,
                                   QFileDialog, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QMainWindow,
                                   QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QTableWidget,
                                   QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

    T = ST.TEMA if ST else {"ok": "#B8E600", "warn": "#F5B53D", "bad": "#F2555A", "muted": "#9BA8BE",
                            "accent_hover": "#4A97F2", "ok_soft": "#1A200A", "warn_soft": "#2A1D07",
                            "bad_soft": "#2A0E10", "accent_soft": "#08172A"}
    COLOR = {"ERROR": ("bad", "bad_soft"), "AVISO": ("warn", "warn_soft"), "INFO": ("accent_hover", None),
             "OK": ("ok", "ok_soft")}

    class Puente(QObject):
        """Lleva al hilo de la interfaz lo que terminan los hilos de trabajo."""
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

    class Flujo(QLayout):
        """Fila que baja a la siguiente línea cuando no cabe (responsive)."""

        def __init__(self, padre=None, h=8, v=8):
            super().__init__(padre)
            self._it, self.h, self.v = [], h, v
            self.setContentsMargins(0, 0, 0, 0)

        def addItem(self, it):
            self._it.append(it)

        def count(self):
            return len(self._it)

        def itemAt(self, i):
            return self._it[i] if 0 <= i < len(self._it) else None

        def takeAt(self, i):
            return self._it.pop(i) if 0 <= i < len(self._it) else None

        def expandingDirections(self):
            return Qt.Orientation(0)

        def hasHeightForWidth(self):
            return True

        def heightForWidth(self, w):
            return self._hacer(QRect(0, 0, w, 0), True)

        def setGeometry(self, r):
            super().setGeometry(r)
            self._hacer(r, False)

        def sizeHint(self):
            vis = [i for i in self._it if not i.isEmpty()]
            if not vis:
                return QSize(0, 0)
            return QSize(sum(i.sizeHint().width() for i in vis) + self.h * (len(vis) - 1),
                         max(i.sizeHint().height() for i in vis))

        def minimumSize(self):
            s = QSize()
            for i in self._it:
                if not i.isEmpty():
                    s = s.expandedTo(i.minimumSize())
            return s

        def _hacer(self, r, prueba):
            x0, der = r.x(), r.right()
            y, lineas, linea, ancho = r.y(), [], [], 0
            for it in self._it:
                if it.isEmpty():
                    continue
                w = min(it.sizeHint().width(), max(der - x0 + 1, 1))
                if linea and ancho + self.h + w > der - x0 + 1:
                    lineas.append(linea)
                    linea, ancho = [], 0
                ancho += (self.h if linea else 0) + w
                linea.append((it, w))
            if linea:
                lineas.append(linea)
            for n, ln in enumerate(lineas):
                alto, x = max(it.sizeHint().height() for it, _ in ln), x0
                for it, w in ln:
                    if not prueba:
                        it.setGeometry(QRect(x, y + (alto - it.sizeHint().height()) // 2, w, it.sizeHint().height()))
                    x += w + self.h
                y += alto + (self.v if n < len(lineas) - 1 else 0)
            return y - r.y()

    def flujo(*ws):
        caja = QWidget()
        lay = Flujo(caja)
        for w in ws:
            if w is not None:
                lay.addWidget(w)
        pol = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        pol.setHeightForWidth(True)
        caja.setSizePolicy(pol)
        return caja

    def boton(texto, tipo="secundario", fn=None, ayuda=""):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        if ayuda:
            b.setToolTip(ayuda)
        return b

    def etiqueta(texto="", nombre="etiqueta", ajustar=True):
        l = QLabel(texto, objectName=nombre)
        l.setWordWrap(ajustar)
        l.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return l

    def pintar(l, texto, tono="muted"):
        l.setText(texto)
        l.setStyleSheet("color: %s;" % T.get(tono, T["muted"]))

    def par(texto, w):
        c = QWidget()
        h = QHBoxLayout(c)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(etiqueta(texto, ajustar=False))
        h.addWidget(w)
        return c

    def tarjeta(titulo):
        f = QFrame(objectName="tarjeta")
        v = QVBoxLayout(f)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(10)
        v.addWidget(QLabel(titulo.upper(), objectName="seccion"))
        return f, v

    def tabla(titulos, anchos=()):
        t = QTableWidget(0, len(titulos))
        t.setHorizontalHeaderLabels(list(titulos))
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(30)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setShowGrid(False)
        t.setWordWrap(False)
        t.horizontalHeader().setStretchLastSection(True)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i, w in enumerate(anchos):
            t.setColumnWidth(i, w)
        return t

    def celda(texto, tono=None):
        it = QTableWidgetItem("" if texto is None else str(texto))
        it.setToolTip(str(texto or ""))
        if tono:
            it.setForeground(QColor(T.get(tono, T["muted"])))
        return it

    def editor(alto=None):
        e = QPlainTextEdit()
        e.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        if alto:
            e.setFixedHeight(alto)
        return e

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Diagnóstico mySatcom  v%s" % VERSION)
            self.setMinimumSize(760, 560)
            self.llaves = OrderedDict()
            self.ruta_cfg = ""
            self.cred_cfg = None
            scroll = QScrollArea(objectName="raiz")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            raiz = QWidget(objectName="raiz")
            scroll.setWidget(raiz)
            self.setCentralWidget(scroll)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 10)
            col.setSpacing(10)
            col.addWidget(QLabel("Diagnóstico mySatcom", objectName="titulo"))
            col.addWidget(etiqueta("Revisa el mySatcom.config y los appsettings, consulta comprobantes en el API y arma "
                                   "scripts SQL de reproceso.", "suave"))
            self.tabs = QTabWidget()
            self.tabs.addTab(self._tab_servidor(), "0 · Servidor (todo)")   # nuevo v1.2: chequeo integral
            self.tabs.addTab(self._tab_consec(), "Consecutivos y rechazos")   # nuevo v1.3: el Conciliador, con la misma conexión
            self.tabs.addTab(self._tab_config(), "1 · Config")
            self.tabs.addTab(self._tab_api(), "2 · API (consultas y descargas)")
            self.tabs.addTab(self._tab_sql(), "3 · Scripts SQL")
            col.addWidget(self.tabs, 1)
            pie = QHBoxLayout()
            self.l_estado = etiqueta("", "suave", ajustar=False)
            self.l_estado.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            pie.addWidget(self.l_estado, 1)
            pie.addWidget(QLabel("Powered by: Julian Arroyave", objectName="firma"))
            col.addLayout(pie)
            self.aviso = ST.aviso(scroll, T) if ST else None
            QShortcut(QKeySequence("Ctrl+O"), self, self.abrir_config)
            cfg_perfil = (SS.perfil() if SS else {}).get("config", "")   # nuevo: config que encontro el perfil de sesion
            if cfg_perfil and os.path.isfile(cfg_perfil):
                self.e_cfg.setText(cfg_perfil)
                self.e_srv_cfg.setText(cfg_perfil)
                self._cargar_conexion()

        def estado(self, texto, tono="muted"):
            pintar(self.l_estado, texto, tono)

        def avisar(self, texto, tono="bien"):
            if self.aviso:
                self.aviso.mostrar(texto, tono)

        # ------------------------------------------------------------ 1 · Config
        def _tab_config(self):
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 4, 0, 0)
            v.setSpacing(12)
            c1, l1 = tarjeta("Archivo")
            self.e_cfg = QLineEdit()
            self.e_cfg.setPlaceholderText("Ruta del mySatcom.config (C:\\MySatcom\\mySatcom.config)")
            self.e_cfg.setMinimumWidth(360)
            self.chk_flip = QCheckBox("Instalación FLIP")
            self.chk_flip.setChecked(True)
            self.chk_flip.setToolTip("FLIP necesita ademas la cadena TransaccionalMySatcom")
            l1.addWidget(flujo(self.e_cfg, boton("Elegir...", "secundario", self.abrir_config, "Ctrl+O"),
                               self.chk_flip, boton("Revisar", "primario", self.revisar)))
            self.e_satcom = QLineEdit()
            self.e_satcom.setPlaceholderText("Carpeta SATCOM (opcional) para comparar los appsettings.json")
            self.e_satcom.setMinimumWidth(360)
            l1.addWidget(flujo(self.e_satcom, boton("Elegir carpeta...", "secundario", self._elegir_satcom),
                               boton("Probar puertos", "secundario", self.probar_puertos,
                                     "Rabbit, Redis, Seq y APIs del config, desde este equipo"),
                               boton("Script para el servidor", "plano", self.script_servidor,
                                     "El mismo chequeo en PowerShell, para servidores sin Python")))
            self.l_resumen = etiqueta("", "conteo")
            l1.addWidget(self.l_resumen)
            v.addWidget(c1)
            c2, l2 = tarjeta("Hallazgos")
            self.t_hall = tabla(("Nivel", "Grupo", "Llave", "Qué pasa", "Qué hacer"), (80, 100, 200, 420))
            self.t_hall.setMinimumHeight(260)
            l2.addWidget(self.t_hall, 1)
            v.addWidget(c2, 2)
            c3, l3 = tarjeta("Llaves del archivo (las claves no se muestran)")
            self.t_llaves = tabla(("Llave", "Valor", "Encriptado"), (230, 600))
            self.t_llaves.setMinimumHeight(200)
            l3.addWidget(self.t_llaves, 1)
            v.addWidget(c3, 1)
            return w

        def abrir_config(self):
            inicial = next((d for d in (r"C:\MySatcom", r"C:\SATCOM", r"C:\DatosAPP") if os.path.isdir(d)), "")
            ruta, _ = QFileDialog.getOpenFileName(self, "mySatcom.config", inicial, "Config (*.config *.xml);;Todos (*)")
            if ruta:
                self.e_cfg.setText(ruta)
                self.revisar()

        def _elegir_satcom(self):
            d = QFileDialog.getExistingDirectory(self, "Carpeta SATCOM", r"C:\SATCOM" if os.path.isdir(r"C:\SATCOM") else "")
            if d:
                self.e_satcom.setText(d)
                if self.llaves:
                    self.revisar()

        def revisar(self):
            ruta = self.e_cfg.text().strip().strip('"')
            if not ruta or not os.path.isfile(ruta):
                pintar(self.l_resumen, "Elige un mySatcom.config que exista.", "warn")
                return
            try:
                entradas = leer_config(ruta)
            except Exception as ex:
                pintar(self.l_resumen, f"No se pudo leer el XML: {ex}", "bad")
                return
            H, self.llaves = revisar_config(entradas, self.chk_flip.isChecked())
            self.ruta_cfg = ruta
            sat = self.e_satcom.text().strip().strip('"')
            if sat and os.path.isdir(sat):
                rutas = buscar_appsettings(sat)
                H += comparar_appsettings(self.llaves, rutas) if rutas else \
                    [Hallazgo("INFO", "appsettings", sat, "No se encontraron appsettings.json de " + ", ".join(APPS) + ".")]
            self._pintar_hallazgos(H)
            self._pintar_llaves()
            u, c = self.llaves.get("UsuarioAPI"), self.llaves.get("ClaveAPI")
            self.cred_cfg = (desofuscar(u[0]), desofuscar(c[0])) if u and c else None
            n = {k: sum(1 for h in H if h.nivel == k) for k in ("ERROR", "AVISO")}
            pintar(self.l_resumen, f"{os.path.basename(ruta)}: {len(self.llaves)} llaves · {n['ERROR']} error(es) · "
                                   f"{n['AVISO']} aviso(s)", "bad" if n["ERROR"] else ("warn" if n["AVISO"] else "ok"))
            self.estado(f"Revisado {ruta}")

        def _pintar_hallazgos(self, H):
            self.t_hall.setRowCount(len(H))
            for r, h in enumerate(H):
                tono, fondo = COLOR[h.nivel]
                for c, txt in enumerate((h.nivel, h.grupo, h.llave, h.mensaje, h.hacer)):
                    it = celda(txt, tono if c == 0 else None)
                    if fondo and c == 0:
                        it.setBackground(QColor(T[fondo]))
                    self.t_hall.setItem(r, c, it)

        def _pintar_llaves(self):
            self.t_llaves.setRowCount(len(self.llaves))
            for r, (k, (v, e)) in enumerate(self.llaves.items()):
                secreto = re.search(r"password|clave|pwd", k, re.I)
                if k in CONEXIONES and not e:
                    c = cadena(v)
                    mostrar = f"Server={c['servidor']} · User={c['usuario'] or 'Windows'} · Catalog={c['base']} · " \
                              f"clave {'si' if c['tiene_clave'] else 'NO'}"
                elif secreto or k in ("UsuarioAPI",):
                    mostrar = ("(vacia)" if not v else "*** (no se muestra)") if secreto else desofuscar(v)
                else:
                    mostrar = v
                for c, txt in enumerate((k, mostrar, "si" if e else "")):
                    self.t_llaves.setItem(r, c, celda(txt))

        def probar_puertos(self):
            if not self.llaves:
                self.revisar()
            if not self.llaves:
                return
            lista = destinos(self.llaves)
            if not lista:
                pintar(self.l_resumen, "El config no trae servidores para probar.", "warn")
                return
            self.estado(f"Probando {len(lista)} puerto(s)...")

            def trabajo():
                return [(n, h, p) + probar_puerto(h, p) for n, h, p in lista]

            def fin(res, err):
                if err:
                    self.estado(str(err), "bad")
                    return
                H = [Hallazgo("OK" if ok else "ERROR", "Puertos", f"{n} {h}:{p}", txt,
                              "" if ok else "Revisar que el servicio este arriba y el firewall") for n, h, p, ok, txt in res]
                filas = [self.t_hall.item(r, c).text() for r in range(self.t_hall.rowCount()) for c in range(1)]
                previos = [Hallazgo(self.t_hall.item(r, 0).text(), self.t_hall.item(r, 1).text(),
                                    self.t_hall.item(r, 2).text(), self.t_hall.item(r, 3).text(),
                                    self.t_hall.item(r, 4).text()) for r in range(len(filas))
                           if self.t_hall.item(r, 1).text() != "Puertos"]
                self._pintar_hallazgos(H + previos)
                malos = sum(1 for x in res if not x[3])
                self.estado(f"Puertos: {len(res) - malos} OK · {malos} sin respuesta (probado desde este equipo)",
                            "bad" if malos else "ok")
            en_hilo(trabajo, fin)

        def script_servidor(self):
            texto = script_powershell(self.e_cfg.text().strip().strip('"') if self.e_cfg.text().strip() else "")
            QApplication.clipboard().setText(texto)
            from PySide6.QtWidgets import QDialog
            d = QDialog(self)
            d.setWindowTitle("Chequeo en PowerShell")
            d.resize(900, 420)
            lv = QVBoxLayout(d)
            lv.addWidget(etiqueta("Copiado al portapapeles. Pegalo en PowerShell del servidor (BeyondTrust / Zoho: "
                                  "'Send clipboard'). Si no encuentra el archivo solo, edita la primera línea con la ruta. "
                                  "No muestra ninguna clave.", "suave"))
            e = editor()
            e.setPlainText(texto)
            e.setReadOnly(True)
            lv.addWidget(e, 1)
            lv.addWidget(boton("Cerrar", "primario", d.accept), 0, Qt.AlignmentFlag.AlignRight)
            d.exec()

        # ------------------------------------------------------------ 0 · Servidor (nuevo v1.2: chequeo integral)
        def _tab_servidor(self):
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 4, 0, 0)
            v.setSpacing(12)
            c1, l1 = tarjeta("Conexión (mySatcom.config + base de datos)")
            l1.addWidget(etiqueta("Elige el mySatcom.config y «Conectar»: toma de ahí la cadena de la BD (la clave queda solo "
                                  "en memoria) y revisa todo de una vez: config, puertos, servicios / IIS / eventos / "
                                  "LogError_ de este equipo, bases de datos, consecutivos, rechazos y buckets.", "suave"))
            self.e_srv_cfg = QLineEdit()
            self.e_srv_cfg.setPlaceholderText(r"C:\MySatcom\mySatcom.config")
            self.e_srv_cfg.setMinimumWidth(320)
            l1.addWidget(flujo(self.e_srv_cfg, boton("Elegir...", "secundario", self._elegir_cfg_srv),
                               boton("Conectar y revisar todo", "primario", self.chequear)))
            self.e_db_srv = QLineEdit()
            self.e_db_srv.setPlaceholderText("SERVIDOR\\INSTANCIA (sale del config)")
            self.e_db_usr = QLineEdit()
            self.e_db_usr.setPlaceholderText("usuario")
            self.e_db_clv = QLineEdit()
            self.e_db_clv.setEchoMode(QLineEdit.EchoMode.Password)
            self.e_db_clv.setPlaceholderText("clave")
            self.chk_db_win = QCheckBox("Windows")
            self.c_dias = QComboBox()
            self.c_dias.addItems(["7", "3", "15", "30", "90", "180", "365", "Todo"])   # cambio v1.5: Todo = sin fecha
            l1.addWidget(flujo(par("BD", self.e_db_srv), par("Usuario", self.e_db_usr), par("Clave", self.e_db_clv),
                               self.chk_db_win, par("Días", self.c_dias)))
            self.chk_pasos = {}
            cajas = []
            for k, nombre in PASOS.items():
                cb = QCheckBox(nombre)
                cb.setChecked(True)
                self.chk_pasos[k] = cb
                cajas.append(cb)
            l1.addWidget(flujo(*cajas))
            self.l_srv = etiqueta("", "conteo")
            l1.addWidget(self.l_srv)
            v.addWidget(c1)
            c2, l2 = tarjeta("Resultado")
            self.t_srv = tabla(("Nivel", "Área", "Elemento", "Detalle", "Qué hacer"), (80, 150, 230, 420))
            self.t_srv.setMinimumHeight(340)
            l2.addWidget(self.t_srv, 1)
            l2.addWidget(flujo(boton("Copiar para captura", "secundario", self.srv_captura, "Resumen ASCII corto, problemas primero"),
                               boton("Scripts para el servidor", "secundario", self.srv_scripts,
                                     "PowerShell (servidor + config) y T-SQL (consecutivos + buckets) para servidores sin el .exe"),
                               boton("Agregar al incidente", "plano", self.srv_incidente,
                                     "Queda como evidencia en el expediente del ticket abierto en el Centro")))
            v.addWidget(c2, 1)
            self.srv_h = []
            return w

        def _dias(self):                                 # nuevo v1.5: «Todo» = 0 (sin filtro de fecha)
            t = self.c_dias.currentText()
            return int(t) if t.isdigit() else 0

        def _elegir_cfg_srv(self):
            inicial = next((d for d in (r"C:\MySatcom", r"C:\SATCOM", r"C:\DatosAPP") if os.path.isdir(d)), "")
            ruta, _ = QFileDialog.getOpenFileName(self, "mySatcom.config", inicial, "Config (*.config *.xml);;Todos (*)")
            if ruta:
                self.e_srv_cfg.setText(ruta)
                self._cargar_conexion()

        def _cargar_conexion(self):
            ruta = self.e_srv_cfg.text().strip().strip('"')
            if not ruta or not os.path.isfile(ruta):
                return False
            try:
                c, nota = conexion_de_config(ruta)
            except Exception as ex:
                pintar(self.l_srv, "No se pudo leer el config: %s" % ex, "bad")
                return False
            if c:
                self.e_db_srv.setText(c["servidor"])
                self.e_db_usr.setText(c["usuario"])
                self.e_db_clv.setText(c["clave"])
                self.chk_db_win.setChecked(c["win_auth"])
            pintar(self.l_srv, nota, "muted" if c else "warn")
            return True

        def chequear(self):
            ruta = self.e_srv_cfg.text().strip().strip('"')
            if not ruta or not os.path.isfile(ruta):
                pintar(self.l_srv, "Elige un mySatcom.config que exista.", "warn")
                return
            if not self.e_db_srv.text().strip():
                self._cargar_conexion()
            conn = dict(servidor=self.e_db_srv.text().strip(), usuario=self.e_db_usr.text().strip(),
                        clave=self.e_db_clv.text(), win_auth=self.chk_db_win.isChecked()) if self.e_db_srv.text().strip() else None
            pasos = [k for k, cb in self.chk_pasos.items() if cb.isChecked()]
            dias = self._dias()
            sat = self.e_satcom.text().strip().strip('"')
            self.e_cfg.setText(ruta)                         # la pestaña Config queda con el mismo archivo
            pintar(self.l_srv, "Revisando... (la BD y el pulso pueden tardar unos segundos)", "muted")
            avance = lambda t: puente.listo.emit(lambda t=t: self.estado(t))

            def fin(res, err):
                if err:
                    pintar(self.l_srv, str(err), "bad")
                    return
                H = res["hallazgos"]
                self.srv_h, self.srv_extra = H, res["extra"]
                self.t_srv.setRowCount(len(H))
                for r, h in enumerate(H):
                    tono, fondo = COLOR.get(h.nivel, ("muted", None))
                    for c, txt in enumerate((h.nivel, h.grupo, h.llave, h.mensaje, h.hacer)):
                        it = celda(txt, tono if c == 0 else None)
                        if fondo and c == 0:
                            it.setBackground(QColor(T[fondo]))
                        self.t_srv.setItem(r, c, it)
                n = {k: sum(1 for h in H if h.nivel == k) for k in ("ERROR", "AVISO", "OK")}
                pintar(self.l_srv, "%d error(es) · %d aviso(s) · %d OK" % (n["ERROR"], n["AVISO"], n["OK"]),
                       "bad" if n["ERROR"] else ("warn" if n["AVISO"] else "ok"))
                self.estado("Chequeo listo: %s" % ruta)
            en_hilo(lambda: chequeo_integral(ruta, conn, pasos, dias, sat, avance), fin)

        def srv_captura(self):
            if not self.srv_h:
                self.estado("Primero «Conectar y revisar todo».", "warn")
                return
            QApplication.clipboard().setText(captura_pulso(self.srv_h, socket.gethostname()))
            self.avisar("Resumen copiado")

        def srv_scripts(self):
            raiz = os.path.dirname(self.e_srv_cfg.text().strip().strip('"')) or r"C:\MySatcom"
            try:
                import conciliador as CN
                import mapa_buckets as MB
                tsql = CN.sql_consecutivos(self._dias()) + "\n\n" + MB.sql_mapa(self._dias())
            except ImportError:
                tsql = "-- Faltan conciliador.py / mapa_buckets.py junto a este archivo"
            texto = ("# ===== PowerShell: servidor (servicios, IIS, puertos, eventos, LogError_, disco) =====\n" +
                     script_pulso(raiz, solo_problemas=True) +
                     "\n\n# ===== PowerShell: mySatcom.config y puertos =====\n" +
                     script_powershell(self.e_srv_cfg.text().strip().strip('"')) +
                     "\n\n-- ===== T-SQL para SSMS: consecutivos y buckets (solo lectura) =====\n" + tsql)
            QApplication.clipboard().setText(texto)
            from PySide6.QtWidgets import QDialog
            d = QDialog(self)
            d.setWindowTitle("Scripts para el servidor")
            d.resize(1000, 520)
            lv = QVBoxLayout(d)
            lv.addWidget(etiqueta("Copiado. Las dos partes de PowerShell van en PowerShell del servidor; la de T-SQL va en "
                                  "SSMS. Todo es de solo lectura y no muestra claves.", "suave"))
            e = editor()
            e.setPlainText(texto)
            e.setReadOnly(True)
            lv.addWidget(e, 1)
            lv.addWidget(boton("Cerrar", "primario", d.accept), 0, Qt.AlignmentFlag.AlignRight)
            d.exec()

        def srv_incidente(self):
            if not self.srv_h:
                self.estado("Primero «Conectar y revisar todo».", "warn")
                return
            if not SS or not SS.incidente_actual():
                self.estado("No hay un incidente abierto en el Centro de herramientas.", "warn")
                return
            malos = [h for h in self.srv_h if h.nivel in ("ERROR", "AVISO")]
            areas = sorted({h.grupo.split(" · ")[0] for h in self.srv_h})
            frase = "Se realizó la revisión integral del servidor %s (%s)" % (socket.gethostname(), ", ".join(areas).lower())
            frase += (" y se encontraron %d novedad(es), entre ellas: %s" % (
                len(malos), "; ".join("%s %s" % (h.llave, h.mensaje[:60]) for h in malos[:4]))) if malos else ", sin novedades"
            SS.anotar_evidencia("Diagnóstico", "Chequeo integral del servidor", frase, captura_pulso(self.srv_h, socket.gethostname()))
            self.avisar("Agregado al incidente")

        # ------------------------------------------------------------ Consecutivos y rechazos (nuevo v1.3)
        def _conn(self):
            """Conexión de la pestaña 0 (si está vacía, la toma del config)."""
            if not self.e_db_srv.text().strip():
                self._cargar_conexion()
            if not self.e_db_srv.text().strip():
                raise ValueError("Falta la conexión: en «0 · Servidor» elige el mySatcom.config o escribe servidor, usuario y clave.")
            return dict(servidor=self.e_db_srv.text().strip(), usuario=self.e_db_usr.text().strip(),
                        clave=self.e_db_clv.text(), win_auth=self.chk_db_win.isChecked())

        def _tab_consec(self):
            import conciliador as CN
            self.CN = CN
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 4, 0, 0)
            v.setSpacing(12)
            c1, l1 = tarjeta("Consecutivos (log_tramas_flip contra sc_emision_documento) · usa la conexión de «0 · Servidor»")
            self.e_bills = QPlainTextEdit()
            self.e_bills.setPlaceholderText("Opcional: pega los bills / folios de OPERA para saber cuáles no llegaron a FLIP")
            self.e_bills.setFixedHeight(60)
            l1.addWidget(self.e_bills)
            self.e_idreq = QLineEdit("id_comprobante")
            self.e_idreq.setToolTip("Columna de log_tramas_flip que trae el IdRequerimiento")
            self.c_horas = QComboBox()
            self.c_horas.addItems(["2", "6", "24"])
            l1.addWidget(flujo(par("Columna IdReq", self.e_idreq), par("Pendiente después de (h)", self.c_horas),
                               boton("Conciliar", "primario", self.conciliar),
                               boton("Guardar lista para el lote", "secundario", self.guardar_plan,
                                     "bill / número / IdRequerimiento para el Reproceso en lote del Extractor RX"),
                               boton("CSV...", "plano", self.csv_consec),
                               boton("Abrir en el Reprocesador", "secundario", self.al_reprocesador,
                                     "Los folios seleccionados (o todos los que están en error) quedan buscados en el "
                                     "Reprocesador de tramas, con los secuenciales protegidos"),
                               boton("Cargar logs del OFIS (lab)…", "plano", self.cargar_logs,
                                     "Mete los folios de logs reales en log_tramas_flip de ESTE equipo para probar con datos reales"),
                               boton("Quitar la carga", "plano", self.quitar_carga,
                                     "Borra solo lo que se cargó desde logs (marca [carga_log])")))
            self.l_consec = etiqueta("", "conteo")
            l1.addWidget(self.l_consec)
            self.t_consec = tabla(("Nivel", "Tipo", "Serie", "Número(s)", "Folio", "Detalle"), (70, 150, 110, 210, 150))
            self.t_consec.setMinimumHeight(260)
            l1.addWidget(self.t_consec, 1)
            v.addWidget(c1, 1)
            c2, l2 = tarjeta("Rechazos de la BD (co_comprobante_rechazado)")
            self.cb_rech = {}
            combos = [boton("Leer columnas", "secundario", self.leer_cols_rech)]
            for rol in CN.PISTAS_COL:
                cb = QComboBox()
                cb.setMinimumWidth(120)
                self.cb_rech[rol] = cb
                combos.append(par(rol.capitalize(), cb))
            combos.append(boton("Agrupar rechazos", "primario", self.agrupar_rech))
            l2.addWidget(flujo(*combos))
            self.l_rech = etiqueta("", "conteo")
            l2.addWidget(self.l_rech)
            self.t_rech = tabla(("Emisor", "Código", "Cantidad", "Último", "Mensaje", "Causa conocida", "Qué hacer"),
                                (100, 100, 85, 140, 280, 200))
            self.t_rech.setMinimumHeight(220)
            l2.addWidget(self.t_rech, 1)
            v.addWidget(c2, 1)
            self.res_consec = None
            return w

        def conciliar(self):
            try:
                c = self._conn()
            except ValueError as ex:
                pintar(self.l_consec, str(ex), "warn")
                return
            CN, dias = self.CN, self._dias()
            horas, col_id = int(self.c_horas.currentText()), self.e_idreq.text().strip()
            bills = CN.leer_bills(self.e_bills.toPlainText())
            pintar(self.l_consec, "Leyendo log_tramas_flip y secuenciales (%s)..." % txt_dias(0 if bills else dias), "muted")

            dias_q = 0 if bills else dias                # nuevo v1.5: con bills pegados se busca en todo el historial

            def trabajo():
                filas = CN.leer_flip(c, dias_q, col_idreq=col_id)
                try:
                    sec, tabla_sec = CN.leer_secuenciales(c)
                except Exception:
                    sec, tabla_sec = [], ""
                self._viejo = CN.aviso_fuera(c, dias_q)
                return CN.conciliar(filas, sec, bills, horas), len(filas), tabla_sec

            def fin(r, err):
                if err:
                    pintar(self.l_consec, "Error: %s" % err, "bad")
                    return
                self.res_consec, n, tabla_sec = r
                H = self.res_consec["hallazgos"]
                self.t_consec.setRowCount(len(H))
                for i, x in enumerate(H):
                    for j, val in enumerate((x["nivel"], x["tipo"], x["serie"], x["numero"], x["id_externo"], x["detalle"])):
                        self.t_consec.setItem(i, j, celda(val, COLOR.get(x["nivel"], ("muted",))[0] if j == 0 else None))
                rs = self.res_consec["resumen"]
                pintar(self.l_consec, "%d fila(s) · %d folio(s) · %s · %d para el lote · secuenciales: %s%s" % (
                    n, self.res_consec["folios"], ", ".join("%s %d" % kv for kv in rs.items()) or "sin novedades",
                    len(self.res_consec["plan"]), tabla_sec or "no encontrada",
                    ("  ·  " + self._viejo) if getattr(self, "_viejo", "") else ""), "bad" if rs else "ok")
            en_hilo(trabajo, fin)

        def al_reprocesador(self):                       # nuevo v1.5: de Consecutivos al Reprocesador de tramas
            if not self.res_consec:
                pintar(self.l_consec, "Primero «Conciliar».", "warn")
                return
            H = self.res_consec["hallazgos"]
            filas = sorted({i.row() for i in self.t_consec.selectedIndexes()})
            elegidos = [H[r] for r in filas if r < len(H)] or \
                [x for x in H if x["tipo"] in ("POR REPROCESAR", "SIN NUMERO", "PENDIENTE")]
            folios = [f.strip() for x in elegidos for f in str(x.get("id_externo") or "").split(",") if f.strip()]
            if not folios:
                pintar(self.l_consec, "No hay folios para reprocesar (elige filas con folio: error, sin número o pendiente).", "warn")
                return
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reprocesador_tramas.py")
            if not os.path.isfile(script):
                pintar(self.l_consec, "Falta reprocesador_tramas.py junto al Diagnóstico.", "bad")
                return
            enc = dict(campo="id_externo", valores=list(dict.fromkeys(folios)), base="sat_logging", tabla="dbo.log_tramas_flip",
                       origen="Diagnóstico · Consecutivos", creado=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            ruta = SS.ruta("reprocesador_encargo.json") if SS else os.path.join(os.path.dirname(script), "reprocesador_encargo.json")
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump(enc, f, ensure_ascii=False, indent=1)
            import subprocess
            orden = ([sys.executable, "--ejecutar", script] if getattr(sys, "frozen", False) else [sys.executable, script])
            subprocess.Popen(orden + ["--encargo", ruta], cwd=os.path.dirname(script),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            pintar(self.l_consec, "Reprocesador abierto con %d folio(s): se buscan apenas conecte. Revisa y envía desde allá "
                                  "(protege los secuenciales y avisa posibles duplicados)." % len(enc["valores"]), "ok")

        def cargar_logs(self):                           # nuevo v1.5 (cargar_logs_bd.py)
            from PySide6.QtWidgets import QMessageBox
            try:
                c = self._conn()
                import cargar_logs_bd as CL
            except (ValueError, ImportError) as ex:
                pintar(self.l_consec, str(ex), "warn")
                return
            if not CL.es_local(c["servidor"]):
                pintar(self.l_consec, "%s no es de este equipo: la carga de logs es solo para el laboratorio." % c["servidor"], "bad")
                return
            rutas, _ = QFileDialog.getOpenFileNames(self, "Logs del OFIS Adapter", "", "Logs (*.log *.txt);;Todos (*)")
            if not rutas:
                return
            filas, resumen = CL.filas_de_logs(rutas)
            if QMessageBox.question(self, "Cargar logs", "Se van a insertar hasta %d folio(s) en %s.%s de %s:\n\n%s\n\n"
                                    "Lo que ya esté (mismo id_externo y fecha) se salta. ¿Seguir?" % (
                                        len(filas), CL.BASE, CL.TABLA, c["servidor"],
                                        "\n".join("%s: %d" % kv for kv in resumen.items()))) != QMessageBox.StandardButton.Yes:
                return
            pintar(self.l_consec, "Cargando %d folio(s)..." % len(filas), "muted")

            def fin(r, err):
                if err:
                    pintar(self.l_consec, "No se pudo cargar: %s" % err, "bad")
                    return
                pintar(self.l_consec, "Insertadas %d · ya estaban %d. Ahora «Conciliar» o «Conectar y revisar todo»." % (
                    r["insertadas"], r["saltadas"]), "ok")
            en_hilo(lambda: CL.cargar(c, rutas, aviso=lambda t: None), fin)

        def quitar_carga(self):                          # nuevo v1.5
            from PySide6.QtWidgets import QMessageBox
            try:
                c = self._conn()
                import cargar_logs_bd as CL
            except (ValueError, ImportError) as ex:
                pintar(self.l_consec, str(ex), "warn")
                return
            if QMessageBox.question(self, "Quitar la carga", "Se borran de %s.%s las filas que se cargaron desde logs "
                                    "(detalle_proceso con [carga_log]). ¿Seguir?" % (CL.BASE, CL.TABLA)) != QMessageBox.StandardButton.Yes:
                return
            en_hilo(lambda: CL.borrar(c), lambda n, err: pintar(self.l_consec, ("Borradas %d fila(s)." % n) if not err
                                                                else "No se pudo: %s" % err, "bad" if err else "ok"))

        def guardar_plan(self):
            if not self.res_consec or not self.res_consec["plan"]:
                self.estado("No hay folios para el lote.", "warn")
                return
            defecto = SS.ruta("lista_lote_%s.txt" % datetime.now().strftime("%Y%m%d_%H%M")) if SS else "lista_lote.txt"
            r, _ = QFileDialog.getSaveFileName(self, "Lista para 'Reproceso en lote'", defecto, "Texto (*.txt)")
            if r:
                with open(r, "w", encoding="utf-8") as f:
                    f.write(self.CN.texto_plan(self.res_consec["plan"]))
                sin_id = sum(1 for p in self.res_consec["plan"] if not p[2])
                self.estado("Guardada %s · %d folio(s)%s. Cárgala en el Extractor RX > Reproceso en lote." % (
                    r, len(self.res_consec["plan"]), " · %d sin IdRequerimiento" % sin_id if sin_id else ""), "ok")

        def csv_consec(self):
            if not self.res_consec:
                return
            r, _ = QFileDialog.getSaveFileName(self, "Guardar CSV", "conciliacion.csv", "CSV (*.csv)")
            if r:
                import csv
                with open(r, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.DictWriter(f, ("nivel", "tipo", "serie", "numero", "id_externo", "detalle"), delimiter=";")
                    w.writeheader()
                    w.writerows(self.res_consec["hallazgos"])
                self.estado("Guardado %s" % r, "ok")

        def leer_cols_rech(self):
            try:
                c = self._conn()
            except ValueError as ex:
                pintar(self.l_rech, str(ex), "warn")
                return

            def fin(cols, err):
                if err:
                    pintar(self.l_rech, "Error: %s" % err, "bad")
                    return
                adiv = self.CN.columnas_guardadas(cols) or self.CN.adivinar_columnas(cols)
                for rol, cb in self.cb_rech.items():
                    cb.clear()
                    cb.addItems(["—"] + cols)
                    if adiv.get(rol):
                        cb.setCurrentText(adiv[rol])
                pintar(self.l_rech, "%d columnas: %s" % (len(cols), ", ".join(cols)), "muted")
            en_hilo(lambda: self.CN.columnas_rechazos(c), fin)

        def agrupar_rech(self):
            try:
                c = self._conn()
            except ValueError as ex:
                pintar(self.l_rech, str(ex), "warn")
                return
            cols = {r: cb.currentText() for r, cb in self.cb_rech.items() if cb.currentText() not in ("", "—")}
            if not cols:
                cols = None
            dias = self._dias()
            CN = self.CN

            def trabajo():
                if cols:
                    CN.guardar_columnas(cols)                    # nuevo v1.3: el chequeo integral las vuelve a usar
                cc = cols or CN.columnas_guardadas() or CN.adivinar_columnas(CN.columnas_rechazos(c))
                g = CN.agrupar_rechazos(CN.leer_rechazos(c, cc, dias))
                if SS:
                    CN.radar_bd(g, SS.ruta("radar_bd.json"))
                return g

            def fin(g, err):
                if err:
                    pintar(self.l_rech, "Error: %s" % err, "bad")
                    return
                self.t_rech.setRowCount(len(g))
                for i, x in enumerate(g):
                    for j, val in enumerate((x["emisor"], x["codigo"], x["cantidad"], x["ultimo"], x["ejemplo"], x["causa"], x["accion"])):
                        self.t_rech.setItem(i, j, celda(val))
                pintar(self.l_rech, "%d rechazo(s) en %d grupo(s) · %s · quedó en el radar del Centro" % (
                    sum(x["cantidad"] for x in g), len(g), txt_dias(dias)), "warn" if g else "ok")
            en_hilo(trabajo, fin)

        # ------------------------------------------------------------ 2 · API
        def _tab_api(self):
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 4, 0, 0)
            v.setSpacing(12)
            c1, l1 = tarjeta("Conexión (Basic; usuario y clave solo en memoria)")
            self.e_url = QLineEdit("http://localhost:9040")
            self.e_url.setMinimumWidth(280)
            self.e_url.setToolTip("ApiClient (Satcom.Client). Testing: https://webapi-testing.mysatcomla.com")
            self.e_usr = QLineEdit()
            self.e_usr.setPlaceholderText("usuario")
            self.e_cla = QLineEdit()
            self.e_cla.setPlaceholderText("clave")
            self.e_cla.setEchoMode(QLineEdit.EchoMode.Password)
            l1.addWidget(flujo(par("URL", self.e_url), par("Usuario", self.e_usr), par("Clave", self.e_cla),
                               boton("Tomar del config", "plano", self.tomar_config,
                                     "ApiClientUrl + UsuarioAPI / ClaveAPI del config revisado en la pestaña 1")))
            v.addWidget(c1)
            c2, l2 = tarjeta("Que consultar")
            self.r_ids = QRadioButton("Por IdComprobante")
            self.r_fechas = QRadioButton("Por fechas")
            self.r_ids.setChecked(True)
            g = QButtonGroup(self)
            g.addButton(self.r_ids)
            g.addButton(self.r_fechas)
            self.e_ids = editor(70)
            self.e_ids.setPlaceholderText("IdComprobante (o IdComprobanteSAT) separados por coma, espacio o salto de línea")
            self.d_desde, self.d_hasta = QDateEdit(QDate.currentDate()), QDateEdit(QDate.currentDate())
            for d in (self.d_desde, self.d_hasta):
                d.setCalendarPopup(True)
                d.setDisplayFormat("dd/MM/yyyy")
            l2.addWidget(flujo(self.r_ids, self.r_fechas, par("Desde", self.d_desde), par("Hasta", self.d_hasta)))
            l2.addWidget(self.e_ids)
            l2.addWidget(flujo(boton("Consultar", "primario", self.consultar),
                               boton("Copiar como PowerShell", "plano", self.copiar_ps,
                                     "La misma consulta por IdComprobante para correr en el servidor (pide la clave)")))
            v.addWidget(c2)
            c3, l3 = tarjeta("Resultado")
            self.l_api = etiqueta("")
            l3.addWidget(self.l_api)
            self.t_api = tabla(("IdComprobante", "Estatus", "NumComprobante"), (150, 160, 200))
            self.t_api.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            self.t_api.setMinimumHeight(260)
            l3.addWidget(self.t_api, 1)
            l3.addWidget(flujo(boton("Descargar XML autorizado", "secundario", lambda: self.descargar(False),
                                     "De las filas seleccionadas (o todas si no hay selección)"),
                               boton("Descargar PDF", "secundario", lambda: self.descargar(True)),
                               boton("Copiar tabla", "plano", self.copiar_tabla)))
            v.addWidget(c3, 1)
            return w

        def tomar_config(self):
            if not self.llaves:
                self.tabs.setCurrentIndex(0)
                pintar(self.l_resumen, "Primero revisa un mySatcom.config.", "warn")
                return
            low = {k.lower(): v[0] for k, v in self.llaves.items()}
            url = low.get("apiclienturl") or low.get("apiurl") or ""
            if url:
                self.e_url.setText(url.rstrip("/"))
            if self.cred_cfg:
                self.e_usr.setText(self.cred_cfg[0])
                self.e_cla.setText(self.cred_cfg[1])
            pintar(self.l_api, "Datos tomados del config (en memoria, no se guardan).", "ok")

        def _cliente(self):
            if not (self.e_url.text().strip() and self.e_usr.text().strip() and self.e_cla.text()):
                pintar(self.l_api, "Completa URL, usuario y clave.", "warn")
                return None
            return ClienteSatcom(self.e_url.text().strip(), self.e_usr.text().strip(), self.e_cla.text())

        def consultar(self):
            cli = self._cliente()
            if not cli:
                return
            if self.r_ids.isChecked():
                ids = separar(self.e_ids.toPlainText())
                if not ids:
                    pintar(self.l_api, "Escribe al menos un IdComprobante.", "warn")
                    return
                trabajo = lambda: cli.por_ids(ids)
            else:
                d1, d2 = self.d_desde.date().toPython(), self.d_hasta.date().toPython()
                if d1 > d2:
                    pintar(self.l_api, "'Desde' es posterior a 'Hasta'.", "warn")
                    return
                trabajo = lambda: cli.por_fechas(d1, d2)
            pintar(self.l_api, "Consultando...")

            def fin(res, err):
                if err:
                    pintar(self.l_api, str(err), "bad")
                    return
                self._pintar_api(res or [])
            en_hilo(trabajo, fin)

        def _pintar_api(self, lista):
            fijas = ["IdComprobante", "Estatus", "NumComprobante"]
            extra = []
            for d in lista:
                for k in (d or {}):
                    if k.lower() not in {x.lower() for x in fijas + extra} and not isinstance(d[k], (dict, list)) \
                            and k.lower() not in ("archivo", "xmlautorizado"):
                        extra.append(k)
            cols = fijas + extra[:12]
            self.t_api.setColumnCount(len(cols))
            self.t_api.setHorizontalHeaderLabels(cols)
            self.t_api.setRowCount(len(lista))
            for r, d in enumerate(lista):
                est = str(_campo(d, "Estatus", "") or "")
                tono = "ok" if re.search(r"autoriz|aprob|acept", est, re.I) else \
                    ("bad" if re.search(r"rechaz|error|devuel|no autoriz", est, re.I) else None)
                for c, k in enumerate(cols):
                    self.t_api.setItem(r, c, celda(_campo(d, k, ""), tono if k == "Estatus" else None))
            self.datos_api = lista
            pintar(self.l_api, f"{len(lista)} comprobante(s)" if lista else
                   "El API no devolvio registros para lo consultado (arreglo vacío).", "ok" if lista else "warn")

        def _ids_tabla(self):
            filas = sorted({i.row() for i in self.t_api.selectedIndexes()}) or list(range(self.t_api.rowCount()))
            return [self.t_api.item(r, 0).text() for r in filas if self.t_api.item(r, 0) and self.t_api.item(r, 0).text()]

        def descargar(self, pdf):
            cli = self._cliente()
            ids = self._ids_tabla() if self.t_api.rowCount() else separar(self.e_ids.toPlainText())
            if not cli or not ids:
                if cli:
                    pintar(self.l_api, "Consulta primero o escribe los IdComprobante.", "warn")
                return
            carpeta = QFileDialog.getExistingDirectory(self, "Carpeta destino", os.path.expanduser("~/Downloads"))
            if not carpeta:
                return
            pintar(self.l_api, f"Descargando {len(ids)} {'PDF' if pdf else 'XML'}...")

            def trabajo():
                out = []
                for i in ids:
                    try:
                        rutas, msg = guardar_archivo(cli.archivo(i, pdf), carpeta, i, pdf)
                        out.append((i, bool(rutas), msg, rutas))
                    except Exception as ex:
                        out.append((i, False, str(ex), []))
                return out

            def fin(res, err):
                if err:
                    pintar(self.l_api, str(err), "bad")
                    return
                ok = sum(1 for x in res if x[1])
                malos = [f"{i}: {m}" for i, b, m, _ in res if not b]
                pintar(self.l_api, f"{ok} de {len(res)} guardado(s) en {carpeta}" +
                       (" · " + " | ".join(malos[:3]) if malos else ""), "ok" if not malos else "warn")
                self.avisar(f"{ok} archivo(s) guardado(s)", "bien" if ok else "alerta")
            en_hilo(trabajo, fin)

        def copiar_ps(self):
            ids = separar(self.e_ids.toPlainText()) or self._ids_tabla()
            if not ids:
                pintar(self.l_api, "Escribe los IdComprobante.", "warn")
                return
            QApplication.clipboard().setText(powershell_consulta(self.e_url.text().strip(), ids))
            pintar(self.l_api, "PowerShell copiado (pide usuario y clave al correrlo; no lleva la clave).", "ok")

        def copiar_tabla(self):
            t = self.t_api
            filas = ["\t".join(t.horizontalHeaderItem(c).text() for c in range(t.columnCount()))]
            for r in range(t.rowCount()):
                filas.append("\t".join((t.item(r, c).text() if t.item(r, c) else "") for c in range(t.columnCount())))
            QApplication.clipboard().setText("\n".join(filas))
            self.avisar("Tabla copiada (se pega en Excel)")

        # ------------------------------------------------------------ 3 · SQL
        def _tab_sql(self):
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 4, 0, 0)
            v.setSpacing(12)
            c1, l1 = tarjeta("Reproceso en fiscalDB.TRANSACCION_FE (POS / autofacturador)")
            l1.addWidget(etiqueta("Pone los documentos en cola de reproceso (TF_ESTADO = -1). El script revisa primero, "
                                  "usa transaccion y deja el COMMIT a mano. Estados: 0 OK · 1 error · -1 pendiente.", "suave"))
            self.e_docs = editor(64)
            self.e_docs.setPlaceholderText("TF_NUMERO_DOCUMENTO separados por coma, espacio o salto de línea")
            self.chk_err = QCheckBox("Solo los que estan en error (TF_ESTADO = 1)")
            self.chk_err.setChecked(True)
            self.chk_err.setToolTip("Evita volver a enviar uno que ya quedo OK")
            l1.addWidget(self.e_docs)
            l1.addWidget(flujo(self.chk_err, boton("Generar", "primario", self.gen_fiscal)))
            v.addWidget(c1)
            c2, l2 = tarjeta("Ver la definicion de un SP del log / reproceso")
            self.c_base = QComboBox()
            self.c_base.setEditable(True)
            self.c_base.addItems(["sat_comprobante", "sat_logging", "sat_catalogo"])
            self.c_sp = QComboBox()
            self.c_sp.setEditable(True)
            self.c_sp.addItems(list(SPS_LOG))
            self.c_sp.setMinimumContentsLength(34)
            l2.addWidget(flujo(par("Base", self.c_base), par("SP", self.c_sp), boton("Generar", "secundario", self.gen_sp)))
            v.addWidget(c2)
            c3, l3 = tarjeta("Script")
            self.e_sql = editor()
            self.e_sql.setMinimumHeight(200)
            l3.addWidget(self.e_sql, 1)
            l3.addWidget(flujo(boton("Copiar", "secundario", self.copiar_sql),
                               boton("Guardar .sql...", "plano", self.guardar_sql)))
            v.addWidget(c3, 1)
            return w

        def gen_fiscal(self):
            docs = separar(self.e_docs.toPlainText())
            if not docs:
                self.estado("Escribe al menos un TF_NUMERO_DOCUMENTO.", "warn")
                return
            self.e_sql.setPlainText(sql_reproceso_fiscaldb(docs, self.chk_err.isChecked()))
            self.estado(f"Script para {len(docs)} documento(s). Revisa el SELECT y el conteo antes del COMMIT.", "ok")

        def gen_sp(self):
            self.e_sql.setPlainText(sql_ver_sp(self.c_base.currentText(), self.c_sp.currentText()))

        def copiar_sql(self):
            QApplication.clipboard().setText(self.e_sql.toPlainText())
            self.avisar("Script copiado")

        def guardar_sql(self):
            ruta, _ = QFileDialog.getSaveFileName(self, "Guardar script", "reproceso.sql", "SQL (*.sql)")
            if ruta:
                with open(ruta, "w", encoding="utf-8") as f:
                    f.write(self.e_sql.toPlainText())
                self.estado(f"Guardado {ruta}", "ok")

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    if ST:
        ST.preparar(app)
        app.setStyleSheet(ST.hoja(QSS, ST.TEMA))
    v = Ventana()
    if pulso:                                            # nuevo: --pulso abre la pestaña 0 (ya es la primera)
        v.tabs.setCurrentIndex(0)
    if ST:
        ST.pulir(v, tema=T)
    v.showMaximized()                                    # siempre lo mas grande posible (se ve la barra de tareas)
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Diagnóstico de instalaciones mySatcom.")
    ap.add_argument("--revisar", metavar="CONFIG", help="revisa un mySatcom.config por consola y sale")
    ap.add_argument("--pulso", action="store_true", help="abre en la pestaña Pulso del servidor")          # nuevo
    ap.add_argument("--pulso-script", metavar="RAIZ", nargs="?", const="", help="imprime el script del pulso y sale")   # nuevo
    a = ap.parse_args(argv)
    if a.pulso_script is not None:                       # nuevo
        print(script_pulso(a.pulso_script))
        return 0
    if a.revisar:
        try:                                             # cambio v1.8.2: ruta mala o XML dañado -> mensaje, no traceback
            H, llaves = revisar_config(leer_config(a.revisar))
        except (OSError, ET.ParseError) as ex:
            print("No se pudo leer %s: %s" % (a.revisar, ex))
            return 1
        for h in H:
            print("%-6s %-10s %-24s %s" % (h.nivel, h.grupo, h.llave[:24], h.mensaje))
        return 1 if any(h.nivel == "ERROR" for h in H) else 0
    try:
        gui(pulso=a.pulso)                                # cambio: --pulso
    except ImportError:
        print("Falta la libreria de la interfaz:  pip install PySide6-Essentials")
        return 1
    return 0


if __name__ == "__main__":
    try:                                                 # acceso con clave (no abre sin ella)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Diagnóstico mySatcom")
    sys.exit(main())
