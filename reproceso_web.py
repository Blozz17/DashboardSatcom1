#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reproceso_web.py - Reproceso por la web de mySatcom (Centro de herramientas SatcomLa).

Automatiza lo que se hace a mano con un ticket de "facturas a reprocesar" (visto en Bolivia, HLTA Los Tajibos):
    1. Entra a la web de mySatcom (usuario y clave solo en memoria) y elige el emisor.
    2. Por cada número del ticket (Excel o lista pegada): Comprobantes emitidos > filtro por número.
       De las filas que salen toma la que NO está autorizada (si hay varias, cruza total y NIT del ticket).
    3. Lee el Detalle Reporte del comprobante: el último AutTrib_Respuesta / Validacion_Error (p. ej.
       "RECHAZADA1013: EL CALCULO DEL MONTO TOTAL ES ERRONEO").
    4. Decide:
         - solo CUF/CUFD (1002/1003) o timeout del SIN  -> Reproceso (Opciones masivas): mySatcom los regenera.
         - error de contenido (1013, 1018, ...)          -> baja el DTO, lo corrige con el Doctor de tramas
                                                            (mismas reglas: descuento, combo, Cuf/Cufd vacíos),
                                                            sella FechaEmision con la hora de Bolivia JUSTO antes
                                                            de subir (el SIN da 3 minutos), lo carga y lo reprocesa.
         - error que el Doctor no sabe corregir          -> queda "manual" con el DTO y el diagnóstico guardados.
    5. Vuelve a consultar el estado y deja el resultado, el original, el corregido y el diff en la carpeta
       del lote (y en el incidente abierto, si hay).

Las direcciones de la web (buscar, detalle, descargar, cargar, reprocesar) NO están escritas en el código:
salen de una "receta" que se arma una sola vez desde un HAR de Chrome (F12 > Network > Export HAR) grabado
mientras se hace un caso a mano. Del HAR se guardan solo URLs y nombres de campos: nunca la clave ni cookies.
Todas las webs (testing, www5, colombia, Bolivia) son la misma aplicación: la receta aprendida en una sirve en las
otras. Lo mejor es grabarla completa en testing.mysatcomla.com, donde cargar y reprocesar no toca facturas reales.

Modo por defecto = ENSAYO: busca, lee errores, baja y corrige, pero no sube ni reprocesa. Para enviar hay que
marcar "Subir y reprocesar" y no tener el candado de solo lectura del Centro de herramientas.

Uso:
    python reproceso_web.py                                   ventana
    python reproceso_web.py --har caso.har --numero 27349     arma la receta desde el HAR
    python reproceso_web.py --ticket revision.xlsx --usuario X [--aplicar]
"""
import argparse
import getpass
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import OrderedDict
from datetime import datetime
from html.parser import HTMLParser
import html as html_lib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import doctor_tramas as DR                               # mismas correcciones que el Doctor

try:
    import satcom_sesion as SS
except Exception:
    SS = None
try:
    import satcom_theme as ST
except Exception:
    ST = None
try:
    import avisos_ui as AV                               # n32: el bloqueo se ve con el estilo común
except Exception:
    AV = None

VERSION = "2.7.1"  # cambio 2.7.1 (11/12): «Solo descargar» deja todos los DTO en una misma carpeta (el Doctor la lee entera). v2.7:casilla «Solo descargar los DTO XML» (busca y baja, sin corregir ni subir) y rangos al pegar números (244046..78). v2.6: casilla opcional «Borrar el IdRequerimiento» (desmarcada; sube el DTO con ese campo vacío). Antes v2.5: doble autenticación (código de Authenticator que pide el portal, se pregunta en la ventana)
# cambio 07/12/2026: "Factura no tiene Detalles" (SP de detalles roto en el origen) ya no propone
# corregir ni deja subir un DTO sin líneas: dice la causa y los pasos; la lista (Excel, pegados o rechazados de la web)
# se ve en la tabla con casillas para elegir cuáles ejecutar; al cargar una lista nueva se desmarca "Subir y reprocesar"
# cambio v2.3: lee el texto real de "Consulte el detalle" (DetalleEventoTexto) y deja en manual las fallas de
# configuración (firma .p12, licencia, XSLT, secuencial, SP); abre aunque lo lancen desde otra carpeta (revisión 27/11/2026)
# cambio v2.2: lee de verdad el Detalle Reporte (probado en el lab), no reenvía RecibidoAut, busca rechazados sin ticket
# cambio v2.1: no reenvía lo que el ente ya tiene o procesa (catálogo del Doctor 1.13)

ESPERA = 120                                             # segundos por pedido HTTP (cambio v1.6: Bolivia con intermitencia)
MINUTOS_SIN = 3                                          # Bolivia: el SIN acepta FechaEmision de hasta 3 min atrás
RE_AUTORIZADO = re.compile(r"^\s*(autoriz|aceptad|procesad|ok\b|true\b|1\b)", re.I)
RE_ERROR = re.compile(r"rechaz|noautoriz|no autoriz|error|devuel|observ|false\b", re.I)
# Errores que se arreglan con solo reprocesar (mySatcom recalcula CUF/CUFD y reintenta con el SIN)
RE_SOLO_REPROCESO = re.compile(r"\b100[239]\b|CUFD?\b.{0,40}INVALID|timed out|tiempo de espera|desconexi[oó]n|"
                               r"ErrorConexion|no se pudo conectar|servicio no disponible", re.I)
EVENTOS_ERROR = re.compile(r"AutTrib_Respuesta|Validacion_Error|Error|Rechaz", re.I)
# nuevo v2.2: el ente ya tiene el documento ("RecibidoAut", "Recibido por el autorizador"): NO se reenvía. En Colombia
# reenviarlo regenera el CUFE (visto en el lab 27/11: cambió dos veces).
RE_RECIBIDO = re.compile(r"^\s*recibid|recibido\s+por\s+el\s+autoriz", re.I)
# nuevo v2.2: la grilla GridEventos trae el evento como número; los nombres salen de la columna Evento de su página.
# Respaldo con los vistos en mySatcom 6.5.3 (lab 27/11/2026).
EVENTOS_CODIGO = {17: "AutTrib_Respuesta", 23: "Validacion_Error", 26: "Proceso_Error"}
# nuevo v2.3: el Mensaje "Consulte el detalle->" es un popover; el texto real viene en DetalleEventoTexto (lab 27/11/2026)
RE_VER_DETALLE = re.compile(r"^\s*consult[ae]\s+(el\s+)?detalle", re.I)
# nuevo v2.3: problema del certificado del emisor (FE160001 del lab: "No es posible leer la firma electronica ... .p12").
# Completa a requiere_config del Doctor. No se arregla tocando el DTO: queda manual.
RE_FIRMA = re.compile(r"firma\s+electr[oó]nica|leer\s+la\s+firma|certificado\s+(digital|vencido|expirado|inv[aá]lido)|"
                      r"\.p12\b|\.pfx\b|keystore", re.I)
# nuevo v2.4 (Colombia 2193, 05/12/2026): "[Error 1): Factura no tiene Detalles Numero ...". mySatcom recibió el
# requerimiento sin líneas: el SP que arma los detalles en el servidor del cliente no devolvió nada. Quitar los campos
# de reproceso y reenviar sube la misma factura vacía: no se corrige aquí, se avisa la causa y qué hacer.
RE_SIN_DETALLES = re.compile(r"no\s+tiene\s+detalles?|sin\s+detalles|lista\s+sin\s+elementos\s*\(\s*detalle", re.I)
SIN_DETALLES = "SIN DETALLES"
FIX_EXCLUIDOS = {"bo_descuento_lineas"}                  # respaldo manual (cambio v1.8: "reproceso" sí aplica: un DTO
                                                         # con EstadoComprobante=ConexionOffline vuelve a contingencia)


# --------------------------------------------------------------------------
# Receta: de un HAR de Chrome a las direcciones de la web (sin claves)
# --------------------------------------------------------------------------
def ruta_receta():
    if SS:
        try:
            return SS.ruta("receta_web.json")
        except Exception:
            pass
    return os.path.join(os.path.dirname(os.path.abspath(sys.argv[0] or __file__)), "receta_web.json")


def cargar_recetas():
    try:
        with open(ruta_receta(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


PASOS = ("login", "buscar", "eventos", "descargar", "cargar", "reprocesar")
PASOS_ENSAYO = ("login", "buscar", "descargar")         # cambio v1.4: los eventos se leen también de la página

# nuevo v1.2: instancias de la web de mySatcom. Es la misma aplicación: la receta aprendida en una (mejor en testing,
# donde se puede grabar la carga y el reproceso sin tocar facturas reales) sirve en las demás. Se guardan en
# servidores_web.json (editable): esto es solo la lista inicial.
SERVIDORES_INICIALES = OrderedDict([
    ("Testing Satcom", "https://testing.mysatcomla.com"),
    ("WWW5 (varios países)", "https://www5.mysatcomla.com"),
    ("Colombia", "https://colombia.mysatcomla.com"),
    ("Bolivia", {"url": "http://129.80.150.193", "pais": "591"}),  # v1.6: también pide el país (video 27/11/2026)
])


def _srv(v):
    """Entrada de servidores_web.json: 'url' o {"url", "pais"}. Devuelve (url, pais)."""
    return (v.get("url", ""), str(v.get("pais") or "")) if isinstance(v, dict) else (v, "")


def pais_servidor(base):
    """Código de país por defecto del servidor (el del archivo y, si no lo trae, el de la lista inicial)."""
    for lista in (servidores(), SERVIDORES_INICIALES):
        for v in lista.values():
            u, p = _srv(v)
            if u and _base(u) == _base(base) and p:
                return p
    return ""


# nuevo v1.7: acceso recordado por servidor. La clave va cifrada con DPAPI (solo tu usuario de Windows en este equipo
# la puede leer); si DPAPI no está disponible NO se guarda. claves_web.json no viaja en las evidencias y se borra al
# "Sanitizar y salir" de una sesión portable.
def ruta_claves():
    return os.path.join(os.path.dirname(ruta_receta()), "claves_web.json")


def _claves():
    try:
        with open(ruta_claves(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _dpapi(datos, cifrar):
    """CryptProtectData / CryptUnprotectData del usuario actual de Windows (igual que el Reprocesador)."""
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


def cifrar(clave):
    """'dpapi:...' o '' si no hay DPAPI (fuera de Windows no se guarda)."""
    import base64
    if not clave or not sys.platform.startswith("win"):
        return ""
    try:
        return "dpapi:" + base64.b64encode(_dpapi(clave.encode("utf-8"), True)).decode()
    except Exception:
        return ""


def descifrar(valor):
    import base64
    try:
        return _dpapi(base64.b64decode(valor[6:]), False).decode("utf-8") if str(valor).startswith("dpapi:") else ""
    except Exception:
        return ""


def guardar_acceso(base, usuario, clave, emisor="", pais=""):
    """True si quedó guardado (cifrado con DPAPI)."""
    cif = cifrar(clave) if clave else ""
    if clave and not cif.startswith("dpapi:"):
        return False
    d = _claves()
    d[_base(base)] = dict(usuario=usuario, clave=cif, emisor=emisor, pais=pais,
                          guardado=datetime.now().strftime("%Y-%m-%d %H:%M"))
    with open(ruta_claves(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    return True


def leer_acceso(base):
    """dict(usuario, clave, emisor, pais) recordado para el servidor, o {}."""
    a = dict(_claves().get(_base(base)) or {})
    if a.get("clave"):
        a["clave"] = descifrar(a["clave"])
    return a


def olvidar_acceso(base):
    d = _claves()
    if d.pop(_base(base), None) is not None:
        with open(ruta_claves(), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)


def ruta_servidores():
    return os.path.join(os.path.dirname(ruta_receta()), "servidores_web.json")


def servidores():
    """OrderedDict nombre -> base. Se crea con la lista inicial la primera vez."""
    try:
        with open(ruta_servidores(), encoding="utf-8") as f:
            d = json.load(f, object_pairs_hook=OrderedDict)
        if isinstance(d, dict) and d:
            return d
    except (OSError, ValueError):
        pass
    try:
        with open(ruta_servidores(), "w", encoding="utf-8") as f:
            json.dump(SERVIDORES_INICIALES, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return OrderedDict(SERVIDORES_INICIALES)


def _base(url):
    p = urllib.parse.urlsplit(url.strip() if "://" in url else "https://" + url.strip())
    return "%s://%s" % (p.scheme, p.netloc)


# nuevo v1.4: rutas de la aplicación mySatcom, sacadas del HAR de testing (27/11/2026) y del JavaScript de su página
# de Comprobantes. No son de un país ni de un cliente: es la misma web en testing, www5, colombia y Bolivia.
# Lo que no se ha visto todavía (eventos del Detalle Reporte y la carga del XML) se aprende de un HAR.
RECETA_MYSATCOM = {
    "origen": "aplicación mySatcom (visto en testing 27/11/2026)",
    "formato_fecha": "%d/%m/%Y",
    "login": {"pagina": "/Ingreso/ADMIN", "post": "/Ingreso/ADMIN", "campo_usuario": "Usuario",
              "campo_clave": "Password", "extras": {"Emisores": "ADMIN", "NemonicoEmisor": "ADMIN"}},
    "navegar": [{"metodo": "POST", "url": "/?Pais={pais}"},                        # solo en webs con varios países
                {"metodo": "POST", "url": "/Home/IndexEmisor?idEmisor={emisor}"},
                {"metodo": "GET", "url": "/Facturacion/Comprobantes?IdEmisor={emisor}", "leer_pais": True}],
    # el rango de fechas queda en la sesión (ObtenerComrpobantes) y la grilla se lee con FiltrarComrpobantes
    "consulta": {"metodo": "POST", "url": "/Facturacion/Comprobantes/ObtenerComrpobantes",
                 "multipart": {"MinFechaConsulta": "{desde}", "MaxFechaConsulta": "{hasta}", "IdEmisor": "{emisor}",
                               "Pais": "{pais_nombre}", "ConsultaAvanzada": "false", "EsConsultaBitacora": "true"}},
    "buscar": {"metodo": "POST", "url": "/Facturacion/Comprobantes/FiltrarComrpobantes?IdEmisor={emisor}",
               "cuerpo": "sort=&page=1&pageSize=2000&group=&filter=", "tipo": "application/x-www-form-urlencoded",
               "lista": ["Data"],
               "campos": {"id": "GetIdComprobante", "numero": "NumComprobante", "estado": "GetInfo",
                          "estado_regex": r"Estado:\s*([^\r\n]+)", "total": "TotalComprobante",
                          "cliente_id": "IdentificacionCliente", "fecha": "FechaEmision"}},
    "detalle_pagina": "/Facturacion/Comprobantes/DetalleReporte?idComprobante={id}",
    # nuevo v2.2: la grilla de eventos del Detalle Reporte se carga aparte (AJAX de Kendo); visto en el lab 27/11/2026
    "eventos": {"metodo": "POST", "url": "/Facturacion/Comprobantes/ConsultarEstadoComprobante?idComprobante={id}&tipoEvento=Emision",
                "cuerpo": "sort=&page=1&pageSize=100&group=&filter=", "tipo": "application/x-www-form-urlencoded",
                "lista": ["Data"], "campos": {"evento": "Evento", "mensaje": "Mensaje", "hora": "Hora",
                                              "detalle": "DetalleEventoTexto"}},   # nuevo v2.3: el texto real del error
    # ventana "Cargar comprobantes" (CargarComprobantesFTP): Dropzone con paramName "file" y uploadMultiple, que
    # manda file[0], file[1]... a CargarComprobanteFTP y responde {EstadoProceso, Mensaje} ("ID Proceso ...")
    "cargar": {"url": "/Facturacion/Comprobantes/CargarComprobanteFTP", "campo_archivo": "file[0]", "extras": {},
               "respuesta": {"ok": "EstadoProceso", "mensaje": "Mensaje"}},
    "descargar": {"metodo": "GET", "url": "/Facturacion/Comprobantes/DescargarTramaDto?id={id}"},
    # la web elige el reproceso según el país del emisor (ReprocesoMasivo): Bolivia usa ReprocesarBOGrid con la casilla
    # "enviar información adicional" (reprocesoBO); el resto, Reprocesar
    "reprocesar": {"metodo": "POST", "url": "/Facturacion/Comprobantes/Reprocesar", "cuerpo": "listIds={id}",
                   "tipo": "application/x-www-form-urlencoded",
                   "por_pais": {"Bolivia": {"url": "/Facturacion/Comprobantes/ReprocesarBOGrid",
                                            "cuerpo": "listIds={id}&reprocesoBO=false"}}},
}
_RUTA = lambda r, p: urllib.parse.urlsplit(((r.get(p) or {}).get("post") if p == "login" else
                                            (r.get(p) or {}).get("url")) or "").path.lower()


def receta_para(base, recetas=None):
    """Receta para un servidor: las rutas de la aplicación + lo aprendido de HAR (eventos, carga). Si el HAR de ESTE
    servidor muestra rutas distintas (otra versión de la web), mandan las del HAR. Devuelve (receta, de_donde):
    de_donde dice de qué otro servidor se tomaron pasos aprendidos ('' si ninguno)."""
    import copy
    base = _base(base)
    recetas = cargar_recetas() if recetas is None else recetas
    r = copy.deepcopy(RECETA_MYSATCOM)
    propia = recetas.get(base) or {}
    distintas = [p for p in ("login", "buscar", "descargar") if propia.get(p) and _RUTA(propia, p) != _RUTA(r, p)]
    if distintas:                                        # otra versión: lo grabado aquí manda
        for k, v in propia.items():
            if v and k in PASOS + ("navegar", "formato_fecha"):
                r[k] = v
        r.pop("consulta", None)
    r["version_distinta"] = distintas
    prestada, pasos = "", []
    for p in ("eventos", "cargar"):
        if p in RECETA_MYSATCOM and not distintas:
            continue                                     # ya está en las rutas de la aplicación
        if propia.get(p):
            r[p] = propia[p]
            continue
        for k, o in recetas.items():
            if k != base and o.get(p) and not distintas:
                r[p], prestada = o[p], k
                pasos.append(p)
                break
    r.update(base=base, emisor=propia.get("emisor", ""), pais=propia.get("pais", ""), prestados=pasos,
             verificado=propia.get("verificado", ""))
    return r, prestada


def marcar_verificado(base):
    """La consulta (buscar + descargar con las rutas de la aplicación) funcionó en este servidor: es la misma versión."""
    todas = cargar_recetas()
    todas.setdefault(_base(base), {"base": _base(base)})["verificado"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        with open(ruta_receta(), "w", encoding="utf-8") as f:
            json.dump(todas, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def misma_version(base, recetas=None):
    """¿Se puede subir y reprocesar aquí? (ok, motivo). Sin pedir nada a la web: hace falta que en ESTE servidor ya
    haya funcionado la consulta con las rutas de la aplicación (una corrida de ensayo o 'Probar con autorizadas'), o
    que la carga haya sido grabada aquí mismo. Si la web es otra versión, la carga y el reproceso se graban aquí."""
    receta, de = receta_para(base, recetas)
    if receta.get("version_distinta"):
        if (cargar_recetas() if recetas is None else recetas).get(_base(base), {}).get("reprocesar"):
            return True, "otra versión de la web, con carga y reproceso grabados aquí"
        return False, ("Esta web es otra versión (cambian %s): la carga y el reproceso hay que grabarlos aquí en un caso "
                       "real." % ", ".join(receta["version_distinta"]))
    if not receta.get("verificado"):
        return False, ("Todavía no se ha comprobado esta web. Corre primero un ensayo (o 'Probar con autorizadas'): si "
                       "busca y descarga bien, es la misma versión y queda habilitado subir y reprocesar.")
    return True, "misma versión de la aplicación (consulta verificada %s)%s" % (
        receta["verificado"], "; carga aprendida en %s" % de if "cargar" in receta.get("prestados", []) else "")


def guardar_receta(receta):
    """Se aprende por partes (cambio v1.1): un HAR solo de consulta (login, buscar, detalle, descargar) y otro,
    en el próximo caso real, con la carga y el reproceso. Lo que el HAR nuevo no trae se conserva del anterior."""
    todas = cargar_recetas()
    vieja = todas.get(receta["base"]) or {}
    nueva = dict(receta)
    for k, v in vieja.items():
        if k not in nueva or not nueva[k]:
            nueva[k] = v
    todas[receta["base"]] = nueva
    with open(ruta_receta(), "w", encoding="utf-8") as f:
        json.dump(todas, f, ensure_ascii=False, indent=2)
    return ruta_receta()


def faltan(receta, aplicar=False):
    """Pasos que faltan en la receta para correr (ensayo: hasta descargar; aplicar: también cargar y reprocesar)."""
    necesarios = PASOS_ENSAYO + (("cargar", "reprocesar") if aplicar else ())
    return [p for p in necesarios if not receta.get(p)]


def _json(texto):
    try:
        return json.loads(texto)
    except (ValueError, TypeError):
        return None


def lista_en(obj, camino=()):
    """(camino, lista) de la primera lista de objetos dentro del JSON (Kendo: Data, data, Items...)."""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj[:5]):
            return list(camino), obj
        return None
    if isinstance(obj, dict):
        for k in sorted(obj, key=lambda k: (str(k).lower() not in ("data", "items", "rows", "lista", "result"), str(k))):
            r = lista_en(obj[k], camino + (k,))
            if r:
                return r
    return None


def seguir(obj, camino):
    for k in camino or ():
        obj = obj.get(k) if isinstance(obj, dict) else None
    return obj if isinstance(obj, list) else []


def _texto_resp(e):
    c = (e.get("response") or {}).get("content") or {}
    t = c.get("text") or ""
    if c.get("encoding") == "base64":
        import base64
        try:
            t = base64.b64decode(t).decode("utf-8", "replace")
        except (ValueError, TypeError):
            t = ""
    return t


def _cuerpo(e):
    pd = (e.get("request") or {}).get("postData") or {}
    return pd.get("mimeType", ""), pd.get("text") or "", pd.get("params") or []


def _plantilla(texto, valores):
    """Cambia los valores de muestra por {marcadores}, solo como valor entero (el emisor 4 no toca el 24 de una
    fecha). Los más largos primero (el id antes que el número)."""
    for v, marca in sorted(valores.items(), key=lambda x: -len(x[0])):
        if v:
            for forma in {urllib.parse.quote(v, safe=""), v}:
                texto = re.sub(r"(?<![\w%%])%s(?![\w])" % re.escape(forma), "{%s}" % marca, texto)
    return texto


def _ruta_url(url, base):
    return url[len(base):] if url.startswith(base) else url


def receta_de_har(har, numero="", id_comprobante="", emisor=""):
    """Arma la receta (dict) desde el HAR de un caso hecho a mano. Devuelve (receta, avisos).
    numero: el número que se buscó (p. ej. 27349). id/emisor se detectan solos de las URLs si no se dan."""
    entradas = har.get("log", {}).get("entries", []) if isinstance(har, dict) else []
    avisos = []
    if not entradas:
        raise ValueError("El HAR no trae pedidos (log.entries vacío). En Chrome: F12 > Network > Preserve log, "
                         "hacer el caso y luego clic derecho > Save all as HAR.")
    urls = [e["request"]["url"] for e in entradas if e.get("request", {}).get("url", "").startswith("http")]
    p = urllib.parse.urlsplit(urls[0])
    base = "%s://%s" % (p.scheme, p.netloc)
    todo = " ".join(urls)
    if not id_comprobante:
        m = re.search(r"(?:idComprobante|[?&]id)=(\d{12,})", todo, re.I)     # cambio v1.4: DescargarTramaDto?id=
        id_comprobante = m.group(1) if m else ""
    if not emisor:
        m = re.search(r"idEmisor=(\d+)", todo, re.I)
        emisor = m.group(1) if m else ""
    m = re.search(r"[?&](?:idPais|codPais|codigoPais|pais)=(\d+)", todo, re.I)    # nuevo v1.2: www5 pide el país
    pais = m.group(1) if m else ""
    r = OrderedDict(base=base, creada=datetime.now().strftime("%Y-%m-%d %H:%M"), version=VERSION, emisor=emisor, pais=pais)

    # ---- login: POST con un campo de clave (se guarda el nombre, nunca el valor)
    for e in entradas:
        rq = e["request"]
        mime, txt, params = _cuerpo(e)
        if rq["method"] != "POST":
            continue
        campos = params or ([dict(name=k, value=v) for k, v in urllib.parse.parse_qsl(txt)] if "urlencoded" in mime else [])
        clave = next((c["name"] for c in campos if re.search(r"pass|clave|contra|pwd", c["name"], re.I)), None)
        if not clave:
            continue
        usuario = next((c["name"] for c in campos if re.search(r"user|usuario|login|correo|mail|cuenta", c["name"], re.I)
                        and c["name"] != clave), None)
        extras = {c["name"]: urllib.parse.unquote_plus(c.get("value", "")) for c in campos
                  if c["name"] not in (clave, usuario) and not re.search(r"token|__", c["name"], re.I)}
        pagina = next((x["request"]["url"] for x in entradas if x["request"]["method"] == "GET"
                       and urllib.parse.urlsplit(x["request"]["url"]).path == urllib.parse.urlsplit(rq["url"]).path), rq["url"])
        r["login"] = dict(pagina=_ruta_url(pagina, base), post=_ruta_url(rq["url"], base), campo_usuario=usuario,
                          campo_clave=clave, extras=extras)
        break
    else:
        avisos.append("No se vio el login en el HAR (POST con campo de clave). Graba el HAR desde la pantalla de ingreso.")

    muestras = {id_comprobante: "id", emisor: "emisor", pais: "pais"}
    if numero:
        muestras[numero] = "numero"

    # ---- buscar: respuesta con una lista donde aparece el id (o el número) del comprobante
    for e in entradas:
        rq = e["request"]
        js = _json(_texto_resp(e))
        hallado = lista_en(js) if js is not None else None
        if not hallado:
            continue
        camino, filas = hallado
        plano = json.dumps(filas, ensure_ascii=False)
        if not ((id_comprobante and id_comprobante in plano) or (numero and numero in plano)):
            continue
        if any(re.fullmatch(r"mensaje|evento", k, re.I) for k in filas[0]):
            continue                                     # es la lista de eventos, no la búsqueda (EstadoEvento no cuenta)
        mime, txt, _ = _cuerpo(e)
        fila = next((f for f in filas if id_comprobante and id_comprobante in json.dumps(f)), filas[0])
        campos = dict(
            id=next((k for k, v in fila.items() if id_comprobante and str(v) == id_comprobante), None)
            or next((k for k in fila if re.fullmatch(r"id_?comprobante|idcomprobante|id", k, re.I)), None),
            numero=next((k for k, v in fila.items() if numero and numero in str(v) and "-" in str(v)), None)
            or next((k for k in fila if re.search(r"^comprobante$|numero", k, re.I)), None),
            estado=next((k for k in fila if re.search(r"estado", k, re.I) and not re.search(r"id", k, re.I)), None)
            or next((k for k in fila if re.search(r"estado", k, re.I)), None),
            total=next((k for k in fila if re.search(r"total", k, re.I)), None),
            cliente_id=next((k for k in fila if re.search(r"identifica|nit|ruc|documento", k, re.I)), None),
            fecha=next((k for k in fila if re.search(r"emision", k, re.I)), None))
        fechas = re.findall(r"\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}", urllib.parse.unquote_plus(rq["url"] + " " + txt))
        cuerpo, url = txt, _ruta_url(rq["url"], base)
        if len(fechas) >= 2:                             # primero las fechas: sus dígitos no deben tomarse por el emisor
            for f, marca in ((fechas[0], "desde"), (fechas[1], "hasta")):
                cuerpo = cuerpo.replace(urllib.parse.quote(f, safe=""), "{%s}" % marca, 1).replace(f, "{%s}" % marca, 1)
                url = url.replace(urllib.parse.quote(f, safe=""), "{%s}" % marca, 1).replace(f, "{%s}" % marca, 1)
            r["formato_fecha"] = "%d/%m/%Y" if "/" in fechas[0] else "%Y-%m-%d"
        cuerpo, url = _plantilla(cuerpo, muestras), _plantilla(url, muestras)
        r["buscar"] = dict(metodo=rq["method"], url=url, cuerpo=cuerpo, tipo=mime, lista=camino, campos=campos)
        if "{numero}" not in url + cuerpo:
            avisos.append("La búsqueda del HAR no lleva el número buscado (%s): se usará el filtro por fechas y se "
                          "busca el número en las filas." % (numero or "?"))
        break
    else:
        avisos.append("No se encontró la búsqueda de comprobantes en el HAR (lista con el comprobante).")

    # ---- eventos del Detalle Reporte: lista con Mensaje/Evento, pedida con el id
    for e in entradas:
        rq = e["request"]
        mime, txt, _ = _cuerpo(e)
        if id_comprobante and id_comprobante not in rq["url"] + txt:
            continue
        js = _json(_texto_resp(e))
        hallado = lista_en(js) if js is not None else None
        if not hallado or not any(re.search(r"mensaje", k, re.I) for k in hallado[1][0]):
            continue
        fila = hallado[1][0]
        r["eventos"] = dict(metodo=rq["method"], url=_plantilla(_ruta_url(rq["url"], base), muestras),
                            cuerpo=_plantilla(txt, muestras), tipo=mime, lista=hallado[0],
                            campos=dict(evento=next((k for k in fila if re.search(r"evento", k, re.I)), None),
                                        mensaje=next((k for k in fila if re.search(r"mensaje", k, re.I)), None),
                                        hora=next((k for k in fila if re.search(r"hora|fecha", k, re.I)), None)))
        break
    else:
        avisos.append("No se vieron los eventos del Detalle Reporte en el HAR (abre el comprobante y la pestaña "
                      "Detalle Reporte mientras grabas).")

    # ---- descargar el DTO: respuesta con <Requerimiento o adjunto .xml, pedida con el id
    for e in entradas:
        rq = e["request"]
        mime, txt, _ = _cuerpo(e)
        cab = {h["name"].lower(): h["value"] for h in (e.get("response") or {}).get("headers", [])}
        cuerpo_resp = _texto_resp(e)
        es_xml = "<Requerimiento" in cuerpo_resp[:400] or re.search(r"filename=.*\.xml", cab.get("content-disposition", ""), re.I)
        if es_xml and (not id_comprobante or id_comprobante in rq["url"] + txt):
            r["descargar"] = dict(metodo=rq["method"], url=_plantilla(_ruta_url(rq["url"], base), muestras),
                                  cuerpo=_plantilla(txt, muestras), tipo=mime)
            break
    else:
        avisos.append("No se vio la descarga del DTO en el HAR (botón Descargar del comprobante).")

    # ---- cargar: POST multipart con un archivo
    for e in entradas:
        rq = e["request"]
        mime, txt, params = _cuerpo(e)
        if rq["method"] != "POST" or "multipart" not in mime:
            continue
        archivo = next((c for c in params if c.get("fileName")), None)
        if not archivo and "filename=" in txt:
            m = re.search(r'name="([^"]+)";\s*filename=', txt)
            archivo = dict(name=m.group(1)) if m else None
        if not archivo:
            continue
        extras = {c["name"]: c.get("value", "") for c in params if not c.get("fileName") and c.get("name")}
        r["cargar"] = dict(url=_plantilla(_ruta_url(rq["url"], base), muestras), campo_archivo=archivo["name"],
                           extras={k: _plantilla(v, muestras) for k, v in extras.items()})
        break
    else:
        avisos.append("No se vio la carga del XML en el HAR (Cargar comprobantes > Procesar).")

    # ---- reprocesar: pedido con "reproces" y el id
    for e in entradas:
        rq = e["request"]
        mime, txt, _ = _cuerpo(e)
        if re.search(r"reproces", rq["url"] + " " + txt, re.I) and rq["method"] == "POST" and \
                (not id_comprobante or id_comprobante in rq["url"] + txt):
            r["reprocesar"] = dict(metodo=rq["method"], url=_plantilla(_ruta_url(rq["url"], base), muestras),
                                   cuerpo=_plantilla(txt, muestras), tipo=mime)
            break
    else:
        avisos.append("No se vio el reproceso en el HAR (Opciones masivas > Reproceso de comprobantes).")

    # ---- navegación después del ingreso: elegir país (www5) y emisor. Páginas GET con idPais / idEmisor
    nav = []
    for e in entradas:
        u = e["request"]["url"]
        if e["request"]["method"] not in ("GET", "POST") or e.get("_resourceType") not in (None, "document") or \
                not re.search(r"[?&](?:idPais|codPais|codigoPais|pais|idEmisor)=", u, re.I):
            continue
        if re.search(r"idComprobante|descarg|detalle|notifications|Filtrar|Obtener", u, re.I):
            continue
        t = dict(metodo=e["request"]["method"], url=_plantilla(_ruta_url(u, base), muestras))
        if t not in nav:
            nav.append(t)
    if nav:
        r["navegar"] = nav
    return r, avisos


def resumen_receta(r):
    return "  ".join("%s %s" % ("OK" if r.get(p) else "--", p) for p in PASOS)


# --------------------------------------------------------------------------
# Cliente web (urllib + cookies; sin dependencias)
# --------------------------------------------------------------------------
class _Formulario(HTMLParser):
    """Inputs ocultos del formulario de ingreso (token antifalsificación de ASP.NET, etc.)."""

    def __init__(self):
        super().__init__()
        self.ocultos = {}
        self.campos = []                                 # nuevo v2.5: (nombre, tipo) de todos los inputs (para el 2FA)
        self.accion = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and self.accion is None:
            self.accion = a.get("action") or ""
        if tag == "input" and a.get("name"):
            self.campos.append((a["name"], (a.get("type") or "text").lower()))
        if tag == "input" and a.get("name") and (a.get("type") or "").lower() == "hidden":
            self.ocultos[a["name"]] = a.get("value") or ""


class ErrorWeb(Exception):
    pass


def _sin_marcas(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def emisores_de_html(html):
    """nuevo v2.8: emisores que muestra la página de después del ingreso -> [dict(id, nombre)].
    Lee (1) enlaces o atributos con idEmisor=N y (2) <option value="N"> de un <select> cuyo nombre/id dice «emisor»."""
    out, vistos = [], set()

    def sumar(i, nombre):
        i = str(i).strip()
        nombre = html_lib.unescape(_sin_marcas(nombre))
        if not i or i == "0" or not re.fullmatch(r"\d+", i) or i in vistos:
            return
        vistos.add(i)
        out.append(dict(id=i, nombre=nombre or ("Emisor " + i)))

    for m in re.finditer(r"<a\b[^>]*idEmisor=(\d+)[^>]*>(.*?)</a>", html or "", re.I | re.S):
        sumar(m.group(1), m.group(2))
    for s in re.finditer(r"<select\b([^>]*)>(.*?)</select>", html or "", re.I | re.S):
        if not re.search(r"emisor", s.group(1), re.I):
            continue
        for o in re.finditer(r"<option\b[^>]*value=[\"']?(\d+)[\"']?[^>]*>(.*?)</option>", s.group(2), re.I | re.S):
            sumar(o.group(1), o.group(2))
    return out


MAX_PAGINAS = 100                                        # nuevo v1.9: tope de páginas por consulta (100 x 2000 filas)


class _Filas(list):
    """nuevo v1.9: filas de la grilla que además recuerdan el Total de la web y si quedaron cortadas."""
    total_web = None
    cortada = False


def _tam_pagina(paso):
    m = re.search(r"pageSize=(\d+)", (paso.get("cuerpo") or "") + (paso.get("url") or ""))
    return int(m.group(1)) if m else 0


def _resumen_grilla(filas, desde, hasta):
    """nuevo v1.9: qué trajo la web en el rango (para decir por qué un número 'no aparece')."""
    nums = sorted(int(g[-1]) for g in (re.findall(r"\d+", x["numero"]) for x in filas) if g)
    return dict(filas=len(filas), desde=desde, hasta=hasta, total_web=getattr(filas, "total_web", None),
                cortada=getattr(filas, "cortada", False),
                num_min=nums[0] if nums else None, num_max=nums[-1] if nums else None)


def explicar_ausencia(ultima):
    """nuevo v1.9: el porqué de 'no aparece', con lo que sí trajo la consulta."""
    if not ultima:
        return "no aparece en la web en el rango de fechas"
    if not ultima.get("filas"):
        return ("no aparece: la web no trajo ningún comprobante del %s al %s (¿emisor o país equivocado, o rango "
                "sin facturas?)" % (ultima.get("desde"), ultima.get("hasta")))
    txt = "no aparece entre los %d comprobante(s) del %s al %s (números %s a %s)" % (
        ultima["filas"], ultima.get("desde"), ultima.get("hasta"), ultima.get("num_min"), ultima.get("num_max"))
    if ultima.get("cortada"):
        txt += "; la web informa %s en total y no se leyeron todos" % (ultima.get("total_web") or "más")
    return txt


class ClienteWeb:
    def __init__(self, receta, espera=ESPERA):
        self.r = receta
        self.base = receta["base"].rstrip("/")
        self.espera = espera
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.op.addheaders = [("User-Agent", "Mozilla/5.0 SatcomHerramientas/%s" % VERSION),
                              ("X-Requested-With", "XMLHttpRequest")]
        self.vars = {"emisor": receta.get("emisor", "")}
        self._cache = {}                                 # nuevo v1.9: (desde, hasta) -> filas (una consulta por rango)
        self.ultima = {}                                 # nuevo v1.9: lo que trajo la última consulta (para el "no aparece")

    def _url(self, u, **v):
        u = self._llenar(u, **v)
        return u if u.startswith("http") else self.base + "/" + u.lstrip("/")

    def _llenar(self, plantilla, codificar=False, **v):
        datos = dict(self.vars, **v)
        return re.sub(r"\{(\w+)\}", lambda m: (urllib.parse.quote(str(datos.get(m.group(1), "")), safe="")
                                                if codificar else str(datos.get(m.group(1), m.group(0)))), plantilla or "")

    def pedir(self, metodo, url, datos=None, tipo="", binario=False):
        if metodo == "POST" and datos is None:          # IIS pide Content-Length en un POST sin cuerpo
            datos, tipo = b"", tipo or "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=datos, method=metodo)
        if tipo:
            req.add_header("Content-Type", tipo)
        try:
            with self.op.open(req, timeout=self.espera) as resp:
                cuerpo = resp.read()
                info = dict(final=resp.geturl(), estado=resp.status, cab=dict(resp.headers))
        except urllib.error.HTTPError as ex:
            e = ErrorWeb("HTTP %s en %s" % (ex.code, url.replace(self.base, "")))
            e.codigo = ex.code
            raise e from None
        except (urllib.error.URLError, OSError) as ex:
            e = ErrorWeb("Sin conexión con %s: %s" % (self.base, getattr(ex, "reason", ex)))
            e.tiempo = "timed out" in str(getattr(ex, "reason", ex)).lower() or isinstance(ex, TimeoutError)
            raise e from None
        return (cuerpo if binario else cuerpo.decode("utf-8", "replace")), info

    def _paso(self, nombre, binario=False, **v):
        p = self.r.get(nombre) if isinstance(nombre, str) else nombre
        if not p:
            raise ErrorWeb("La receta no tiene el paso '%s': vuelve a grabar el HAR haciendo ese paso." % nombre)
        alt = (p.get("por_pais") or {}).get(self.vars.get("pais_nombre", ""))
        if alt:                                          # la web cambia el paso según el país del emisor
            p = dict(p, **alt)
        if p.get("multipart"):
            lim = "----SatcomLa%s" % uuid.uuid4().hex
            cuerpo = "".join('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (
                lim, k, self._llenar(val, **v)) for k, val in p["multipart"].items()) + "--%s--\r\n" % lim
            return self.pedir(p.get("metodo", "POST"), self._url(p["url"], **v), cuerpo.encode("utf-8"),
                              "multipart/form-data; boundary=%s" % lim, binario)
        cuerpo = None
        if p.get("metodo", "GET") != "GET" or p.get("cuerpo"):
            json_ = "json" in (p.get("tipo") or "")
            cuerpo = self._llenar(p.get("cuerpo", ""), codificar=not json_, **v).encode("utf-8")
        tipo = (p.get("tipo") or "").split(";")[0] if cuerpo else ""
        return self.pedir(p.get("metodo", "GET"), self._url(p["url"], **v), cuerpo, tipo, binario)

    # ---- pasos
    @staticmethod
    def _pide_codigo(html):
        """nuevo v2.5: ¿esta página es la de «ingresa el código» (2FA)? Devuelve el formulario o None."""
        f = _Formulario()
        f.feed(html)
        if any(t == "password" for _, t in f.campos):
            return None
        for n, t in f.campos:
            if t in ("text", "number", "tel", "") and re.search(r"code|codigo|c[oó]digo|token|otp|totp|mfa|2fa|verif|pin|auth",
                                                               n, re.I):
                return f, n
        return None

    def _segundo_factor(self, html, info, codigo_cb):
        """nuevo v2.5: doble autenticación (código de Microsoft Authenticator que pide el propio portal). El código
        se pide en el momento, se envía una vez y no se guarda; tras 3 intentos se corta."""
        ultimo = ""
        for intento in range(3):
            hallado = self._pide_codigo(html)
            if not hallado:
                return html, info
            if not codigo_cb:
                raise ErrorWeb("El portal pide el código de la doble autenticación (Authenticator) y esta ejecución "
                               "no puede pedirlo.")
            f, campo = hallado
            cod = re.sub(r"\s", "", codigo_cb(intento) or "")
            if not cod:
                raise ErrorWeb("Ingreso cancelado: no se escribió el código de la doble autenticación.")
            ajax = re.search(r"""url:\s*["']([^"']*/ConfirmaDobleFactorQr)["']""", html)
            if ajax:                                     # nuevo v2.5.1: mySatcom valida el código por AJAX (GET) y responde JSON
                q = urllib.parse.urlencode({"usuarioId": f.ocultos.get("usuarioId", ""), "codigo": cod, "secret": "",
                                            "_": int(time.time() * 1000)})
                antes = list(self.op.addheaders)           # como el navegador: pide JSON y dice de qué pantalla viene
                self.op.addheaders = antes + [("X-Requested-With", "XMLHttpRequest"),
                                              ("Accept", "application/json, text/javascript, */*; q=0.01"),
                                              ("Referer", info["final"])]
                try:
                    resp, info2 = self.pedir("GET", urllib.parse.urljoin(info["final"], ajax.group(1)) + "?" + q)
                finally:
                    self.op.addheaders = antes
                try:
                    j = json.loads(resp.lstrip("\ufeff \r\n\t"))
                    if not isinstance(j, dict):
                        raise ValueError
                except ValueError:
                    vista = re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", resp, flags=re.S | re.I))
                    vista = re.sub(r"<[^>]+>", " ", vista).strip()[:140]
                    raise ErrorWeb("El portal respondió algo inesperado al validar el código (%s, %d caracteres, terminó en %s; cookies: %s): %s" % (
                        info2["cab"].get("Content-Type", "?"), len(resp), urllib.parse.urlsplit(info2["final"]).path,
                        ",".join(sorted(c.name for c in self.cj)) or "ninguna",
                        vista or "vacío")) from None
                if j.get("EstadoProceso"):
                    return self.pedir("GET", self.base + "/")
                ultimo = (j.get("Mensaje") or "código no aceptado")[:120]
                continue
            datos = dict(f.ocultos)
            datos[campo] = cod
            url = urllib.parse.urljoin(info["final"], f.accion) if f.accion else info["final"]
            html, info = self.pedir("POST", url, urllib.parse.urlencode(datos).encode(),
                                    "application/x-www-form-urlencoded")
        if self._pide_codigo(html):
            raise ErrorWeb("No se pudo ingresar: el código de la doble autenticación no fue aceptado (3 intentos)%s. " % (
                           ": " + ultimo if ultimo else "") +
                           "Espera al código nuevo de la app (cambia cada 30 s) e inténtalo otra vez.")
        return html, info

    def ingresar(self, usuario, clave, emisor=None, pais=None, codigo_cb=None):
        lg = self.r.get("login")
        if not lg:
            raise ErrorWeb("La receta no tiene el ingreso: graba el HAR desde la pantalla de login.")
        todas = list(self.op.addheaders)                 # nuevo v2.5.4: el navegador ingresa como página normal (sin XHR)
        self.op.addheaders = [h for h in todas if h[0].lower() != "x-requested-with"]
        html, _ = self.pedir("GET", self._url(lg["pagina"]))
        f = _Formulario()
        f.feed(html)
        datos = dict(lg.get("extras") or {})
        datos.update(f.ocultos)                          # cambio v1.4: lo que trae la página de ESTE servidor manda
        datos[lg["campo_usuario"] or "usuario"] = usuario
        datos[lg["campo_clave"]] = clave
        txt, info = self.pedir("POST", self._url(lg["post"]), urllib.parse.urlencode(datos).encode(),
                               "application/x-www-form-urlencoded")
        txt, info = self._segundo_factor(txt, info, codigo_cb)
        self.op.addheaders = todas
        if re.search(r'type=["\']password', txt, re.I) and urllib.parse.urlsplit(info["final"]).path == \
                urllib.parse.urlsplit(self._url(lg["pagina"])).path:
            m = re.search(r'(?:validation-summary|alert|error)[^>]*>\s*(?:<[^>]+>\s*)*([^<]{4,160})', txt, re.I)
            raise ErrorWeb("No se pudo ingresar: %s" % (m.group(1).strip() if m else "usuario o clave incorrectos"))
        self.html_inicio = txt                           # nuevo v2.8: de aquí salen los emisores del usuario
        if emisor:
            self.vars["emisor"] = emisor
        self.vars["pais"] = pais or self.r.get("pais", "")
        for n in self.r.get("navegar") or ([self.r["emisor_url"]] if self.r.get("emisor_url") else []):
            n = n if isinstance(n, dict) else {"metodo": "GET", "url": n}
            if "{pais}" in n["url"] and not self.vars["pais"]:
                continue                                 # servidor de un solo país: no hay que elegirlo
            if "{emisor}" in n["url"] and not self.vars.get("emisor"):
                continue                                 # nuevo v2.8: sin emisor todavía (se está buscando la lista)
            try:
                html, _ = self.pedir(n.get("metodo", "GET"), self._url(n["url"]))
            except ErrorWeb as ex:                       # versión que lo pide con el otro método
                if getattr(ex, "codigo", None) not in (404, 405):
                    if "{emisor}" in n["url"] and not self.vars["pais"]:
                        raise ErrorWeb("No se pudo elegir el emisor %s: esta web pide primero el país. Pon el código "
                                       "de país (591 Bolivia, 593 Ecuador, 57 Colombia…)." % self.vars.get("emisor")) from None
                    raise
                html, _ = self.pedir("GET" if n.get("metodo") == "POST" else "POST", self._url(n["url"]))
            if n.get("leer_pais"):
                m = re.search(r'name="FiltrosComprobante\.Pais"[^>]*value="([^"]*)"|value="([^"]*)"[^>]*name="FiltrosComprobante\.Pais"', html)
                if m:
                    self.vars["pais_nombre"] = m.group(1) or m.group(2)
        return True

    def listar_emisores(self):
        """nuevo v2.8: emisores del usuario leídos de la web (solo GET de lectura). Tras ingresar() mira la página
        de inicio y, si ahí no hay lista, las páginas de entrada más comunes."""
        lista = emisores_de_html(getattr(self, "html_inicio", ""))
        for ruta in ("/", "/Home", "/Home/Index", "/Home/Emisores"):
            if lista:
                break
            try:
                html, _ = self.pedir("GET", self._url(ruta))
            except ErrorWeb:
                continue
            lista = emisores_de_html(html)
            if lista:
                break
        return lista

    def buscar(self, numero, desde, hasta, fresco=False, completo=""):
        """Filas de la web para el número. cambio v1.9: si la receta trae la grilla completa (sin {numero}), se pide UNA
        vez por rango de fechas, con TODAS sus páginas, y se filtra aquí; fresco=True la vuelve a pedir (estado)."""
        fmt = self.r.get("formato_fecha", "%d/%m/%Y")
        f = dict(numero=completo or numero, desde=desde.strftime(fmt), hasta=hasta.strftime(fmt))   # cambio v2.0: la web
        por_numero = "{numero}" in json.dumps(self.r["buscar"])
        clave = (f["desde"], f["hasta"])
        if not por_numero and not fresco and clave in self._cache:   # nuevo v1.9: el rango ya se consultó
            out = self._cache[clave]
        else:
            if self.r.get("consulta"):                   # deja el rango de fechas en la sesión
                txt, _ = self._paso("consulta", **f)
                js = _json(txt)
                if isinstance(js, dict) and js.get("estado") is False:
                    raise ErrorWeb("La consulta de comprobantes respondió con error: %s" % txt[:160])
            out = self._grilla(f)                        # cambio v1.9: todas las páginas, no solo la primera
            if not por_numero:
                self._cache[clave] = out
        self.ultima = _resumen_grilla(out, f["desde"], f["hasta"])
        if not por_numero:
            exactos = [x for x in out if completo and coincide_completo(x["numero"], completo)]   # nuevo v2.0
            out = exactos or [x for x in out if _coincide_numero(x["numero"], numero)]
        return out

    def todas(self, desde, hasta):
        """nuevo v2.2: toda la grilla del emisor en el rango (modo sin ticket: buscar los rechazados)."""
        fmt = self.r.get("formato_fecha", "%d/%m/%Y")
        f = dict(numero="", desde=desde.strftime(fmt), hasta=hasta.strftime(fmt))
        if "{numero}" in json.dumps(self.r["buscar"]):
            raise ErrorWeb("Esta versión de la web solo busca por número: usa el ticket.")
        if self.r.get("consulta"):
            self._paso("consulta", **f)
        out = self._grilla(f)
        self._cache[(f["desde"], f["hasta"])] = out
        self.ultima = _resumen_grilla(out, f["desde"], f["hasta"])
        return out

    def _paso_pagina(self):
        """nuevo v1.9: el paso 'buscar' con la página como variable (Kendo: page=N&pageSize=M)."""
        p = dict(self.r["buscar"])
        for k in ("cuerpo", "url"):
            if p.get(k) and "{pagina}" not in p[k]:
                p[k] = re.sub(r"(?<![A-Za-z_])page=\d+", "page={pagina}", p[k], count=1)
        return p

    def _grilla(self, f):
        """nuevo v1.9: lee la grilla de comprobantes página por página hasta juntar el Total que informa la web.
        Antes se leía solo la primera página (2000 filas): con más comprobantes en el rango, el resto 'no aparecía'."""
        paso = self._paso_pagina()
        paginada = "{pagina}" in (paso.get("cuerpo") or "") + (paso.get("url") or "")
        out, total = _Filas(), None
        for pagina in range(1, MAX_PAGINAS + 1):
            txt, _ = self._paso(paso, pagina=pagina, **f)
            js = _json(txt)
            if js is None:
                raise ErrorWeb("La búsqueda no devolvió JSON (¿se cerró la sesión?)")
            filas = seguir(js, self.r["buscar"].get("lista"))
            if isinstance(js, dict):
                t = js.get("Total", js.get("total"))
                total = t if isinstance(t, int) else total
            out.extend(self._filas(filas))
            if not paginada or not filas or (total is not None and len(out) >= total):
                break
            if total is None and len(filas) < _tam_pagina(paso):
                break
        out.total_web = total
        out.cortada = total is not None and len(out) < total
        return out

    def _filas(self, filas):
        c = self.r["buscar"]["campos"]
        out = []
        for f in filas:
            estado = str(f.get(c.get("estado")) or "") if c.get("estado") else ""
            if c.get("estado_regex"):
                m = re.search(c["estado_regex"], estado)
                estado = m.group(1).strip() if m else estado
            out.append(dict(id=str(f.get(c.get("id")) or ""), numero=str(f.get(c.get("numero")) or ""),
                            estado=estado,
                            total=f.get(c.get("total")) if c.get("total") else None,
                            cliente_id=str(f.get(c.get("cliente_id")) or "") if c.get("cliente_id") else "",
                            fecha=str(f.get(c.get("fecha")) or "") if c.get("fecha") else "", crudo=f))
        return out

    def eventos(self, id_comp):
        if not self.r.get("eventos"):
            return self._eventos_pagina(id_comp)
        try:
            txt, _ = self._paso("eventos", id=id_comp)
        except ErrorWeb:                                 # versión de la web sin esa ruta: la página
            return self._eventos_pagina(id_comp)
        js = _json(txt)
        if js is None:
            return self._eventos_pagina(id_comp)
        c = self.r["eventos"]["campos"]
        crudos = [dict(evento=str(f.get(c.get("evento")) if f.get(c.get("evento")) is not None else ""),
                       mensaje=_mensaje_evento(f, c), hora=hora_web(f.get(c.get("hora"))))
                  for f in seguir(js, self.r["eventos"].get("lista"))]
        if any(e["evento"].isdigit() for e in crudos):   # nuevo v2.2: Evento viene como código
            mapa = self.mapa_eventos(id_comp)
            for e in crudos:
                if e["evento"].isdigit():
                    e["evento"] = mapa.get(int(e["evento"]), "Evento_%s" % e["evento"])
        return crudos

    def mapa_eventos(self, id_comp):
        """nuevo v2.2: código -> nombre del evento, de las 'values' de la columna Evento en la página del Detalle Reporte."""
        if getattr(self, "_mapa_ev", None):
            return self._mapa_ev
        mapa = dict(EVENTOS_CODIGO)
        try:
            html, _ = self.pedir("GET", self._url(self.r["detalle_pagina"], id=id_comp))
            for v, t in re.findall(r'\{\s*"?value"?\s*:\s*(\d+)\s*,\s*"?text"?\s*:\s*"([^"]+)"\s*\}', html):
                mapa[int(v)] = t
        except (ErrorWeb, KeyError):
            pass
        self._mapa_ev = mapa
        return mapa

    def _eventos_pagina(self, id_comp):
        """Sin la ruta de los eventos: lee la página del Detalle Reporte y saca los pares Evento / Mensaje que traiga
        (datos de la grilla dentro del HTML o filas de tabla). Solo lectura; si no encuentra nada devuelve []."""
        if not self.r.get("detalle_pagina"):
            return []
        try:
            html, _ = self.pedir("GET", self._url(self.r["detalle_pagina"], id=id_comp))
        except ErrorWeb:
            return []
        out = []
        for m in re.finditer(r'"Hora"\s*:\s*"([^"]*)".{0,400}?"Evento"\s*:\s*"([^"]*)".{0,400}?"Mensaje"\s*:\s*"((?:[^"\\]|\\.)*)"',
                             html, re.S):
            out.append(dict(hora=m.group(1), evento=m.group(2), mensaje=json.loads('"%s"' % m.group(3))))
        if not out:
            import html as H
            for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
                celdas = [H.unescape(re.sub(r"<[^>]+>|\s+", " ", c)).strip()
                          for c in re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S | re.I)]
                celdas = [c for c in celdas if c and c != "..."]
                if len(celdas) >= 3 and "[" in celdas[-1]:
                    out.append(dict(hora=celdas[-3], evento=celdas[-2], mensaje=celdas[-1]))
        return out

    def descargar(self, id_comp):
        datos, info = self._paso("descargar", binario=True, id=id_comp)
        texto = None
        for enc in ("utf-8-sig", "utf-16", "cp1252"):
            try:
                texto = datos.decode(enc)
                if "<Requerimiento" in texto:
                    break
            except UnicodeDecodeError:
                continue
        if not texto or "<Requerimiento" not in texto:
            raise ErrorWeb("La descarga no trajo un XML de Satcom (<Requerimiento>)")
        return texto

    def cargar(self, nombre, texto, id_comp=""):
        p = self.r.get("cargar")
        if not p:
            raise ErrorWeb("La receta no tiene la carga de comprobantes.")
        lim = "----SatcomLa%s" % uuid.uuid4().hex
        partes = []
        for k, v in (p.get("extras") or {}).items():
            partes.append('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (
                lim, k, self._llenar(v, id=id_comp)))
        cuerpo = "".join(partes).encode("utf-8")
        cuerpo += ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: text/xml\r\n\r\n'
                   % (lim, p["campo_archivo"], nombre)).encode("utf-8")
        cuerpo += texto.encode("utf-8") + ("\r\n--%s--\r\n" % lim).encode("utf-8")
        txt, _ = self.pedir("POST", self._url(p["url"], id=id_comp), cuerpo, "multipart/form-data; boundary=%s" % lim)
        js, rs = _json(txt), p.get("respuesta") or {}
        if isinstance(js, dict) and rs:                  # nuevo v1.5: {EstadoProceso, Mensaje} de mySatcom
            msg = str(js.get(rs.get("mensaje"), "") or "")
            if js.get(rs.get("ok")) is False:
                raise ErrorWeb("mySatcom no aceptó el XML: %s" % (msg or txt[:200]))
            m = re.search(r"\d{15,}", msg)
            return m.group(0) if m else msg[:120]
        m = re.search(r"\d{15,}", txt)
        if re.search(r"error|excepci", txt, re.I) and not m:
            raise ErrorWeb("La carga respondió con error: %s" % re.sub(r"\s+", " ", txt)[:200])
        return m.group(0) if m else ""

    def reprocesar(self, id_comp):
        txt, _ = self._paso("reprocesar", id=id_comp)
        js = _json(txt)
        if isinstance(js, dict) and js.get("success") is False:
            raise ErrorWeb("El reproceso respondió: %s" % (js.get("message") or js))
        return txt


# --------------------------------------------------------------------------
# Ticket, elección de la fila y decisión
# --------------------------------------------------------------------------
def _coincide_numero(completo, numero):
    """'001-SETP-01-SETP994400928' ~ 994400928; '002-004-010000027349' ~ 27349 (tipo de 2 dígitos + ceros);
    '002-001-000183188' ~ 183188. El 7349 NO coincide con 27349."""
    grupos = re.findall(r"\d+", str(completo or ""))
    n = str(numero).strip().lstrip("0")
    if not grupos or not n.isdigit():
        return False
    g = grupos[-1]
    return int(g) == int(n) or re.fullmatch(r"\d{1,2}0+%s" % n, g) is not None


def _num(v):
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else None
    except ValueError:
        return None


def fecha_ticket(valor):
    """nuevo v1.9: fecha del ticket como datetime, o None. Acepta dd/mm/aaaa, aaaa-mm-dd y el número de serie de Excel
    (46343 = 17/11/2026), que es como llega una celda con formato de fecha."""
    from datetime import timedelta
    v = str(valor or "").strip()
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})|(\d{4})-(\d\d)-(\d\d)", v)
    try:
        if m:
            dd, mm, aa = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(6), m.group(5), m.group(4))
            return datetime(int(aa), int(mm), int(dd))
        if re.fullmatch(r"\d{5}(\.\d+)?", v) and 36526 <= float(v) <= 73051:      # años 2000 a 2099
            return datetime(1899, 12, 30) + timedelta(days=int(float(v)))
    except ValueError:
        pass
    return None


def leer_ticket(ruta):
    """Pedidos del Excel/CSV del ticket: [dict(numero, total, nit, cliente, sucursal, punto)].
    Busca la hoja de 'reprocesar' y la fila de encabezados con la columna de número."""
    import rescate_ftp as RF
    filas = []
    if ruta.lower().endswith((".xlsx", ".xlsm")):
        hojas = _hojas_xlsx(ruta)
        hoja = next((i for i, n in enumerate(hojas) if re.search(r"reproces", n, re.I)), 0)
        filas = RF.leer_xlsx(ruta, hoja)
    else:
        filas = RF.leer_tabla_docs(ruta)
    return pedidos_de_filas(filas)


def _hojas_xlsx(ruta):
    import zipfile
    try:
        with zipfile.ZipFile(ruta) as z:
            return re.findall(r'<sheet[^>]*name="([^"]+)"', z.read("xl/workbook.xml").decode("utf-8", "replace"))
    except (OSError, KeyError, zipfile.BadZipFile):
        return []


# cambio v2.0: cada campo tiene sus patrones EN ORDEN DE PREFERENCIA. Antes ganaba la primera columna que coincidiera y en
# la hoja "FACTURAS A REPROCESAR" (HLTA Los Tajibos) se tomaba "Num" (el correlativo de la fila: 1717, 1746, 4402...) en
# vez de NUMERO_FACTURA (33368, 27349...), y "TIPO_IDENTIFICACION" en vez de CODIGO (el NIT/CI).
COLS_TICKET = OrderedDict([
    ("completo", [r"^comprobante$", r"(numero|num|nro)_?(de_)?(documento|comprobante|factura)_?completo", r"completo"]),  # nuevo v2.0
    ("numero", [r"^(numero|num|nro|n[°º])_?(de_)?fact", r"^(numero|nro|n[°º])$", r"^(numero|num|nro)_?(de_)?(documento|doc)$",
                r"^num(ero)?$"]),
    ("total", [r"total_?(de_)?(la_)?venta|importe_?total", r"total"]),
    ("nit", [r"^codigo$", r"nit|^ci$|_ci$|^ci_", r"^identificacion"]),
    ("cliente", [r"razon", r"cliente|nombre_?raz"]),
    ("sucursal", [r"^sucursal$", r"sucursal", r"^nombre$"]),
    ("punto", [r"^punto$", r"punto"]),
    ("fecha", [r"fecha_?(de_)?emision", r"fecha_?(de_)?factura", r"fecha"]),
])
NO_ES_DATO = re.compile(r"^(tipo|descripcion|codigo_tipo|nombre_(sucursal|punto))")    # nuevo v2.0: columnas de descripción


def _columnas(nombres):
    """nuevo v2.0: {campo: índice} usando el patrón de mayor preferencia que aparezca en el encabezado."""
    hallado = {}
    for campo, patrones in COLS_TICKET.items():
        for patron in patrones:
            j = next((j for j, n in enumerate(nombres) if n and not NO_ES_DATO.search(n) and re.search(patron, n)
                      and j not in hallado.values()), None)
            if j is not None:
                hallado[campo] = j
                break
    return hallado


def pedidos_de_filas(filas):
    cab_i, cols = None, {}
    for i, f in enumerate(filas[:15]):
        nombres = [re.sub(r"\s+", "_", str(c or "").strip().lower()) for c in f]
        hallado = _columnas(nombres)                     # cambio v2.0
        if "numero" in hallado or "completo" in hallado:
            cab_i, cols = i, hallado
            break
    out = []
    if cab_i is None:                                    # lista suelta: un número por línea
        for f in filas:
            for c in f:
                m = re.search(r"\d{3,}", str(c or ""))
                if m:
                    out.append(dict(numero=m.group(0)))
                    break
        return out
    for f in filas[cab_i + 1:]:
        g = lambda k: str(f[cols[k]]).strip() if k in cols and cols[k] < len(f) and f[cols[k]] is not None else ""
        n = re.sub(r"\D", "", g("numero"))
        completo = g("completo") if len(re.findall(r"\d+", g("completo"))) >= 2 else ""   # nuevo v2.0: 002-004-010000027349
        if not n and completo:
            n = numero_de_completo(completo)
        if n:
            out.append(dict(numero=n, completo=completo, total=_num(g("total")), nit=g("nit"), cliente=g("cliente"),
                            sucursal=g("sucursal"), punto=g("punto"), fecha=g("fecha")))
    return out


def numero_de_completo(completo):
    """nuevo v2.0: el número sencillo de '002-004-010000027349' (tipo de 2 dígitos + ceros) -> '27349'."""
    g = (re.findall(r"\d+", str(completo or "")) or [""])[-1]
    m = re.fullmatch(r"\d{2}0+(\d+)", g) if len(g) >= 10 else None
    return (m.group(1) if m else g.lstrip("0")) or g


def _grupos(v):
    return [int(x) for x in re.findall(r"\d+", str(v or ""))]


def coincide_completo(fila_numero, completo):
    """nuevo v2.0: mismo número completo (sucursal-punto-número), sin importar ceros a la izquierda."""
    a, b = _grupos(fila_numero), _grupos(completo)
    return bool(a) and a == b


def fecha_web(v):
    """nuevo v2.0: fecha de una fila de la web: '/Date(1731400000000)/', ISO o dd/mm/aaaa."""
    m = re.search(r"/Date\((-?\d+)", str(v or ""))
    if m:
        return datetime.utcfromtimestamp(int(m.group(1)) / 1000.0)
    return fecha_ticket(str(v or "")[:10])


def pedidos_de_texto(texto):
    """cambio v2.6: acepta rangos (244046..78, 244046..244078, 001-002-000244046..78, «244046 hasta 78»); solo arma la
    lista. Un número con prefijo (001-002-000244046) se busca como comprobante completo. Rango al revés o de más de 500:
    ValueError con el motivo."""
    texto = texto or ""
    if re.search(r"\.\.|\b(?:hasta|desde)\b", texto, re.I):
        try:
            import reprocesador_tramas as RT
        except ImportError:                              # sin el módulo no se expande (queda como estaba)
            RT = None
        if RT:
            texto = RT.expandir_rangos(texto)
    out, vistos = [], set()
    for m in re.findall(r"\d+(?:-\d+)+|\b\d{3,}\b", texto):
        if m in vistos:
            continue
        vistos.add(m)
        out.append(dict(numero=numero_de_completo(m), completo=m) if "-" in m else dict(numero=m))
    return out


def mensaje_evento(mensaje, detalle=None):
    """nuevo v2.3 (lab, FE160001): el texto del evento. Si la web muestra «Consulte el detalle->», el real viaja en
    DetalleEventoTexto del mismo JSON ("[Error 1): ...\\r\\nError 2): ...]"; la web lo muestra en un popover, sin otra
    llamada). Un mensaje propio se conserva delante del detalle. Sin detalle, ese aviso no dice nada: queda vacío."""
    mensaje, detalle = str(mensaje or "").strip(), str(detalle or "").strip()
    if detalle:
        detalle = re.sub(r"^\[|\]$", "", detalle).strip()
        detalle = re.sub(r"\s*[\r\n]+\s*", " | ", detalle).strip(" |")
        return detalle if (not mensaje or RE_VER_DETALLE.search(mensaje)) else "%s · %s" % (mensaje, detalle)
    return "" if RE_VER_DETALLE.search(mensaje) else mensaje


def _mensaje_evento(f, c):
    """El mensaje de una fila de la grilla de eventos. Si la receta no nombra la columna del detalle (una grabada de un
    HAR viejo), se prueba DetalleEventoTexto igual."""
    return mensaje_evento(f.get(c.get("mensaje")), f.get(c.get("detalle") or "DetalleEventoTexto"))


def hora_web(v):
    """nuevo v2.2: '/Date(1764264000000)/' (JSON de .NET) -> 'aaaa-mm-dd hh:mm:ss' (hora local). Lo demás, tal cual."""
    m = re.match(r"\s*/Date\((-?\d+)(?:[+-]\d+)?\)/\s*$", str(v or ""))
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000.0).strftime("%Y-%m-%d %H:%M:%S")
    return str(v or "")


def es_recibido(estado):
    return bool(RE_RECIBIDO.search(estado or ""))


def no_autorizados(filas):
    """nuevo v2.2: filas de la grilla que hay que mirar (ni autorizadas ni ya recibidas por el ente)."""
    return [f for f in filas if not RE_AUTORIZADO.search(f["estado"] or "") and not es_recibido(f["estado"])]


def pedidos_de_web(filas):
    """nuevo v2.2: pedidos armados desde la grilla (modo sin ticket), con el número completo para no confundirlos."""
    out, vistos = [], set()
    for f in no_autorizados(filas):
        if f["numero"] in vistos:
            continue
        vistos.add(f["numero"])
        out.append(dict(numero=numero_de_completo(f["numero"]) or f["numero"], completo=f["numero"],
                        fecha=f.get("fecha") or "", total=_num(f.get("total")), nit=f.get("cliente_id") or "",
                        origen="web", estado_web=f["estado"]))
    return out


def elegir_fila(filas, pedido, probar=False):
    """La fila a reprocesar: no autorizada; si hay varias, la del total y el NIT del ticket. (fila, motivo)
    probar: también una autorizada (prueba de solo lectura de la receta)."""
    pend = no_autorizados(filas)                         # cambio v2.2: lo recibido por el ente tampoco se toca
    if not filas:
        return None, "no aparece en la web en el rango de fechas"
    if not pend and probar:
        pend = list(filas)
    if not pend:
        rec = [f for f in filas if es_recibido(f["estado"])]
        if rec:
            return None, ("el ente ya lo recibió (%s): no se reenvía; en Colombia reenviarlo cambia el CUFE" %
                          ", ".join("%s %s" % (f["numero"], f["estado"]) for f in rec))
        return None, "ya está autorizado (%s)" % ", ".join(f["numero"] for f in filas)
    if len(pend) > 1 and pedido.get("completo"):         # nuevo v2.0: el número completo del ticket manda
        x = [f for f in pend if coincide_completo(f["numero"], pedido["completo"])]
        pend = x or pend
    if len(pend) > 1 and (pedido.get("sucursal") or pedido.get("punto")):   # nuevo v2.0: el número se repite entre puntos
        suc, pto = _grupos(pedido.get("sucursal")), _grupos(pedido.get("punto"))
        x = [f for f in pend if len(_grupos(f["numero"])) >= 3 and (not suc or _grupos(f["numero"])[0] == suc[0])
             and (not pto or _grupos(f["numero"])[1] == pto[0])]
        pend = x or pend
    if len(pend) > 1 and fecha_ticket(pedido.get("fecha")):              # nuevo v2.0: o por fecha de emisión
        dia = fecha_ticket(pedido.get("fecha")).date()
        x = [f for f in pend if fecha_web(f.get("fecha")) and fecha_web(f["fecha"]).date() == dia]
        pend = x or pend
    if len(pend) > 1 and pedido.get("total") is not None:
        x = [f for f in pend if _num(f["total"]) is not None and abs(_num(f["total"]) - pedido["total"]) < 0.011]
        pend = x or pend
    if len(pend) > 1 and pedido.get("nit"):
        x = [f for f in pend if re.sub(r"\D", "", f["cliente_id"]) == re.sub(r"\D", "", pedido["nit"])]
        pend = x or pend
    if len(pend) > 1:
        return None, "ambiguo: %d comprobantes sin autorizar con ese número (%s)" % (
            len(pend), ", ".join(f["numero"] for f in pend))
    return pend[0], ""


def errores_de_eventos(eventos):
    """Mensajes de error del Detalle Reporte, del más reciente al más viejo."""
    def clave(e):
        m = re.match(r"(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)(?::(\d\d))?", e["hora"])   # nuevo v2.2: /Date()/ ya convertido
        if m:
            return m.groups(default="00")
        m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d\d)(?::(\d\d))?", e["hora"])
        if m:
            mm, dd, aa, hh, mi, ss = m.groups()                  # la web muestra MM/dd/yyyy
            return (aa, mm.zfill(2), dd.zfill(2), hh.zfill(2), mi, ss or "00")
        return (e["hora"],)
    errs = [e for e in eventos if EVENTOS_ERROR.search(e["evento"]) and RE_ERROR.search(e["mensaje"] + " " + e["evento"])
            and not RE_VER_DETALLE.search(e["mensaje"] or "")]   # v2.3: «Consulte el detalle->» sin detalle no es un motivo
    errs = sorted(errs, key=clave, reverse=True)
    # cambio v2.3: primero los que traen texto (un Proceso_Error sin detalle no explica nada)
    return [e for e in errs if e["mensaje"].strip()] + [e for e in errs if not e["mensaje"].strip()]


def contexto_eventos(eventos):
    """Lo que explica un error sin motivo: código del paquete de contingencia y hora de la 'Desconexión configurada'."""
    ctx = {}
    for e in eventos:
        m = re.search(r"Valida_Paquete", e["evento"], re.I) and re.search(r"\[(\d{6,})\]\s*-\s*\[([\dT:\-\.]+)\]", e["mensaje"])
        if m:
            ctx.update(paquete=m.group(1), envio_paquete=m.group(2))
        if re.search(r"Desconexi[oó]n configurada", e["mensaje"], re.I):
            ctx["desconexion"] = e["hora"]
    return ctx


BLOQUEO_PAGOS = "BLOQUEA"


def bloqueo_pagos_ec(texto):
    """n32 (Giardini, SRI 52): Ecuador, el total del DTO no cuadra con las formas de pago por más de $5.00 (la
    tolerancia de mySatcom). Devuelve el texto del bloqueo con la diferencia, o "" si cuadra / no es Ecuador."""
    import xml.etree.ElementTree as ET
    try:
        raiz = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", str(texto or "").lstrip("\ufeff")))
    except ET.ParseError:
        return ""
    if DR._pais(raiz.findtext("Pais") or "") != "EC":
        return ""
    pagos = [p for p in raiz.findall("Pagos/Pago") if (p.findtext("Total") or "").strip()]
    if not pagos:
        return ""
    suma = round(sum(DR._num(p.findtext("Total")) for p in pagos), 2)
    for campo in ("TotalConImpuestos", "ResumenComprobante/TotalComprobante"):
        v = (raiz.findtext(campo) or "").strip()
        if v and abs(suma - DR._num(v)) > 5.0:
            dif = round(suma - DR._num(v), 2)
            return ("%s: el total de la factura (%s = $%.2f) no cuadra con las formas de pago ($%.2f): diferencia "
                    "$%.2f, más que la tolerancia de $5.00. El SRI lo devuelve (52 ERROR EN DIFERENCIAS). No se sube: "
                    "abrir la trama en el Doctor (falta un cargo en Detalles o TotalComprobante mal)." % (
                        BLOQUEO_PAGOS, campo.split("/")[-1], DR._num(v), suma, abs(dif)))
    return ""


def lineas_dto(texto):
    """nuevo v2.4: (líneas, total) del DTO; (None, None) si no es un XML legible."""
    import xml.etree.ElementTree as ET
    try:
        raiz = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", str(texto or "").lstrip("\ufeff")))
    except ET.ParseError:
        return None, None
    total = None
    for campo in ("ResumenComprobante/TotalComprobante", "TotalConImpuestos", "TotalComprobante"):
        v = (raiz.findtext(campo) or "").strip()
        if v:
            total = DR._num(v)
            break
    return len(raiz.findall("Detalles/Detalle")), total


def bloqueo_sin_lineas(texto):
    """nuevo v2.4: red de seguridad antes de subir: un DTO sin ninguna línea en Detalles no se sube nunca (sería una
    factura vacía). "" si trae líneas o si no hay DTO que mirar."""
    n, total = lineas_dto(texto)
    if n is None or n > 0:
        return ""
    return ("%s: el DTO no trae ninguna línea en <Detalles>%s. No se sube: sería una factura sin conceptos. "
            "Ver la causa en el origen (SP de detalles)." % (BLOQUEO_PAGOS, "" if total is None else
                                                             " (total %.2f)" % total))


def motivo_sin_detalles(pais="", ultimo=""):
    """nuevo v2.4: qué hacer con «Factura no tiene Detalles». Solo pasos que respalda la documentación del proyecto
    (CLAUDE.md §8-9, APRENDIDO_DE_SARA: SP de FLIP, Diagnóstico de SP, consecutivos por país)."""
    pais = (pais or "").upper()
    sp = ("spflip_%s_detalles_recalculados" % pais.lower()) if pais in ("CO", "EC", "CR", "BO", "PA") else \
        "spflip_<pais>_detalles_recalculados"
    if pais == "CO":
        numero = "Colombia: no llegó a la DIAN, así que va con el MISMO consecutivo (no gastar uno nuevo)."
    elif pais == "CR":
        numero = "Costa Rica: si Hacienda no la autorizó, consecutivo nuevo (la numeración no se reutiliza)."
    else:
        numero = "Número: no llegó al ente fiscal; aplicar la regla del país antes de volver a emitir."
    return ("%s: la factura llegó a mySatcom sin líneas (sin conceptos, total en 0). No tiene corrección automática: "
            "algo en ESTA factura hace que el SP que arma los detalles en el servidor del cliente falle o no devuelva "
            "nada (en Opera/FLIP: %s, o el que tenga el emisor en sc_flip_emisor); no pasa con todas. Quitar campos y "
            "reprocesar sube la misma factura vacía. Qué hacer: 1) No reprocesarla desde aquí. 2) Analizarla con el "
            "Diagnóstico de SP (necesita acceso a la BD del cliente) con este número: qué SP viene vacío o falla y qué "
            "dato de esta factura lo rompe; si el folio está en cero no hay nada que facturar. 3) Arreglar ese SP (el "
            "Diagnóstico arma los scripts del arreglo guiado). 4) Con el SP arreglado, volver a generar la factura "
            "desde el origen para que traiga sus líneas. %s Error: %s" % (SIN_DETALLES, sp, numero, (ultimo or "")[:160]))


def decidir(errores, diag=None, ctx=None):
    """('reprocesar' | 'corregir' | 'manual', fixes, motivo).
    errores: [evento] (el primero es el último error). diag: resultado de DR.diagnosticar del DTO, si se bajó."""
    ultimo = errores[0]["mensaje"] if errores else ""
    alto = getattr(DR, "no_reenviar", lambda m: None)(ultimo)   # nuevo v2.1: SRI 70/43, DIAN 90, duplicado, clave CR recibida
    if alto:
        return "manual", [], "no se reenvía: %s %s" % alto
    # nuevo v2.3: firma .p12 del emisor, licencia, XSLT, secuencial, SP: corregir el DTO y reenviar no lo arregla.
    # El catálogo es el del Doctor (requiere_config); lo de firma que no reconozca (certificado vencido, .pfx,
    # keystore...) o un Doctor viejo sin requiere_config, por RE_FIRMA.
    conf = getattr(DR, "requiere_config", lambda m: None)(ultimo)
    if not conf and RE_FIRMA.search(ultimo):
        conf = ("Problema con el certificado de firma (.p12) del emisor.",
                "Revisar el certificado y su clave en la configuración del emisor.")
    if conf:
        return "manual", [], "falla de configuración, no del documento: %s %s Error: %s" % (conf[0], conf[1], ultimo[:200])
    fixes = []
    for patron, causa, accion, fix in DR.MENSAJES:
        if fix and re.search(patron, ultimo, re.I) and fix not in fixes:
            fixes.append(fix)
    if diag:
        for h in diag.get("hallazgos", []):
            if h.get("fix") and h["nivel"] in ("ERROR", "INFO") and h["fix"] not in fixes:
                fixes.append(h["fix"])
    fixes = [f for f in fixes if f not in FIX_EXCLUIDOS]
    # nuevo v2.4: sin detalles por el SP del origen. En Bolivia el combo de Simphony sí rearma las líneas (bo_combo):
    # ese caso sigue por la corrección del Doctor.
    if RE_SIN_DETALLES.search(ultimo) and "bo_combo" not in fixes:
        return "manual", [], motivo_sin_detalles((diag or {}).get("pais", ""), ultimo)
    if "bo_combo" in fixes and "bo_descuento" in fixes:
        fixes.remove("bo_descuento")
    contenido = [f for f in fixes if f != "bolivia"]
    if not ultimo and not contenido:
        return "reprocesar", [], "sin error registrado: se reprocesa"
    if not contenido and RE_SOLO_REPROCESO.search(ultimo):
        return "reprocesar", [], "CUF/CUFD o conexión con el SIN: lo regenera el reproceso"
    if contenido:
        if diag and diag.get("pais") == "BO" and "bolivia" not in fixes:
            fixes.append("bolivia")                     # Cuf/Cufd vacíos y fecha de Bolivia al subir
        return "corregir", fixes, "; ".join(DR.FIXES.get(f, f) for f in contenido)
    if diag is None:
        return "descargar", [], "hay que ver el DTO"
    if re.search(r"\b904\b|OBSERVADA", ultimo):         # nuevo v1.8: el SIN no dio motivo
        ctx = ctx or {}
        pista = (" Viajó en el paquete %s%s, después de la desconexión (%s)." % (
            ctx["paquete"], " (%s)" % ctx["envio_paquete"] if ctx.get("envio_paquete") else "", ctx.get("desconexion", "?"))
            if ctx.get("paquete") else "")
        return "corregir", ["reproceso", "bolivia"], ("SIN 904 OBSERVADA sin motivo.%s Lo más probable: emitida antes de la "
                                         "contingencia, fuera del evento significativo. Se re-emite en línea con la hora "
                                         "actual (reprocesarla tal cual no sirve)." % pista)
    return "manual", [], "el Doctor no tiene corrección automática para: %s" % ultimo[:160]


# --------------------------------------------------------------------------
# Un pedido completo
# --------------------------------------------------------------------------
def _guardar(carpeta, nombre, texto):
    os.makedirs(carpeta, exist_ok=True)
    r = os.path.join(carpeta, nombre)
    with open(r, "w", encoding="utf-8", newline="") as f:
        f.write(texto)
    return r


def _otra_vez(fn, log=print, espera=10):
    """Consultas de solo lectura: si la web no responde (lenta / intermitente) se reintenta una vez."""
    try:
        return fn()
    except ErrorWeb as ex:
        if not (getattr(ex, "tiempo", False) or (getattr(ex, "codigo", 0) or 0) >= 500):
            raise
        log("   la web no respondió (%s): se reintenta en %d s" % (ex, espera))
        time.sleep(espera)
        return fn()


def _enviar(fn, que, log=print):
    """Carga / reproceso: NO se repiten (se podría enviar dos veces). Si la web no responde a tiempo se sigue y se
    revisa el estado: con la plataforma lenta el pedido suele quedar 'pending' pero llega."""
    try:
        return fn(), True
    except ErrorWeb as ex:
        if not getattr(ex, "tiempo", False):
            raise
        log("   la web no respondió al %s a tiempo (lenta): no se repite, se revisa el estado" % que)
        return None, False


def procesar_pedido(cli, pedido, carpeta, desde, hasta, aplicar=False, log=print, esperar_estado=150, probar=False, borrar_idreq=False,
                    solo_descargar=False):
    """cambio v2.6: solo_descargar = busca el comprobante (autorizado o no) y guarda su DTO XML de mySatcom, sin leer
    errores, corregir, subir ni reprocesar. Devuelve dict(numero, comprobante, id, estado_antes, error, accion, fixes, resultado, archivos)."""
    res = dict(numero=pedido["numero"], comprobante="", id="", estado_antes="", error="", accion="", fixes=[],
               resultado="", archivos=[])
    rango_ui = (desde, hasta)                            # nuevo v1.9: el rango de la ventana, por si el del ticket falla
    f = fecha_ticket(pedido.get("fecha"))                # cambio v1.9: también fechas de Excel (número de serie)
    if f:                                                # nuevo v1.4: la fecha del ticket acota la consulta (±2 días)
        from datetime import timedelta
        desde, hasta = f - timedelta(days=2), f + timedelta(days=2)
    filas = _otra_vez(lambda: cli.buscar(pedido["numero"], desde, hasta, completo=pedido.get("completo", "")), log)
    if not filas and f and (desde, hasta) != rango_ui:   # nuevo v1.9: la fecha del ticket puede venir mal (día/mes)
        log("   %s: no está cerca de la fecha del ticket (%s); se busca en todo el rango" % (
            pedido["numero"], f.strftime("%d/%m/%Y")))
        desde, hasta = rango_ui
        filas = _otra_vez(lambda: cli.buscar(pedido["numero"], desde, hasta, completo=pedido.get("completo", "")), log)
    fila, motivo = elegir_fila(filas, pedido, probar or solo_descargar)
    if not filas:
        motivo = explicar_ausencia(cli.ultima)           # nuevo v1.9: cuántos trajo la web y qué números
    aplicar = aplicar and not probar and not solo_descargar   # la prueba y la descarga nunca suben ni reprocesan
    if not fila:
        res["resultado"] = motivo
        res["accion"] = "omitido"
        return res
    res.update(comprobante=fila["numero"], id=fila["id"], estado_antes=fila["estado"])
    log("%s: %s (%s), id %s" % (pedido["numero"], fila["numero"], fila["estado"], fila["id"]))
    if solo_descargar:                                   # nuevo v2.6: solo bajar el DTO XML
        dto = _otra_vez(lambda: cli.descargar(fila["id"]), log)
        if not cli.r.get("verificado"):
            marcar_verificado(cli.base)
            cli.r["verificado"] = "ahora"
        nombre = re.sub(r"[^\w\-]", "_", fila["numero"] or pedido["numero"])      # v2.7.1: todos en la MISMA carpeta
        res["archivos"].append(_guardar(carpeta, "DTO_%s_%s.xml" % (nombre, fila["id"]), dto))
        res.update(accion="descargado", resultado="DTO descargado (%s): %s" % (fila["estado"], res["archivos"][0]))
        return res
    eventos = _otra_vez(lambda: cli.eventos(fila["id"]), log)
    errores = errores_de_eventos(eventos)
    ctx = contexto_eventos(eventos)
    res["error"] = errores[0]["mensaje"] if errores else ""
    accion, fixes, motivo = decidir(errores, None, ctx)
    diag = None
    sub = os.path.join(carpeta, re.sub(r"[^\w\-]", "_", fila["numero"] or pedido["numero"]))
    if probar or accion != "reprocesar" or not RE_SOLO_REPROCESO.search(res["error"] or ""):
        dto = _otra_vez(lambda: cli.descargar(fila["id"]), log)
        if not cli.r.get("verificado"):                  # nuevo v1.4: buscar y descargar funcionaron en esta web
            marcar_verificado(cli.base)
            cli.r["verificado"] = "ahora"
        r_orig = _guardar(sub, "DTO_%s_original.xml" % fila["id"], dto)
        res["archivos"].append(r_orig)
        diag = DR.diagnosticar(r_orig)
        accion, fixes, motivo = decidir(errores, diag, ctx)
    if eventos:                                          # cambio v1.8: todo el Detalle Reporte, no solo los errores
        res["archivos"].append(_guardar(sub, "eventos.txt", "\n".join(
            "%s  %s  %s" % (e["hora"], e["evento"], e["mensaje"]) for e in eventos)))
    res.update(accion=accion, fixes=fixes, motivo=motivo)
    log("   %s -> %s (%s)" % (res["error"][:110] or "sin error", accion, motivo))
    if probar:
        res["accion"], res["resultado"] = "prueba", "OK: buscó, leyó %d evento(s) de error y bajó el DTO (%s)" % (
            len(errores), (diag or {}).get("tipo", "?"))
        return res
    if accion == "manual":
        res["resultado"] = motivo
        return res
    if borrar_idreq and accion in ("reprocesar", "corregir"):          # nuevo v2.6: opción de borrar el IdRequerimiento
        if not (res["archivos"] and res["archivos"][0].endswith(".xml")):
            dto = _otra_vez(lambda: cli.descargar(fila["id"]), log)
            res["archivos"].insert(0, _guardar(sub, "DTO_%s_original.xml" % fila["id"], dto))
        accion = res["accion"] = "corregir"                            # se sube el DTO (con el IdRequerimiento vacío)
        motivo = res["motivo"] = (motivo + " · " if motivo else "") + "con IdRequerimiento borrado"
    texto = None
    if accion == "corregir":
        dto = open(res["archivos"][0], encoding="utf-8").read()
        sin_sello = [f for f in fixes if f != "bolivia"]
        texto, hechas = DR.corregir_texto(dto, sin_sello)
        if borrar_idreq:                                               # nuevo v2.6: opcional, desmarcado por defecto
            texto = DR._vaciar(texto, "IdRequerimiento")
            hechas = list(hechas or []) + ["IdRequerimiento borrado"]
        if "bolivia" in fixes:                          # Cuf/Cufd vacíos ahora; la hora se pone al subir
            for t in ("Cuf", "Cufd", "ClaveAcceso"):
                texto = DR._vaciar(texto, t)
        r_corr = _guardar(sub, "DTO_%s_corregido.xml" % fila["id"], texto)
        res["archivos"].append(r_corr)
        partir = lambda t: re.sub(r">\s*<", ">\n<", t).splitlines()      # el DTO viene en una sola línea
        diff = DR.difflib.unified_diff(partir(dto), partir(texto), "original", "corregido", n=0, lineterm="")
        res["archivos"].append(_guardar(sub, "cambios.diff", "\n".join(diff)))
        res["hechas"] = hechas
    final = texto if texto is not None else (open(res["archivos"][0], encoding="utf-8").read()
                                             if res["archivos"] and res["archivos"][0].endswith(".xml") else "")
    alto = bloqueo_pagos_ec(final) or bloqueo_sin_lineas(final)   # n32 / v2.4: diferencias o factura vacía: no se sube
    if alto:
        res.update(accion="manual", resultado=alto)
        log("   " + alto)
        return res
    if not aplicar:
        res["resultado"] = "ENSAYO: %s · %s" % ("listo para subir y reprocesar" if accion == "corregir" else
                                                 "listo para reprocesar", motivo)
        return res
    if SS:
        SS.exigir_escritura("subir o reprocesar comprobantes en la web de mySatcom")
    if accion == "corregir":
        if "bolivia" in fixes:
            texto = DR.sellar_texto(texto)              # hora de Bolivia justo antes de subir (el SIN da 3 min)
        _guardar(sub, "DTO_%s_enviado.xml" % fila["id"], texto)
        n_antes = len(eventos)
        id_proc, ok = _enviar(lambda: cli.cargar("Comprobante_%s.xml" % fila["id"], texto, fila["id"]), "cargar el XML", log)
        log("   cargado (ID proceso %s)" % (id_proc or "?") if ok else "   carga sin confirmar")
        # cambio v1.5: la carga ya lo procesa; como en el caso a mano, se espera y solo si no quedó autorizado se
        # reprocesa (mySatcom regenera CUF/CUFD). 40 s: la hora sellada sigue dentro de los 3 minutos del SIN.
        fin, ahora = time.time() + 40, []
        while time.time() < fin:
            time.sleep(10)
            try:
                ahora = [f for f in cli.buscar(pedido["numero"], desde, hasta, fresco=True, completo=pedido.get("completo", ""))   # cambio v1.9: sin caché
                         if f["id"] == fila["id"]]
            except ErrorWeb:
                continue
            if ahora and RE_AUTORIZADO.search(ahora[0]["estado"] or ""):
                res["resultado"] = "AUTORIZADO"
                log("   autorizado con la carga")
                return res
            if ahora and es_recibido(ahora[0]["estado"]):          # nuevo v2.2
                res["resultado"] = "RECIBIDO por el ente (%s) con la carga" % ahora[0]["estado"]
                log("   recibido por el ente con la carga: no se reprocesa")
                return res
        # nuevo v2.2: la carga ya emite completo (lab 27/11). Si dejó eventos nuevos, el documento ya se envió: no se
        # reprocesa encima (sería un segundo envío al ente). Solo si la carga no hizo nada se reprocesa.
        try:
            despues = cli.eventos(fila["id"])
        except ErrorWeb:
            despues = []
        if len(despues) > n_antes:
            nuevos = errores_de_eventos(despues[n_antes:] if len(despues) > n_antes else despues)
            estado = ahora[0]["estado"] if ahora else "?"
            res["resultado"] = "cargado y procesado (estado %s)%s" % (
                estado, " · nuevo error: %s" % nuevos[0]["mensaje"][:140] if nuevos else "")
            log("   la carga ya lo procesó: no se reprocesa encima")
            return res
    _, ok = _enviar(lambda: cli.reprocesar(fila["id"]), "reproceso", log)
    log("   reproceso enviado" if ok else "   reproceso sin confirmar")
    res["resultado"] = "enviado" if ok else "enviado sin confirmar (web lenta)"
    fin = time.time() + esperar_estado
    while time.time() < fin:
        time.sleep(10)
        try:
            ahora = [f for f in cli.buscar(pedido["numero"], desde, hasta, fresco=True, completo=pedido.get("completo", ""))   # cambio v1.9: sin caché
                         if f["id"] == fila["id"]]
        except ErrorWeb:
            continue                                     # intermitencia: se vuelve a mirar en 10 s
        if ahora and RE_AUTORIZADO.search(ahora[0]["estado"] or ""):
            res["resultado"] = "AUTORIZADO"
            break
        if ahora and es_recibido(ahora[0]["estado"]):              # nuevo v2.2
            res["resultado"] = "RECIBIDO por el ente (%s)" % ahora[0]["estado"]
            break
        if ahora and ahora[0]["estado"] != fila["estado"]:
            res["resultado"] = "estado %s" % ahora[0]["estado"]
    if not res["resultado"].startswith(("AUTORIZADO", "RECIBIDO")):
        try:
            nuevos = errores_de_eventos(cli.eventos(fila["id"]))
        except ErrorWeb:
            nuevos = []
        if nuevos and nuevos[0]["mensaje"] != res["error"]:
            res["resultado"] += " · nuevo error: %s" % nuevos[0]["mensaje"][:140]
    return res


PENDIENTE = "pendiente: marca las que quieras y Ejecutar (en ensayo lee el error y propone la corrección)"


def fila_de_pedido(ped):
    """nuevo v2.4: lo que se ve en la tabla de un pedido recién cargado (Excel, pegado o rechazado de la web)."""
    return dict(numero=ped.get("numero", ""), comprobante=ped.get("completo", ""), error=ped.get("estado_web", ""),
                accion="", fixes=[], resultado=PENDIENTE)


def queda_marcado(r):
    """nuevo v2.4: tras ejecutar, la casilla sigue marcada solo si hay algo que subir/reprocesar; lo manual, omitido,
    bloqueado o con error se desmarca para que un segundo "Ejecutar" con "Subir y reprocesar" no lo toque."""
    return r.get("accion") in ("corregir", "reprocesar") and not str(r.get("resultado", "")).startswith(
        (BLOQUEO_PAGOS, SIN_DETALLES))


def informe(resultados):
    filas = []
    for r in resultados:
        filas.append("%-8s %-22s %-11s %-12s %s" % (r["numero"], r["comprobante"][:22], r["accion"][:11],
                                                   ",".join(r["fixes"])[:12], r["resultado"][:170]))   # cambio v1.9: cabe el porqué
    cuenta = OrderedDict()
    for r in resultados:
        k = "AUTORIZADO" if r["resultado"] == "AUTORIZADO" else r["accion"]
        cuenta[k] = cuenta.get(k, 0) + 1
    return "\n".join(["REPROCESO WEB mySatcom: %d pedido(s) | %s" % (len(resultados), " | ".join(
        "%s %d" % kv for kv in cuenta.items())), "", "%-8s %-22s %-11s %-12s %s" % (
        "Numero", "Comprobante", "Accion", "Correccion", "Resultado")] + filas)


def frase_cierre(resultados, aplicar):
    n = len(resultados)
    corr = sum(1 for r in resultados if r["accion"] == "corregir")
    rep = sum(1 for r in resultados if r["accion"] == "reprocesar")
    aut = sum(1 for r in resultados if r["resultado"] == "AUTORIZADO")
    if not aplicar:
        return ("Se revisaron %d comprobante(s) en mySatcom; se identificó el error de cada uno y se prepararon %d "
                "corrección(es) del XML" % (n, corr))
    return ("Se reprocesaron %d comprobante(s) desde mySatcom (%d con corrección del XML y %d por reproceso directo); "
            "%d quedaron autorizados" % (corr + rep, corr, rep, aut))


# --------------------------------------------------------------------------
# Interfaz
# --------------------------------------------------------------------------
QSS = """
QPlainTextEdit { background: @surface; border: 1px solid @line; border-radius: 10px; padding: 6px; font-family: @f_mono;
                 font-size: 12px; color: @ink; }
QLineEdit, QComboBox, QDateEdit { background: @surface2; border: 1px solid @line; border-radius: 6px; padding: 6px 10px; }
"""


def gui(ejecutar=True):
    import threading
    from PySide6.QtCore import QDate, Qt, Signal, QObject
    from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QFileDialog, QGridLayout,
                                   QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox,
                                   QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

    class Puente(QObject):
        linea = Signal(str)
        fila = Signal(dict)
        fin = Signal(str)
        pedir_codigo = Signal(int)                       # nuevo v2.5: el hilo pide el código del 2FA a la ventana

    def boton(texto, tipo="secundario", fn=None):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        return b

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Reproceso web mySatcom  v%s" % VERSION)
            self.setMinimumSize(960, 640)
            self.pedidos, self.resultados, self.hilo = [], [], None
            self.p = Puente()
            self.p.pedir_codigo.connect(self._dialogo_codigo)
            self._cod_ev, self._cod_val = threading.Event(), ""
            self.p.linea.connect(self.escribir)
            self.p.fila.connect(self.agregar_fila)
            self.p.fin.connect(self.terminar)
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 10)
            col.addWidget(QLabel("Reproceso web mySatcom", objectName="titulo"))
            l = QLabel("Entra a la web de mySatcom, busca cada factura del ticket, lee su error, baja el DTO, lo corrige "
                       "con el Doctor y lo reprocesa. Por defecto es un ENSAYO: no sube nada.", objectName="suave")
            l.setWordWrap(True)
            col.addWidget(l)
            g = QGridLayout()
            self.c_srv = QComboBox()
            self.c_srv.setEditable(False)
            self.e_usr, self.e_pwd, self.e_emi, self.e_pais = QLineEdit(), QLineEdit(), QLineEdit(), QLineEdit()
            self.recargar_recetas()
            self.c_srv.currentIndexChanged.connect(lambda _: self.al_cambiar_servidor())
            g.addWidget(QLabel("Servidor"), 0, 0)
            g.addWidget(self.c_srv, 0, 1)
            g.addWidget(boton("Aprender de un HAR…", fn=self.importar_har), 0, 2)
            self.e_pwd.setEchoMode(QLineEdit.EchoMode.Password)
            self.e_usr.setPlaceholderText("usuario de mySatcom")
            self.e_pwd.setPlaceholderText("clave (solo en memoria)")
            self.e_emi.setPlaceholderText("idEmisor (p. ej. 4)")
            g.addWidget(QLabel("Usuario"), 1, 0)
            g.addWidget(self.e_usr, 1, 1)
            g.addWidget(self.e_pwd, 1, 2)
            self.k_recordar = QCheckBox("Recordar usuario y clave en este equipo (cifrada)")
            self.k_recordar.setChecked(True)
            g.addWidget(self.k_recordar, 1, 3)
            g.addWidget(boton("Olvidar", fn=self.olvidar), 2, 3)
            self.e_pais.setPlaceholderText("código de país si el servidor tiene varios (591 Bolivia, 593 Ecuador…)")
            g.addWidget(QLabel("Emisor"), 2, 0)
            g.addWidget(self.e_emi, 2, 1)
            g.addWidget(self.e_pais, 2, 2)
            self.d_desde, self.d_hasta = QDateEdit(QDate.currentDate().addDays(-60)), QDateEdit(QDate.currentDate())
            for d in (self.d_desde, self.d_hasta):
                d.setCalendarPopup(True)
                d.setDisplayFormat("dd/MM/yyyy")
            fd = QHBoxLayout()
            fd.addWidget(self.d_desde)
            fd.addWidget(self.d_hasta)
            g.addWidget(QLabel("Fechas"), 3, 0)
            g.addLayout(fd, 3, 1)
            col.addLayout(g)
            fila = QHBoxLayout()
            fila.addWidget(boton("Excel del ticket…", "primario", self.abrir_ticket))
            fila.addWidget(boton("Pegar números…", fn=self.pegar))
            fila.addWidget(boton("Buscar rechazados en la web", fn=self.buscar_rechazados))   # nuevo v2.2
            self.l_ped = QLabel("Sin pedidos", objectName="suave")
            fila.addWidget(self.l_ped, 1)
            self.k_probar = QCheckBox("Probar con autorizadas")
            self.k_probar.setToolTip("Solo lectura: busca, lee el Detalle Reporte y baja el DTO aunque esté autorizada, "
                                     "para comprobar la receta. Nunca sube ni reprocesa.")
            fila.addWidget(self.k_probar)
            self.k_aplicar = QCheckBox("Subir y reprocesar (no es ensayo)")
            fila.addWidget(self.k_aplicar)
            self.k_bajar = QCheckBox("Solo descargar los DTO XML")          # nuevo v2.6
            self.k_bajar.setToolTip("Busca cada comprobante (autorizado o no) y guarda su DTO XML de mySatcom en la carpeta "
                                    "del lote. No lee errores, no corrige, no sube ni reprocesa.")
            fila.addWidget(self.k_bajar)
            self.k_idreq = QCheckBox("Borrar el IdRequerimiento")           # nuevo v2.6, opcional
            self.k_idreq.setToolTip("Opcional. Al subir el DTO corregido lo manda con el IdRequerimiento vacío "
                                    "(mySatcom lo trata como requerimiento nuevo). Desmarcado: se conserva.")
            fila.addWidget(self.k_idreq)
            self.b_ir = boton("Ejecutar", "primario", self.ejecutar)
            fila.addWidget(self.b_ir)
            col.addLayout(fila)
            self.t = QTableWidget(0, 6)
            self.t.setHorizontalHeaderLabels(["Número", "Comprobante", "Error", "Acción", "Corrección", "Resultado"])
            self.t.horizontalHeader().setStretchLastSection(True)
            col.addWidget(self.t, 2)
            self.log = QPlainTextEdit()
            self.log.setReadOnly(True)
            col.addWidget(self.log, 1)
            pie = QHBoxLayout()
            pie.addWidget(boton("Abrir carpeta del lote", fn=self.abrir_carpeta))
            pie.addWidget(boton("Copiar resumen", fn=self.copiar))
            pie.addStretch(1)
            col.addLayout(pie)
            self.carpeta = ""

        def recargar_recetas(self, elegir=None):
            self.recetas = cargar_recetas()
            self.c_srv.blockSignals(True)
            self.c_srv.clear()
            bases = OrderedDict((_base(_srv(v)[0]), n) for n, v in servidores().items())
            for k in self.recetas:
                bases.setdefault(k, k)
            for b, n in bases.items():
                r, de = receta_para(b, self.recetas)
                estado = ["otra versión de la web" if r.get("version_distinta") else
                          ("verificada" if r.get("verificado") else "sin verificar")]
                estado.append("carga " + ("aprendida" if r.get("cargar") else "pendiente"))
                self.c_srv.addItem("%s  ·  %s  ·  %s" % (n, b, ", ".join(estado)), b)
            if elegir:
                self.c_srv.setCurrentIndex(max(0, self.c_srv.findData(_base(elegir))))
            self.c_srv.blockSignals(False)
            self.al_cambiar_servidor()

        def al_cambiar_servidor(self):
            base = self.c_srv.currentData() or ""
            r = self.recetas.get(base) or {}
            a = leer_acceso(base) if base else {}
            self.e_usr.setText(a.get("usuario", ""))
            self.e_pwd.setText(a.get("clave", ""))
            self.e_emi.setText(a.get("emisor") or r.get("emisor", ""))
            self.e_pais.setText(a.get("pais") or r.get("pais", "") or pais_servidor(base))

        def olvidar(self):
            base = self.c_srv.currentData() or ""
            if base:
                olvidar_acceso(base)
                self.e_pwd.clear()
                self.escribir("Se olvidó el acceso guardado de %s." % base)

        def importar_har(self):
            ruta, _ = QFileDialog.getOpenFileName(self, "HAR de un caso hecho a mano", "", "HAR (*.har *.json)")
            if not ruta:
                return
            numero, ok = QInputDialog.getText(self, "Número buscado", "Número de comprobante que buscaste en la web "
                                              "mientras grababas (p. ej. 27349):")
            if not ok:
                return
            try:
                with open(ruta, encoding="utf-8-sig") as f:
                    rec, avisos = receta_de_har(json.load(f), numero.strip())
            except (OSError, ValueError) as ex:
                return QMessageBox.warning(self, "HAR", str(ex))
            guardar_receta(rec)
            self.recargar_recetas(rec["base"])
            QMessageBox.information(self, "Receta guardada", "%s\n\n%s\n\nBorra el HAR: trae cookies y la clave en texto "
                                    "plano." % (resumen_receta(rec), "\n".join(avisos) or "Todos los pasos encontrados."))

        def abrir_ticket(self):
            ruta, _ = QFileDialog.getOpenFileName(self, "Excel del ticket", "", "Excel o CSV (*.xlsx *.xlsm *.csv *.txt)")
            if ruta:
                self.cargar_pedidos(leer_ticket(ruta), "%%d factura(s) de %s" % os.path.basename(ruta))

        def pegar(self):
            t, ok = QInputDialog.getMultiLineText(self, "Números", "Un número por línea o separados por coma. También rango: 244046..78")
            if ok:
                try:
                    peds = pedidos_de_texto(t)
                except ValueError as ex:                 # rango al revés o demasiado grande
                    return QMessageBox.warning(self, "Rango", str(ex))
                self.cargar_pedidos(peds, "%d número(s) pegados")

        def cargar_pedidos(self, pedidos, etiqueta):
            """nuevo v2.4: la lista nueva se ve en la tabla, cada fila con su casilla (marcadas todas). Una lista nueva
            siempre arranca en ENSAYO: se desmarca "Subir y reprocesar"."""
            self.pedidos = list(pedidos)
            self.resultados = []
            self.l_ped.setText(etiqueta % len(self.pedidos))
            if self.k_aplicar.isChecked():
                self.k_aplicar.setChecked(False)
                self.escribir("Lista nueva: se desmarcó «Subir y reprocesar»; corre en ENSAYO hasta que lo marques.")
            self.t.setRowCount(0)
            for ped in self.pedidos:
                self.agregar_fila(fila_de_pedido(ped))
            if self.pedidos:
                self.escribir("%d en la lista: %s" % (len(self.pedidos), ", ".join(
                    p.get("completo") or p["numero"] for p in self.pedidos[:60]) + (" …" if len(self.pedidos) > 60 else "")))

        def buscar_rechazados(self):                     # nuevo v2.2: sin ticket, la propia web dice cuáles
            base = self.c_srv.currentData()
            receta, _ = receta_para(base or "", self.recetas)
            if not base or not receta.get("login"):
                return QMessageBox.warning(self, "Servidor", "Elige un servidor.")
            if not self.e_usr.text() or not self.e_pwd.text() or not self.e_emi.text().strip():
                return QMessageBox.warning(self, "Ingreso", "Falta usuario, clave o emisor.")
            desde, hasta = self.d_desde.date().toPython(), self.d_hasta.date().toPython()
            usr, pwd, emi, pais = self.e_usr.text().strip(), self.e_pwd.text(), self.e_emi.text().strip(), self.e_pais.text().strip()
            self.escribir("Buscando los no autorizados del emisor %s entre %s y %s…" % (emi, desde, hasta))

            def trabajo():
                try:
                    cli = ClienteWeb(receta)
                    cli.ingresar(usr, pwd, emi, pais, codigo_cb=self.codigo_2fa)
                    filas = cli.todas(desde, hasta)
                    peds = pedidos_de_web(filas)
                    self._encontrados = peds                 # cambio v2.4: se cargan en la tabla al terminar
                    est = OrderedDict()
                    for p in peds:
                        est[p["estado_web"]] = est.get(p["estado_web"], 0) + 1
                    self.p.linea.emit("%d comprobante(s) en el rango · %d sin autorizar: %s" % (
                        len(filas), len(peds), ", ".join("%s %d" % kv for kv in est.items()) or "ninguno"))
                    self.p.fin.emit("__pedidos__%d" % len(peds))
                except Exception as ex:
                    self.p.fin.emit(str(ex))
            threading.Thread(target=trabajo, daemon=True).start()

        def escribir(self, s):
            self.log.appendPlainText(s)

        def _dialogo_codigo(self, intento):             # nuevo v2.5: corre en el hilo de la ventana
            txt = "El portal pide el código de la doble autenticación.\nAbre Microsoft Authenticator y escribe el " \
                  "código de 6 dígitos (no se guarda)."
            if intento:
                txt = "Ese código no sirvió. Espera el siguiente de la app y escríbelo de nuevo."
            v, ok = QInputDialog.getText(self, "Doble autenticación", txt)
            self._cod_val = v.strip() if ok else ""
            self._cod_ev.set()

        def codigo_2fa(self, intento=0):                # nuevo v2.5: lo llama el hilo de trabajo y espera la respuesta
            self._cod_ev.clear()
            self.p.pedir_codigo.emit(intento)
            self._cod_ev.wait(300)
            v, self._cod_val = self._cod_val, ""
            return v

        def agregar_fila(self, r):
            i = r.get("_fila")                           # cambio v2.4: el resultado va en la fila de su pedido
            if i is None or i >= self.t.rowCount():
                i = self.t.rowCount()
                self.t.insertRow(i)
                marcado = True
            else:
                marcado = queda_marcado(r)
            for j, v in enumerate((r["numero"], r["comprobante"], r["error"][:90], r["accion"], ",".join(r["fixes"]),
                                   r["resultado"])):
                it = QTableWidgetItem(str(v))
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if j == 0:                               # nuevo v2.4: la casilla elige qué se ejecuta
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if marcado else Qt.CheckState.Unchecked)
                if j in (2, 5):
                    it.setToolTip(str(r["error"] if j == 2 else v))
                if j == 5 and AV and str(v).startswith((BLOQUEO_PAGOS, SIN_DETALLES)):   # n32 / v2.4: deslumbrante
                    AV.celda(it, AV.BLOQUEA)
                self.t.setItem(i, j, it)

        def marcados(self):
            """nuevo v2.4: [(fila, pedido)] de las casillas marcadas."""
            out = []
            for i, ped in enumerate(self.pedidos):
                it = self.t.item(i, 0)
                if it is not None and it.checkState() == Qt.CheckState.Checked:
                    out.append((i, ped))
            return out

        def ejecutar(self):
            base = self.c_srv.currentData()
            receta, de = receta_para(base or "", self.recetas)
            if not base or not receta.get("login"):
                return QMessageBox.warning(self, "Servidor", "Elige un servidor.")
            if not self.pedidos:
                return QMessageBox.warning(self, "Pedidos", "Carga el Excel del ticket o pega los números.")
            if not self.e_usr.text() or not self.e_pwd.text():
                return QMessageBox.warning(self, "Ingreso", "Falta usuario o clave.")
            elegidos = self.marcados()                   # nuevo v2.4: solo las filas marcadas
            if not elegidos:
                return QMessageBox.warning(self, "Pedidos", "No hay ninguna fila marcada en la tabla.")
            probar = self.k_probar.isChecked()
            borrar_idreq = self.k_idreq.isChecked()
            solo_descargar = self.k_bajar.isChecked()
            aplicar = self.k_aplicar.isChecked() and not probar and not solo_descargar
            falta = faltan(receta, aplicar)
            if falta:
                return QMessageBox.warning(self, "Receta incompleta", "A la receta le falta: %s.\n\n%s" % (
                    ", ".join(falta), "Graba un HAR haciendo esos pasos a mano y usa 'Aprender de un HAR…' (se suma a "
                    "lo que ya sabe)." if not aplicar or "login" in falta else "Para subir y reprocesar hace falta un "
                    "HAR con la carga del XML (abrir Cargar comprobantes y procesar uno de prueba en testing). Mientras "
                    "tanto corre en ensayo: deja el XML corregido para cargarlo a mano."))
            if aplicar:
                ok, motivo = misma_version(base, self.recetas)
                if not ok:
                    return QMessageBox.warning(self, "Carga y reproceso", motivo + "\n\nMientras tanto, el ensayo deja el "
                                               "XML corregido para cargarlo a mano.")
                if motivo:
                    self.escribir("Carga y reproceso: " + motivo)
                if SS and SS.solo_lectura():
                    return QMessageBox.warning(self, "Candado", "El candado de solo lectura está puesto.")
                if QMessageBox.question(self, "Confirmar", "Se van a SUBIR y REPROCESAR hasta %d comprobante(s) en %s.\n"
                                        "¿Seguir?" % (len(elegidos), base)) != QMessageBox.StandardButton.Yes:
                    return
            raiz = SS.carpeta_datos() if SS else os.path.dirname(os.path.abspath(__file__))
            self.carpeta = os.path.join(raiz, "reproceso_web", datetime.now().strftime("%Y%m%d_%H%M%S"))
            self.resultados = []
            for i, _ in elegidos:
                it = self.t.item(i, 5)
                if it is not None:
                    it.setText("en cola…")
            self.b_ir.setEnabled(False)
            desde = self.d_desde.date().toPython()
            hasta = self.d_hasta.date().toPython()
            usr, pwd, emi = self.e_usr.text().strip(), self.e_pwd.text(), self.e_emi.text().strip()
            pais = self.e_pais.text().strip()
            recordar = self.k_recordar.isChecked()
            if de:
                self.escribir("Receta tomada de %s (misma aplicación)." % de)

            def trabajo():
                try:
                    cli = ClienteWeb(receta)
                    self.p.linea.emit("Ingresando a %s…" % base)
                    cli.ingresar(usr, pwd, emi, pais, codigo_cb=self.codigo_2fa)
                    if recordar:                         # solo después de un ingreso correcto
                        ok = guardar_acceso(base, usr, pwd, emi, pais)
                        self.p.linea.emit("Acceso guardado (cifrado) para %s." % base if ok else
                                          "No se guardó la clave: este equipo no tiene DPAPI (solo Windows).")
                    for i, ped in elegidos:
                        try:
                            r = procesar_pedido(cli, ped, self.carpeta, desde, hasta, aplicar, self.p.linea.emit,
                                                probar=probar, borrar_idreq=borrar_idreq,
                                                solo_descargar=solo_descargar)
                        except Exception as ex:
                            r = dict(numero=ped["numero"], comprobante="", id="", estado_antes="", error="",
                                     accion="error", fixes=[], resultado=str(ex)[:200], archivos=[])
                        r["_fila"] = i
                        self.resultados.append(r)
                        self.p.fila.emit(r)
                    self.p.fin.emit("")
                except Exception as ex:
                    self.p.fin.emit(str(ex))
            self.hilo = threading.Thread(target=trabajo, daemon=True)
            self.hilo.start()

        def terminar(self, error):
            self.b_ir.setEnabled(True)
            if error.startswith("__pedidos__"):          # nuevo v2.2: terminó "Buscar rechazados"
                # cambio v2.4: los números quedan en la tabla, listos para elegir y ejecutar
                self.cargar_pedidos(getattr(self, "_encontrados", []), "%d sin autorizar encontrados en la web")
                return
            if error:
                self.escribir("ERROR: " + error)
                return
            texto = informe(self.resultados)
            _guardar(self.carpeta, "_resumen_descarga.txt" if self.k_bajar.isChecked() else "resumen.txt", texto)
            self.escribir("\n" + texto)
            if self.k_bajar.isChecked():
                self.escribir("DTO descargados: %d de %d. Botón «Abrir carpeta del lote»." % (
                    sum(1 for r in self.resultados if r["accion"] == "descargado"), len(self.resultados)))
            if SS and SS.incidente_actual():
                SS.anotar_evidencia("Reproceso web", "Reproceso web mySatcom",
                                    frase_cierre(self.resultados, self.k_aplicar.isChecked()), texto,
                                    [a for r in self.resultados for a in r["archivos"]])

        def abrir_carpeta(self):
            if self.carpeta and os.path.isdir(self.carpeta):
                os.startfile(self.carpeta) if hasattr(os, "startfile") else None

        def copiar(self):
            QApplication.clipboard().setText(informe(self.resultados))

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    if ST:
        ST.preparar(app)
        app.setStyleSheet(ST.hoja(QSS, ST.TEMA))
    v = Ventana()
    if ST:
        ST.pulir(v, tema=ST.TEMA)
    v.show()
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    ap = argparse.ArgumentParser(description="Reproceso de comprobantes por la web de mySatcom.")
    ap.add_argument("--har", help="arma la receta desde un HAR de Chrome")
    ap.add_argument("--numero", default="", help="con --har: el número que se buscó")
    ap.add_argument("--ticket", help="Excel/CSV del ticket con los números")
    ap.add_argument("--numeros", help="números separados por coma")
    ap.add_argument("--rechazados", action="store_true", help="sin ticket: toma de la web los no autorizados del rango")
    ap.add_argument("--servidor", help="base de la receta (p. ej. http://129.80.150.193)")
    ap.add_argument("--usuario")
    ap.add_argument("--emisor", default="")
    ap.add_argument("--pais", default="", help="código de país en servidores con varios (591, 593…)")
    ap.add_argument("--dias", type=int, default=60)
    ap.add_argument("--aplicar", action="store_true", help="sube y reprocesa (sin esto es ensayo)")
    ap.add_argument("--probar", action="store_true", help="solo lectura con facturas ya autorizadas (prueba la receta)")
    ap.add_argument("--solo-descargar", action="store_true", help="solo baja el DTO XML de cada comprobante (no corrige ni sube)")
    ap.add_argument("--borrar-idreq", action="store_true", help="opcional: sube el DTO con el IdRequerimiento vacío")
    ap.add_argument("--salida", default="")
    ap.add_argument("--sin-animacion", action="store_true")
    a = ap.parse_args(argv)
    if a.har:
        with open(a.har, encoding="utf-8-sig") as f:
            rec, avisos = receta_de_har(json.load(f), a.numero)
        print("Receta de %s guardada en %s\n%s" % (rec["base"], guardar_receta(rec), resumen_receta(rec)))
        for x in avisos:
            print("  AVISO " + x)
        print("Borra el HAR: trae cookies y la clave en texto plano.")
        return 0
    if a.ticket or a.numeros or a.rechazados:
        recetas = cargar_recetas()
        base = _base(a.servidor) if a.servidor else next(iter(recetas), "")
        receta, de = receta_para(base, recetas) if base else ({}, "")
        if not receta.get("login"):
            print("No hay receta para %s: primero --har" % (base or "el servidor"))
            return 2
        if de:
            print("Receta tomada de %s" % de)
        recetas = {base: receta}
        pedidos = leer_ticket(a.ticket) if a.ticket else (pedidos_de_texto(a.numeros) if a.numeros else [])
        falta = faltan(recetas[base], a.aplicar)
        if falta:
            print("A la receta le falta: %s (graba un HAR con esos pasos y usa --har)" % ", ".join(falta))
            return 2
        cli = ClienteWeb(recetas[base])
        g = leer_acceso(base)
        usr = a.usuario or g.get("usuario") or input("Usuario: ")
        pwd = g.get("clave") if g.get("clave") and usr == g.get("usuario") else getpass.getpass("Clave: ")
        cli.ingresar(usr, pwd, a.emisor or g.get("emisor") or None, a.pais or g.get("pais") or pais_servidor(base) or None,
                    codigo_cb=lambda i: input("Código de Authenticator: "))
        if a.aplicar:
            ok, motivo = misma_version(base)
            if not ok:
                print(motivo)
                return 2
        from datetime import timedelta
        hasta = datetime.now()
        desde = hasta - timedelta(days=a.dias)
        if a.rechazados:                                 # nuevo v2.2
            pedidos = pedidos_de_web(cli.todas(desde, hasta))
            print("%d sin autorizar en la web" % len(pedidos))
        salida = a.salida or os.path.join(os.getcwd(), "reproceso_web_%s" % hasta.strftime("%Y%m%d_%H%M%S"))
        res = []
        for p in pedidos:
            try:
                res.append(procesar_pedido(cli, p, salida, desde, hasta, a.aplicar, probar=a.probar,
                                          borrar_idreq=a.borrar_idreq, solo_descargar=a.solo_descargar))
            except Exception as ex:
                res.append(dict(numero=p["numero"], comprobante="", accion="error", fixes=[], resultado=str(ex)[:200],
                                error="", archivos=[]))
        print(informe(res))
        _guardar(salida, "resumen.txt", informe(res))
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
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # cambio v2.3: aunque lo lancen desde otra carpeta
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Reproceso web mySatcom")
    sys.exit(main())
