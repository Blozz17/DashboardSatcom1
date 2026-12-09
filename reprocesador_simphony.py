#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reprocesador_simphony.py - Reprocesador de comprobantes de Simphony por el Swagger del Api Integraciones (8098).
Centro de herramientas SatcomLa. Es el equivalente, para Simphony, del Reprocesador de tramas de Opera (FLIP).

Flujo (todo desde la ventana, con ensayo por defecto):
  1. Conexion: lee el appsettings.json del Api Integraciones (Emisor, cadena de conexion, puerto, plantilla) y
     desofusca lo ofuscado (UsuarioApiClient/ClaveApiClient: ClsString.OfuscarCadena). Prueba la BD (fiscalDB) y el
     Swagger (/api/Version y /api/Harmony/probarconexion).
  2. Documento: se pega o se carga el payload de Oracle (<OraPayloadEntity>) o el requerimiento de mySatcom
     (<Requerimiento>, por ejemplo el que se corrigio con Claude). Si viene "encriptado" se decodifica:
     Base64 + gzip (ClsCompresion.ComprimirCadenaUTF8 / ComprimirCadenaGzip) o texto ofuscado (OfuscarCadena).
  3. Secuencial: muestra fiscalDB.SECUENCIALES y reserva numeros (UPDLOCK/HOLDLOCK, una sola fila, solo hacia
     adelante, dentro del rango, control de concurrencia; ensayo = ROLLBACK).
  4. Envio: POST /api/Harmony/PruebaV2 (DtoRequestApiPos) con el payload original y una plantilla XSLT:
       - payload  -> la plantilla del Api (o la que se elija) + el campo SecuenciaDocumento con el numero reservado;
       - requerimiento -> una plantilla "literal" que devuelve ese requerimiento tal cual (con SecuenciaDocumento).
     GenericManager.GenerarSecuencial usa SecuenciaDocumento si es > 0 y no toca SECUENCIALES. FechaEmision sale del
     payload (CurrentDateTime) o del requerimiento: se conserva la fecha original de la venta.
     "Vista previa" usa /api/Harmony/TransformarRequerimiento (solo transforma: no crea transaccion ni envia).

Hallazgos en que se basa (Api Integraciones 2.5.1.1, lab 28/11/2026, IL de las DLL):
  * /api/Harmony/<pais> recibe multipart/form-data (payloadSatcom); no hay endpoint que procese un Requerimiento
    ya armado para CR; PruebaV2 = ProcesarPayload(pais, payload, xsltReq, xsltResp, esPrueba, multiEmisor, autofirmado).
  * Con esPrueba = true PayloadManagerCr pone Secuencia 0000000000 (no gasta secuencial).
  * En CR, Codigo 01 sin datos de cliente pasa a 04 (tiquete) en ValidarTipoDocumento: el secuencial es el 04.
  * La plantilla por defecto del lab (Api\\Templates\\XSLT\\PAYLOAD_TO_REQ) es la de Ecuador y viene en Base64.

Las claves nunca se muestran ni se escriben en el log.
"""
import base64
import binascii
import gzip
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

import satcom_core as SC                                   # nuevo v1.12.1: núcleo común (ofuscación)

VERSION = "1.16"  # cambio 1.16 (09/12/2026): respeta los mensajes no_reenviar del catalogo del Doctor (ya autorizado en el ente, NC sin referencia, etc.): camino NADA en vez de reenviar. Antes 1.15 (07/12/2026, Julian): Configuración efectiva del Api Integraciones (appsettings en solo lectura, claves ocultas, avisos que explican casos; contexto_api para otras herramientas; Salud usa reintentos de consulta). Antes 1.14:  # cambio 1.14 (04/12/2026): MARINA: busqueda en carpetas en hilo con Detener y tope, serie 001-00002-01-n y clave en carpetas, Traer problemas de fiscalDB, Salud de fiscalDB (tasa, tendencia, proyeccion), CSV, pais por fiscalDB, Version 404 informativo, botones en dos filas. Antes 1.13:  # cambio 1.13 (03/12/2026, MARINA): TF_ESTADO 0 no es autorizado, manda TF_ESTADO_COMPROBANTE; numero flexible en la BD (5217, 001-00002-01-..., consecutivo de 20, clave de 50). Antes: cambio 1.12.5 (03/12/2026): búsqueda en carpetas más flexible (prefijo pegado o solo el número, columna «como», dentro del XML). 1.12.4: «PowerShell para el CAPS» busca dentro de los XML de NoAuthorized* la lista del cliente (solo lectura). 1.12.3 (03/12/2026, lab): CodigoEmisor 0 ya no bloquea en falso, aviso de respuesta vacía del Api y de fila en estado 6 tras el envío real. 1.12.2: decide con el mensaje y la regla por pais (brujula: CR consecutivo usado, rechazos de contenido, ya en el ente), estados sin confirmar no se tocan, aviso de reintentos en bucle y de cheque repetido, reserva real con confirmacion, hora del pais. 1.12.1: ofuscación desde satcom_core. 1.12: ClaveTecnica/Pin de Colombia antes de enviar; v1.11: config arriba

RUTA_APPSETTINGS = r"C:\MySatcom\Satcom.Api.Integracion\appsettings.json"
PAISES = ("cr", "col", "ec", "pa", "pe", "hn", "py", "BOV2")
PAIS_ENUM = {"col": 57, "cr": 506, "ec": 593, "pa": 507, "pe": 51, "hn": 504, "py": 595, "BOV2": 591}
PAIS_NOMBRE = {"col": "Colombia", "cr": "CostaRica", "ec": "Ecuador", "pa": "Panama", "pe": "Peru",
               "hn": "Honduras", "py": "Paraguay", "BOV2": "Bolivia"}
RUTA_VERSION = "api/Version"
RUTA_PROBAR = "api/Harmony/probarconexion"
RUTA_TRANSFORMAR = "api/Harmony/TransformarRequerimiento"
RUTA_ENVIAR = "api/Harmony/PruebaV2"
CAMPO_SECUENCIA = "SecuenciaDocumento"
MAX_RESERVA = 500
SENSIBLES = ("password", "clave", "pwd", "secret", "token")


# =========================================================================== ofuscacion / "descriptador"
# cambio v1.12.1: la ofuscación vive en satcom_core (núcleo común); aquí quedan los mismos nombres.
desofuscar = SC.desofuscar                               # ClsString.LeerCadenaOfuscada
ofuscar = SC.ofuscar                                     # ClsString.OfuscarCadena
desofuscar2 = SC.desofuscar2                             # ClsString.LeerCadenaOfuscada2
ofuscar2 = SC.ofuscar2                                   # ClsString.OfuscarCadena2
_relleno_01 = SC._relleno_01


def _parece_base64(s):
    s = re.sub(r"\s+", "", s or "")
    return len(s) >= 8 and len(s) % 4 == 0 and re.fullmatch(r"[A-Za-z0-9+/]*={0,3}", s) is not None


def decodificar(texto):
    """Quita las capas de "encriptado" que usa Satcom (no hay cifrado con clave en el Api 2.5.1.1):
    Base64 + [4 bytes de largo] + gzip (ComprimirCadenaUTF8), Base64 + gzip (ComprimirCadenaGzip), Base64 de texto
    ofuscado (OfuscarCadena) o Base64 simple. Devuelve (texto, [pasos])."""
    s = (texto or "").strip().lstrip("\ufeff")
    pasos = []
    for _ in range(5):
        if s.startswith("<"):
            break
        if not _parece_base64(s):
            d2 = desofuscar2(s)                                 # OfuscarCadena2: Base64 al reves
            if d2 != s:
                s = d2.strip()
                pasos.append("ofuscado v2 (OfuscarCadena2)")
                continue
            break
        b = base64.b64decode(re.sub(r"\s+", "", s))
        if len(b) > 6 and b[4:6] == b"\x1f\x8b":
            s = gzip.decompress(b[4:]).decode("utf-8-sig")
            pasos.append("comprimido (Base64 + largo + gzip, ComprimirCadenaUTF8)")
        elif b[:2] == b"\x1f\x8b":
            crudo = gzip.decompress(b)
            try:
                s = crudo.decode("utf-8-sig")
            except UnicodeDecodeError:
                s = crudo.decode("latin-1")
            pasos.append("comprimido (Base64 + gzip)")
        else:
            try:
                d = b.decode("utf-8-sig")
            except UnicodeDecodeError:
                break
            if len(d) >= 2 and len(d) % 2 == 0 and _relleno_01(d):
                s = d[::2]
                pasos.append("ofuscado (OfuscarCadena)")
            else:
                s = d
                pasos.append("Base64")
        s = s.strip().lstrip("\ufeff")
    return s, pasos


# =========================================================================== appsettings
def _parsear_conexion(cadena):
    p = {}
    for parte in (cadena or "").split(";"):
        if "=" in parte:
            k, v = parte.split("=", 1)
            p[k.strip().lower()] = v.strip()
    integrada = (p.get("integrated security") or p.get("trusted_connection") or "").lower() in ("true", "yes", "sspi")
    return {"servidor": p.get("data source") or p.get("server") or "", "base": p.get("initial catalog") or p.get("database") or "",
            "usuario": p.get("user id") or p.get("uid") or "", "clave": p.get("password") or p.get("pwd") or "",
            "win_auth": integrada}


def leer_appsettings(ruta=RUTA_APPSETTINGS):
    """Lee lo que necesita la herramienta. Usuario/clave del ApiClient y de la BD quedan en memoria (no se muestran)."""
    with open(ruta, encoding="utf-8-sig") as f:
        j = json.load(f)
    m = j.get("MySatcomConfig") or {}
    puerto = (j.get("PortConfig") or {}).get("WebApiPort") or 8098
    carpeta = os.path.dirname(os.path.abspath(ruta))
    recursos = m.get("WebService_Resources_Path") or "Templates"
    xslt_dir = m.get("DirectoryXSLT") or "XSLT"
    nombre_req = m.get("Name_File_Request") or "PAYLOAD_TO_REQ"
    nombre_resp = m.get("Name_File_Response") or "REQUERIMIENTO_TO_RESPONSE"                    # v1.11
    dir_xslt = os.path.join(carpeta, "Api", recursos, xslt_dir)                                   # GetFileName: <exe>\Api\<recursos>
    conn = _parsear_conexion(m.get("CadenaConexionBDD") or m.get("fiscalDBEntities") or "")
    if not conn["base"]:
        conn["base"] = "fiscalDB"
    return {"ruta": ruta, "emisor": m.get("Emisor") or "", "cliente": m.get("NombreCliente") or "",
            "ambiente_pruebas": bool(m.get("AmbientePruebas")), "multi_emisor": bool(m.get("EsMultiEmisor")),
            "auto_firmado": bool(m.get("EsAutoFirmado")), "comprimido": bool(m.get("EsComprimido")),
            "canal": m.get("CanalEnvio") or "", "url_api": "http://localhost:%s/" % puerto, "puerto_api": puerto,
            "url_apiclient": m.get("UrlApiClient") or "",
            "usuario_apiclient": desofuscar(m.get("UsuarioApiClient") or ""),
            "clave_apiclient": desofuscar(m.get("ClaveApiClient") or ""),
            "conn": conn, "recursos": recursos, "xslt_dir": xslt_dir, "dir_xslt": dir_xslt,
            "nombre_req": nombre_req, "nombre_resp": nombre_resp,
            "plantilla": os.path.join(dir_xslt, nombre_req + ".xslt"),
            "plantilla_resp": os.path.join(dir_xslt, nombre_resp + ".xslt")}


PAIS_POR_CODIGO = {57: "Colombia", 506: "Costa Rica", 593: "Ecuador", 507: "Panama", 51: "Peru", 504: "Honduras",
                   595: "Paraguay", 591: "Bolivia"}
RUTA_POR_CODIGO = {57: "col", 506: "cr", 593: "ec", 507: "pa", 51: "pe", 504: "hn", 595: "py", 591: "BOV2"}


def plantilla_info(ruta):
    """nuevo v1.11: (existe, en_base64, bytes) de una plantilla XSLT."""
    try:
        with open(ruta, "rb") as f:
            b = f.read()
    except OSError:
        return False, False, 0
    t = b.decode("utf-8-sig", "replace").strip()
    return True, not t.startswith("<"), len(b)


def _plantilla_linea(nombre, clave, valor, ruta):
    existe, b64, n = plantilla_info(ruta)
    return "    %s (%s=%s): %s  -> %s" % (nombre, clave, valor, ruta, ("existe, %d bytes%s" % (n, ", en Base64" if b64 else "")) if existe
                                       else "NO EXISTE")


def resumen_config(c, pais="", portal="", carpetas=(), mysatcom_config=None, configs_pos=None):
    """Resumen de la configuracion Satcom cargada, con el origen de cada dato. Nunca muestra claves, usuarios ni
    cadenas de conexion (solo servidor y base)."""
    cn = c["conn"]
    ms = mysatcom_config if mysatcom_config is not None else RUTA_MYSATCOM_CONFIG
    pos = [p for p in (configs_pos if configs_pos is not None else CONFIGS_POS_API) if os.path.isfile(p)]
    lin = ["Api Integraciones: %s" % c["ruta"],
           "  Emisor %s | Cliente %s | EsMultiEmisor %s | AmbientePruebas %s | Pais %s | CanalEnvio %s | EsComprimido %s   [appsettings]" % (
               c["emisor"] or "-", c["cliente"] or "-", "si" if c["multi_emisor"] else "no", "si" if c["ambiente_pruebas"] else "no",
               pais or "?", c["canal"] or "-", "si" if c["comprimido"] else "no"),
           "  Api (PortConfig.WebApiPort=%s): %s | ApiClient (UrlApiClient): %s | Portal: %s   [appsettings / campo Portal]" % (
               c.get("puerto_api", ""), c["url_api"], c["url_apiclient"] or "-", portal or "-"),
           "  BD: %s / %s, %s   [appsettings: CadenaConexionBDD; usuario y clave ocultos]" % (
               cn["servidor"] or "-", cn["base"], "autenticacion Windows" if cn["win_auth"] else "usuario SQL configurado"),
           "  ApiClient: usuario y clave %s   [appsettings: UsuarioApiClient/ClaveApiClient, ocultos]" % (
               "configurados" if c.get("usuario_apiclient") else "no configurados"),
           "  Plantillas en Api\\<WebService_Resources_Path=%s>\\<DirectoryXSLT=%s>:" % (c.get("recursos", ""), c.get("xslt_dir", "")),
           _plantilla_linea("PAYLOAD_TO_REQ", "Name_File_Request", c.get("nombre_req", ""), c["plantilla"]),
           _plantilla_linea("RESPUESTA", "Name_File_Response", c.get("nombre_resp", ""), c.get("plantilla_resp", ""))]
    if ms and os.path.isfile(ms):
        buzon = [p for e, k, p in rutas_de_config(ms) if re.search(r"(?i)buzon", k)]
        lin.append("mySatcom.config: %s  (buzones: %s)" % (ms, ", ".join(buzon) or "-"))
    else:
        lin.append("mySatcom.config: no encontrado (%s)" % ms)
    lin.append("Config del POS API: %s" % (", ".join(pos) if pos else "no esta en las rutas habituales (usa 'Cambiar config...' o 'Leer config...')"))
    if carpetas:
        lin.append("Carpetas de buscar: %d (%d existen): %s" % (len(carpetas), sum(os.path.isdir(p) for _, p in carpetas),
                                                               ", ".join(p for _, p in carpetas if os.path.isdir(p))))
    return "\n".join(lin)


# =========================================================================== configuracion efectiva (nuevo 1.15, 07/12/2026)
# La pantalla «Configuraciones» del Api Integraciones (localhost:8099/configuraciones) lee y escribe el appsettings.json
# (MySatcomConfig); no vive en fiscalDB. Aqui se lee en solo lectura, se ocultan claves/usuarios/cadenas de conexion y se
# marcan los valores que suelen explicar casos. Otras herramientas pueden usar contexto_api(ruta).
_CFG_SENSIBLE = re.compile(r"(?i)(clave|passw|pwd|secret|token|usuario|user|bdd(user|password)|clientid|cadenaconexion|connection|entities)")
_CFG_VALOR_SENSIBLE = re.compile(r"(?i)(password\s*=|pwd\s*=|user\s*id\s*=|uid\s*=|://[^/\s:@]+:[^/\s@]+@)")


def _aplanar_cfg(o, prefijo=""):
    plano = {}
    if isinstance(o, dict):
        for k, v in o.items():
            plano.update(_aplanar_cfg(v, "%s.%s" % (prefijo, k) if prefijo else str(k)))
    elif isinstance(o, list):
        plano[prefijo] = ", ".join(str(x) for x in o)
    else:
        plano[prefijo] = o
    return plano


def leer_config_api(ruta=RUTA_APPSETTINGS):
    """Todas las llaves del appsettings.json del Api Integraciones, aplanadas ('MySatcomConfig.CanalEnvio': valor).
    Los valores quedan en memoria; para mostrar usar valor_config_visible."""
    with open(ruta, encoding="utf-8-sig") as f:
        texto = f.read()
    try:
        j = json.loads(texto)
    except ValueError:
        j = json.loads(re.sub(r"(?m)^\s*//.*$", "", texto))       # appsettings con comentarios
    return _aplanar_cfg(j)


def es_llave_sensible(llave, valor=""):
    nombre = str(llave).rsplit(".", 1)[-1]
    return bool(_CFG_SENSIBLE.search(nombre) or _CFG_VALOR_SENSIBLE.search(str(valor or "")))


def valor_config_visible(llave, valor):
    """Lo que se puede mostrar: las claves, usuarios y cadenas de conexion nunca salen en claro."""
    if valor is None or str(valor).strip() == "":
        return "(sin valor)"
    if es_llave_sensible(llave, valor):
        s = str(valor)
        if re.search(r"(?i)(data source|server)\s*=", s):
            c = _parsear_conexion(s)
            return "servidor %s / base %s (usuario y clave ocultos)" % (c["servidor"] or "-", c["base"] or "-")
        return "(oculto)"
    return str(valor)


def _cfg_bool(v):
    if isinstance(v, bool):
        return v
    s = str(v if v is not None else "").strip().lower()
    return True if s in ("true", "1", "si", "yes") else False if s in ("false", "0", "no") else None


def _cfg_int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _m(plano, llave):
    return plano.get("MySatcomConfig." + llave)


def contexto_api(plano_o_ruta=RUTA_APPSETTINGS):
    """Lo que ayuda a explicar un caso, para cualquier herramienta de Simphony. {} si no se puede leer."""
    try:
        plano = plano_o_ruta if isinstance(plano_o_ruta, dict) else leer_config_api(plano_o_ruta)
    except Exception:
        return {}
    reint, cada = _cfg_int(_m(plano, "ReintentosConsultaComprobante")), _cfg_int(_m(plano, "ConsultarEstadoComprobanteCada"))
    return {"canal": str(_m(plano, "CanalEnvio") or ""), "url_apiclient": str(_m(plano, "UrlApiClient") or ""),
            "ambiente_pruebas": _cfg_bool(_m(plano, "AmbientePruebas")),
            "consultar_estado": _cfg_bool(_m(plano, "ConsultarEstadoComprobante")),
            "reintentos_consulta": reint, "consultar_cada_min": cada,
            "horas_consulta": round(reint * cada / 60.0, 1) if reint and cada else None,
            "enviar_pendientes_cada": _cfg_int(_m(plano, "EnviarPendientesCada")),
            "purgar_bdd": _cfg_bool(_m(plano, "PurgarDatosBDD")), "retencion_dias": _cfg_int(_m(plano, "TiempoRetencionBDD")),
            "hora_purga": _m(plano, "HoraEjecucionPurgaBDD"), "purgar_archivos": _cfg_bool(_m(plano, "PurgarArchivos")),
            "pos_enviar": _cfg_bool(_m(plano, "PosEnviar")), "envio_sincrono": _cfg_bool(_m(plano, "EnvioSincrono")),
            "tipo_app": str(_m(plano, "TipoAPP") or ""), "emisor": str(_m(plano, "Emisor") or "")}


def alertas_config(plano):
    """[(tono, llave, texto)] con tono 'bad' | 'warn' | 'info'. Solo valores que explican casos."""
    c = contexto_api(plano)
    a = []
    if c.get("ambiente_pruebas"):
        a.append(("warn", "AmbientePruebas", "AmbientePruebas=True: el Api trabaja contra PRUEBAS. En un cliente en producción "
                                             "explica que nada llegue al ente."))
    if c.get("pos_enviar") is False:
        a.append(("bad", "PosEnviar", "PosEnviar=False: el Api no envía lo que llega del POS."))
    if c.get("consultar_estado") is False:
        a.append(("bad", "ConsultarEstadoComprobante", "ConsultarEstadoComprobante=False: no se consulta el estado; "
                                                       "TF_ESTADO_COMPROBANTE no se actualiza solo (mirar en el portal)."))
    elif c.get("horas_consulta"):
        a.append(("info", "ReintentosConsultaComprobante", "Consulta el estado hasta %d veces cada %d min (~%s h). Lo que siga "
                  "«En proceso» después de eso probablemente ya no se actualiza solo (por confirmar en el código del Api)." % (
                      c["reintentos_consulta"], c["consultar_cada_min"], c["horas_consulta"])))
    if c.get("enviar_pendientes_cada"):
        a.append(("info", "EnviarPendientesCada", "Reintenta TF_ESTADO -1, 1 y 5 cada %d min (spfdb_obtener_transacciones_pendientes)."
                  % c["enviar_pendientes_cada"]))
    if c.get("purgar_bdd"):
        a.append(("warn", "PurgarDatosBDD", "PurgarDatosBDD=True: borra de fiscalDB lo de más de %s días (a las %s h). "
                  "Lo más viejo solo está en carpetas (NoAuthorized*)." % (c.get("retencion_dias") or "?", c.get("hora_purga") or "?")))
    if c.get("purgar_archivos"):
        a.append(("warn", "PurgarArchivos", "PurgarArchivos=True: también limpia archivos; un documento viejo puede ya no estar en carpetas."))
    if c.get("canal"):
        falta = c["canal"].lower().startswith("apiclient") and not c.get("url_apiclient")
        a.append(("bad" if falta else "info", "CanalEnvio", "CanalEnvio=%s%s" % (
            c["canal"], " pero UrlApiClient está vacío" if falta else (" (UrlApiClient %s)" % c["url_apiclient"] if c.get("url_apiclient") else ""))))
    if c.get("envio_sincrono"):
        a.append(("info", "EnvioSincrono", "EnvioSincrono=True: el POS espera la respuesta del ente al cerrar el cheque (más lento)."))
    if c.get("tipo_app") and c["tipo_app"].lower() != "simphony":
        a.append(("warn", "TipoAPP", "TipoAPP=%s (no Simphony): revisar si es el Api correcto." % c["tipo_app"]))
    if _cfg_bool(plano.get("SyncOptions.Enabled")) or _cfg_bool(plano.get("SyncOptions.ReplicationEnabled")):
        a.append(("info", "SyncOptions", "Replicación activa (TRANSACCION_FE_SYNC): lo autorizado se replica en lotes."))
    return a


def texto_config_efectiva(ruta=RUTA_APPSETTINGS, plano=None):
    """Reporte de solo lectura: avisos y todas las llaves por sección, con lo sensible oculto."""
    plano = plano if plano is not None else leer_config_api(ruta)
    marca = {"bad": "[!!]", "warn": "[!]", "info": "[i]"}
    lin = ["Configuración efectiva del Api Integraciones (lo mismo que localhost:8099/configuraciones; claves ocultas): %s" % ruta]
    al = alertas_config(plano)
    if al:
        lin.append("Lo que puede explicar un caso:")
        lin += ["  %s %s" % (marca[t], txt) for t, _, txt in al]
    seccion = None
    for llave in sorted(plano, key=lambda k: (k.split(".", 1)[0] != "MySatcomConfig", k.lower())):
        sec, nombre = (llave.split(".", 1) + [""])[:2] if "." in llave else ("(raíz)", llave)
        if sec != seccion:
            seccion = sec
            lin.append("[%s]" % sec)
        lin.append("  %s = %s" % (nombre, valor_config_visible(llave, plano[llave])))
    lin.append("%d llaves. Los parámetros de la pantalla que no están en el archivo usan el valor por defecto del Api." % len(plano))
    return "\n".join(lin)


# =========================================================================== documentos
def _texto(e):
    return (e.text or "").strip() if e is not None else ""


def _campo_payload(raiz, nombre):
    hdr = raiz.find("./Check/Header/FieldList")
    if hdr is None:
        return ""
    for e in hdr.findall("OraPayloadEntityField"):
        if e.get("field") == nombre:
            return e.get("value") or ""
    return ""


def analizar(xml):
    """Devuelve {'tipo': 'payload'|'requerimiento', ...datos} o lanza ValueError."""
    try:
        raiz = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError as ex:
        raise ValueError("No es un XML valido: %s" % ex)
    if raiz.tag == "OraPayloadEntity":
        chk = raiz.find("Check")
        if chk is None:
            raise ValueError("Payload sin <Check>.")
        g = lambda n: _campo_payload(raiz, n)
        return {"tipo": "payload", "cheque": chk.get("CheckNum") or g("CheckNumber"), "fecha": g("CurrentDateTime"),
                "ruc": g("RucEmisor"), "establecimiento": g("Establecimiento"), "punto": g("PuntoEmision"),
                "codigo": g("DocumentType"), "ambiente": g("Ambiente"), "guid": g("Guid"), "pais": g("Pais"),
                "total": g("TotalDue"), "emisor": g("CodigoEmisor") or g("Emisor")}               # n29: emisor
    if raiz.tag == "Requerimiento":
        campos = {_texto(c.find("Descripcion")): _texto(c.find("Valor")) for c in raiz.findall("InformacionAdicional/Campo")}
        norm = {re.sub(r"\W", "", k).upper(): v for k, v in campos.items()}          # n28: «CheckNumber », «CHECK NUMBER»
        cheque = next((norm[k] for k in ("CHECKNUMBER", "CHECKNUM", "CHEQUE", "NUMEROCHEQUE") if norm.get(k)), "")
        return {"tipo": "requerimiento", "cheque": cheque, "fecha": _texto(raiz.find("FechaEmision")),
                "clave": _texto(raiz.find("ClaveAcceso")),                              # n28: para buscar por factura
                "emisor": _texto(raiz.find("CodigoEmisor")),                            # n29: para avisar otro emisor
                "ruc": _texto(raiz.find("RucEmisor")), "establecimiento": _texto(raiz.find("Establecimiento")),
                "punto": _texto(raiz.find("Punto")), "codigo": _texto(raiz.find("Codigo")),
                "ambiente": _texto(raiz.find("Ambiente")), "guid": campos.get("Guid", ""), "pais": _texto(raiz.find("Pais")),
                "total": _texto(raiz.find("TotalConImpuestos")), "numero": _texto(raiz.find("NumeroDocumento")),
                "secuencia": campos.get(CAMPO_SECUENCIA, ""),
                "identificacion": _texto(raiz.find("Cliente/NumeroIdentificacion"))}
    raise ValueError("No reconozco el documento: la raiz es <%s> (se espera OraPayloadEntity o Requerimiento)." % raiz.tag)


def plantilla_texto(ruta):
    """Lee la plantilla XSLT; la del Api puede venir en Base64 (GetFileToString)."""
    with open(ruta, encoding="utf-8-sig") as f:
        t = f.read().strip()
    if not t.startswith("<"):
        t, _ = decodificar(t)
    if not t.lstrip().startswith("<"):
        raise ValueError("La plantilla no es XSLT ni Base64 de un XSLT: %s" % ruta)
    return t


def _campo_secuencia_xml(numero):
    return ("<Campo id=\"99\"><Descripcion>%s</Descripcion><Valor>%d</Valor></Campo>" % (CAMPO_SECUENCIA, int(numero)))


def plantilla_con_secuencia(xslt, numero):
    """Agrega a la salida del XSLT el campo SecuenciaDocumento = numero, justo despues del <InformacionAdicional>
    literal de la plantilla. GenerarSecuencial lo usa si es > 0 (no toca SECUENCIALES)."""
    if int(numero) <= 0:
        return xslt
    m = re.search(r"<InformacionAdicional\s*>", xslt)
    if not m:
        raise ValueError("La plantilla no tiene un <InformacionAdicional> literal donde poner %s." % CAMPO_SECUENCIA)
    return xslt[:m.end()] + _campo_secuencia_xml(numero) + xslt[m.end():]


def requerimiento_con_secuencia(req, numero):
    """Pone (o cambia) InformacionAdicional/Campo SecuenciaDocumento = numero en un requerimiento."""
    raiz = ET.fromstring(req.encode("utf-8"))
    info = raiz.find("InformacionAdicional")
    if info is None:
        info = ET.Element("InformacionAdicional")
        raiz.insert(0, info)
    for c in list(info.findall("Campo")):
        if _texto(c.find("Descripcion")) == CAMPO_SECUENCIA:
            info.remove(c)
    if int(numero) > 0:
        info.insert(0, ET.fromstring(_campo_secuencia_xml(numero)))
    return ET.tostring(raiz, encoding="unicode")


# --------------------------------------------------------------------------- v1.12: clave tecnica / Pin de Colombia
# PayloadManagerCol.GenerarCUFE21 (Api 2.5.1.1) toma InformacionAdicional/Campo[Descripcion='ClaveTecnica'] para las
# facturas 01 y 02 (EnumTipoDocumentoCOL21 FacturaVenta21 / FacturaExportacion21) y Campo 'Pin' para el resto (notas,
# documento soporte, POS...). Si falta: "Error: GenerarClaveAcceso-Clave tecnica no proporcionada." (o "Pin no
# proporcionado."). No esta en SECUENCIALES ni en el ApiClient: viene en el payload de Simphony (campo ClaveTecnica).
CAMPO_CLAVE_TECNICA = "ClaveTecnica"
CAMPO_PIN = "Pin"
CODIGOS_CLAVE_TECNICA_COL = ("01", "02")


def campo_col_requerido(codigo):
    """Que campo pide el Api para calcular el CUFE/CUDE en Colombia segun el tipo de documento."""
    c = (codigo or "").strip()
    return CAMPO_CLAVE_TECNICA if (c.zfill(2) if c.isdigit() else c) in CODIGOS_CLAVE_TECNICA_COL else CAMPO_PIN


def valor_campo_doc(doc, nombre):
    """Valor de InformacionAdicional/Campo 'nombre' (requerimiento) o del campo del Header (payload). '' si no esta."""
    try:
        raiz = ET.fromstring(doc.encode("utf-8") if isinstance(doc, str) else doc)
    except ET.ParseError:
        return ""
    if raiz.tag == "OraPayloadEntity":
        return _campo_payload(raiz, nombre).strip()
    for c in raiz.findall("InformacionAdicional/Campo"):
        if _texto(c.find("Descripcion")) == nombre and _texto(c.find("Valor")):
            return _texto(c.find("Valor"))
    return ""


def requerimiento_con_campo(req, nombre, valor):
    """Pone (o cambia) InformacionAdicional/Campo 'nombre' = valor, al principio (el Api toma el primero)."""
    raiz = ET.fromstring(req.encode("utf-8"))
    info = raiz.find("InformacionAdicional")
    if info is None:
        info = ET.Element("InformacionAdicional")
        raiz.insert(0, info)
    for c in list(info.findall("Campo")):
        if _texto(c.find("Descripcion")) == nombre:
            info.remove(c)
    campo = ET.Element("Campo")
    ET.SubElement(campo, "Descripcion").text = nombre
    ET.SubElement(campo, "Valor").text = valor
    info.insert(0, campo)
    return ET.tostring(raiz, encoding="unicode")


def plantilla_con_campo(xslt, nombre, valor):
    """Agrega a la salida del XSLT un Campo literal 'nombre' = valor, justo despues del primer <InformacionAdicional>."""
    m = re.search(r"<InformacionAdicional\s*>", xslt)
    if not m:
        raise ValueError("La plantilla no tiene un <InformacionAdicional> literal donde poner %s." % nombre)
    v = valor.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return xslt[:m.end()] + "<Campo><Descripcion>%s</Descripcion><Valor>%s</Valor></Campo>" % (nombre, v) + xslt[m.end():]


def _oculto(v):
    return "****(%d)" % len(v or "")


def enmascarar_secretos(texto):
    """Tapa ClaveTecnica y Pin en requerimientos, payloads y respuestas (XML o XML dentro de JSON)."""
    if not texto:
        return texto
    nombres = "|".join((CAMPO_CLAVE_TECNICA, CAMPO_PIN))
    t = re.sub(r"(<Descripcion>\s*(?:%s)\s*</Descripcion>(?:\\[rnt]|\s)*<Valor>)([^<]*)(</Valor>)" % nombres,
               lambda m: m.group(1) + _oculto(m.group(2).strip()) + m.group(3), texto)
    t = re.sub(r'(field=\\?"(?:%s)\\?"[^>]*?value=\\?")([^"\\]*)' % nombres, lambda m: m.group(1) + _oculto(m.group(2)), t)
    return t


def secreto_de_config(nombre, rutas=()):
    """Busca una clave 'nombre' (ClaveTecnica / Pin, sin importar mayusculas) en los configs. -> (valor, origen) o ('', '')."""
    for ruta in rutas:
        if not ruta or not os.path.isfile(ruta):
            continue
        try:
            pares = _claves_config(ruta)
        except Exception:
            continue
        for k, v in pares:
            if k.rsplit(".", 1)[-1].lower() == nombre.lower() and (v or "").strip():
                return v.strip(), "config %s (%s)" % (ruta, k)
    return "", ""


def secreto_de_bd(cn, nombre, ruc="", tf_num=None):
    """Busca 'nombre' en TRANSACCION_FE: primero la misma fila, luego las mas nuevas del mismo emisor (payload de
    Simphony: campo ClaveTecnica; requerimiento: Campo ClaveTecnica). -> (valor, origen) o ('', '')."""
    cur = cn.cursor()
    cur.execute("SELECT TOP 200 TF_NUM, CAST(TF_PAYLOAD_REQUEST AS nvarchar(max)), CAST(TF_TRAMA_SAT AS nvarchar(max)) "
                "FROM dbo.TRANSACCION_FE ORDER BY CASE WHEN TF_NUM = ? THEN 0 ELSE 1 END, TF_NUM DESC", int(tf_num or 0))
    filas = cur.fetchall()
    try:
        cn.rollback()
    except Exception:
        pass
    for num, pay, trama in filas:
        for que, texto in (("payload", pay), ("requerimiento", trama)):
            if not texto or nombre not in texto and texto.lstrip().startswith("<"):
                continue
            try:
                doc = texto if texto.lstrip().startswith("<") else decodificar(texto)[0]
                v = valor_campo_doc(doc, nombre)
                if not v:
                    continue
                r = analizar(doc).get("ruc") or ""
                if ruc and r != ruc and num != tf_num:     # cambio v1.12.2: de otra fila solo si es del MISMO emisor
                    continue                               # (sin RUC podia traer la ClaveTecnica de otro -> FAD06)
            except Exception:
                continue
            return v, "TRANSACCION_FE TF_NUM %s (%s)" % (num, que)
    return "", ""


def plantilla_literal(req):
    """XSLT que ignora el payload y devuelve el requerimiento tal cual (para mandar un requerimiento ya corregido por
    PruebaV2, que solo acepta payload + plantilla). Las llaves de los atributos se duplican (no son AVT)."""
    raiz = ET.fromstring(req.encode("utf-8"))
    for e in raiz.iter():
        for k, v in list(e.attrib.items()):
            e.set(k, v.replace("{", "{{").replace("}", "}}"))
    cuerpo = ET.tostring(raiz, encoding="unicode")
    return ('<?xml version="1.0"?><xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="1.0">'
            '<xsl:output method="xml" indent="no" omit-xml-declaration="yes" encoding="utf-8"/>'
            '<xsl:template match="/">' + cuerpo + '</xsl:template></xsl:stylesheet>')


def leer_respuesta(texto):
    """Codigo y motivo de OraPayloadResponseEntity (viene como XML, como texto JSON o dentro de payloadResponse)."""
    t = texto or ""
    try:
        j = json.loads(t)
        if isinstance(j, dict):
            t = str(j.get("payloadResponse") or j.get("PayloadResponse") or t)
    except (ValueError, TypeError):
        pass
    cod = re.search(r"OraPayloadResponseCode>\s*(\d+)", t)
    mot = re.search(r"OraPayloadResponseRejectReason>([^<]*)<", t)
    return (cod.group(1) if cod else ""), (mot.group(1).strip() if mot else "")


# =========================================================================== Swagger del Api Integraciones
def _url(base, ruta):
    base = (base or "").strip()
    if not base.lower().startswith(("http://", "https://")):
        raise ValueError("La URL del Api debe empezar por http:// o https://")
    return base.rstrip("/") + "/" + ruta


def http(metodo, url, cuerpo=None, tipo=None, espera=60):
    datos = cuerpo.encode("utf-8") if isinstance(cuerpo, str) else cuerpo
    r = urllib.request.Request(url, data=datos, method=metodo)
    if tipo:
        r.add_header("Content-Type", tipo)
    try:
        with urllib.request.urlopen(r, timeout=espera) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as ex:
        return ex.code, ex.read().decode("utf-8", "replace")


def probar_api(base):
    s1, t1 = http("GET", _url(base, RUTA_VERSION), espera=15)
    s2, t2 = http("GET", _url(base, RUTA_PROBAR), espera=30)
    # cambio 1.14 (MARINA 04/12): algunas versiones del Api Integraciones no traen api/Version (404); si probarconexion
    # responde 200 el Api está bien: el 404 de Version es solo informativo
    nota = " (esta versión del Api no lo trae: normal)" if s1 == 404 and s2 == 200 else ""
    return s2 == 200 and s1 in (200, 404), "Version: HTTP %s %s%s\nprobarconexion: HTTP %s %s" % (
        s1, t1[:200], nota, s2, t2[:200])


def _dto(pais, payload, xslt, es_prueba, cfg, xslt_resp=None):
    d = {"pais": PAIS_ENUM[pais], "payloadSatcom": payload, "xsltTemplateRequerimientoSAT": xslt,
         "esPrueba": bool(es_prueba), "esMultiEmisor": bool(cfg.get("multi_emisor")),
         "esAutoFirmado": bool(cfg.get("auto_firmado"))}
    if xslt_resp:                                        # nuevo v1.1: REQUERIMIENTO_TO_RESPONSE del cliente (respuesta e impresion)
        d["xsltTemplatePayloadResponse"] = xslt_resp
    return json.dumps(d)


def transformar(base, pais, payload, xslt, cfg=None):
    """Solo transforma (TransformarRequerimiento): no crea transaccion, no numera, no envia."""
    s, t = http("POST", _url(base, RUTA_TRANSFORMAR), _dto(pais, payload, xslt, True, cfg or {}), "application/json; charset=utf-8")
    if s != 200:
        raise RuntimeError("TransformarRequerimiento HTTP %s: %s" % (s, t[:400]))
    req = (json.loads(t) or {}).get("requerimiento") or ""
    if not req.strip():
        raise RuntimeError("El Api devolvio el requerimiento vacio (revisa la plantilla y el pais).")
    return req


def enviar(base, pais, payload, xslt, es_prueba, cfg=None, xslt_resp=None):
    """POST /api/Harmony/PruebaV2 (ProcesarPayload con la plantilla dada). Devuelve dict(http, texto, codigo, motivo).
    Probado en el lab 28/11: con esPrueba = true procesa todo (tipo 04, clave de 50 con la fecha original, respuesta
    codigo 1) pero no crea fila en TRANSACCION_FE, no gasta secuencial (numero 0000000000) ni manda al ApiClient."""
    s, t = http("POST", _url(base, RUTA_ENVIAR), _dto(pais, payload, xslt, es_prueba, cfg or {}, xslt_resp),
                "application/json; charset=utf-8", espera=180)
    cod, mot = leer_respuesta(t)
    return {"http": s, "texto": t, "codigo": cod, "motivo": mot, "vacia": respuesta_vacia(t)}


def respuesta_vacia(texto):
    """nuevo 1.12.3: {"requerimiento":"","payloadResponse":""} = el Api no armó ni guardó nada (lab 03/12: cheque ya
    procesado). Con HTTP 200 parecía un envío bueno."""
    try:
        j = json.loads(texto or "")
    except (ValueError, TypeError):
        return False
    return isinstance(j, dict) and not str(j.get("requerimiento") or "").strip() \
        and not str(j.get("payloadResponse") or "").strip()


# =========================================================================== fiscalDB (SECUENCIALES / TRANSACCION_FE)
def conectar(conn, win_auth=None):
    """cambio v1.12.1: usa la conexión robusta del núcleo (todos los drivers ODBC, instancias sin SQL Browser,
    python-tds si no hay driver). Sigue en transacción (autocommit=False) para reservar y hacer ensayo."""
    usar_win = conn.get("win_auth") if win_auth is None else win_auth
    c = {"servidor": conn["servidor"], "win_auth": bool(usar_win),
         "usuario": conn.get("usuario", ""), "clave": conn.get("clave", "")}
    return SC.conectar_sql(c, conn.get("base") or "fiscalDB", autocommit=False)


def probar_bd(cn):
    cur = cn.cursor()
    cur.execute("SELECT DB_NAME(), @@SERVERNAME, (SELECT COUNT(*) FROM dbo.SECUENCIALES), (SELECT COUNT(*) FROM dbo.TRANSACCION_FE)")
    r = cur.fetchone()
    cn.rollback()
    return "Base %s en %s: %s secuenciales, %s transacciones." % (r[0], r[1], r[2], r[3])


def pais_de_bd(cn):
    """nuevo 1.14 (MARINA 04/12): en el CAPS no está sat_catalogo; el país sale de fiscalDB: los 3 primeros dígitos de
    una clave de 50 (506 = CR) o el <Pais> del último requerimiento. Devuelve el código (506, 57...) o None."""
    try:
        cur = cn.cursor()
        cur.execute("SELECT TOP (1) TF_CLAVE_ACCESO FROM dbo.TRANSACCION_FE WITH (NOLOCK) "
                    "WHERE LEN(TF_CLAVE_ACCESO) = 50 ORDER BY TF_NUM DESC")
        r = cur.fetchone()
        cn.rollback()
        if r and str(r[0] or "")[:3] in ("506",):
            return 506
        cur = cn.cursor()
        cur.execute("SELECT TOP (1) CAST(TF_TRAMA_SAT AS nvarchar(max)) FROM dbo.TRANSACCION_FE WITH (NOLOCK) "
                    "WHERE TF_TRAMA_SAT IS NOT NULL ORDER BY TF_NUM DESC")
        r = cur.fetchone()
        cn.rollback()
        m = re.search(r"<Pais>\s*(\d+)\s*</Pais>", str(r[0] or "")) if r else None
        return int(m.group(1)) if m else None
    except Exception:
        try:
            cn.rollback()
        except Exception:
            pass
        return None


SQL_PROBLEMAS = ("SELECT TOP (%d) TF_NUM, TF_CHECK_NUM, TF_NUMERO_DOCUMENTO, TF_ESTADO, TF_ESTADO_COMPROBANTE "
                 "FROM dbo.TRANSACCION_FE WITH (NOLOCK) WHERE TF_FECHA_RECEPCION >= DATEADD(DAY, -%d, GETDATE()) AND "
                 "(TF_ESTADO IN (1, -1, 6) OR TF_ESTADO_COMPROBANTE LIKE '%%rechaz%%' OR TF_ESTADO_COMPROBANTE LIKE 'Error%%' "
                 "OR (TF_ESTADO_COMPROBANTE LIKE 'En proceso%%' AND TF_FECHA_RECEPCION < DATEADD(HOUR, -6, GETDATE()))) "
                 "ORDER BY TF_NUM DESC")
SQL_PROBLEMAS_VIEJO = ("SELECT TOP (%d) TF_NUM, TF_CHECK_NUM, TF_NUMERO_DOCUMENTO, TF_ESTADO, NULL "
                       "FROM dbo.TRANSACCION_FE WITH (NOLOCK) WHERE TF_ESTADO IN (1, -1, 6) ORDER BY TF_NUM DESC")


def problemas_fiscaldb(cn, dias=30, top=200):
    """nuevo 1.14 (MARINA 04/12): lo que hay que mirar en TRANSACCION_FE sin que el cliente lo reporte: TF_ESTADO 1/-1/6,
    comprobante Rechazado o Error, o «En proceso» hace más de 6 h (TF_ESTADO 0 NO es autorizado). Solo lectura.
    Devuelve lista de dict(tf_num, cheque, numero, estado, estado_comprobante), los más nuevos primero."""
    dias, top = max(1, int(dias)), max(1, min(int(top), 1000))
    cur = cn.cursor()
    try:
        cur.execute(SQL_PROBLEMAS % (top, dias))
    except Exception:                                    # sin TF_ESTADO_COMPROBANTE / TF_FECHA_RECEPCION
        cn.rollback()
        cur = cn.cursor()
        cur.execute(SQL_PROBLEMAS_VIEJO % top)
    filas = cur.fetchall()
    cn.rollback()
    return [{"tf_num": r[0], "cheque": r[1], "numero": r[2], "estado": r[3], "estado_comprobante": (r[4] or "").strip()}
            for r in filas]


def resumen_problemas(probs):
    """'Rechazado 20, En proceso del Autorizador 12, TF_ESTADO 1: 3' para el log."""
    cuenta = {}
    for p in probs:
        k = p["estado_comprobante"] if p["estado_comprobante"] and str(p["estado"]) == "0" else "TF_ESTADO %s" % p["estado"]
        cuenta[k] = cuenta.get(k, 0) + 1
    return ", ".join("%s %d" % kv for kv in sorted(cuenta.items(), key=lambda kv: -kv[1]))


# nuevo 1.14 (04/12/2026): «Salud de fiscalDB». En MARINA el 0 de TF_ESTADO escondía 20 rechazados y 233 «En proceso»
# que nadie veía hasta que el cliente reclamaba. Un número compuesto y una proyección dicen si hay que actuar hoy.
SQL_SALUD = ("SELECT ISNULL(NULLIF(LTRIM(RTRIM(TF_ESTADO_COMPROBANTE)), ''), CASE TF_ESTADO WHEN 0 THEN 'Enviado' "
             "ELSE 'TF_ESTADO ' + CAST(TF_ESTADO AS varchar(5)) END) AS estado, "
             "SUM(CASE WHEN TF_FECHA_RECEPCION >= DATEADD(DAY, -7, GETDATE()) THEN 1 ELSE 0 END) AS d7, "
             "SUM(CASE WHEN TF_FECHA_RECEPCION >= DATEADD(DAY, -14, GETDATE()) AND TF_FECHA_RECEPCION < DATEADD(DAY, -7, GETDATE()) "
             "THEN 1 ELSE 0 END) AS d7_antes, COUNT(*) AS d30 "
             "FROM dbo.TRANSACCION_FE WITH (NOLOCK) WHERE TF_FECHA_RECEPCION >= DATEADD(DAY, -30, GETDATE()) "
             "GROUP BY ISNULL(NULLIF(LTRIM(RTRIM(TF_ESTADO_COMPROBANTE)), ''), CASE TF_ESTADO WHEN 0 THEN 'Enviado' "
             "ELSE 'TF_ESTADO ' + CAST(TF_ESTADO AS varchar(5)) END)")


def _clase_estado(estado):
    e = str(estado or "").lower()
    if "autoriz" in e and "proceso" not in e and "error" not in e:
        return "ok"
    if e == "enviado":
        return "ok"                                       # sin TF_ESTADO_COMPROBANTE: solo se sabe que salió
    if "rechaz" in e or e.startswith("error") or e.startswith("tf_estado"):
        return "malo"
    return "espera"                                       # en proceso / recibido


def evaluar_salud(filas, ctx=None):
    """filas: (estado, d7, d7_antes, d30). Devuelve dict con tasa de autorización (7 y 30 días), problemas de la semana
    contra la anterior, proyección a 30 días si sigue el ritmo, semáforo y líneas para mostrar."""
    tot = {"d7": 0, "d7_antes": 0, "d30": 0}
    mal = {"d7": 0, "d7_antes": 0, "d30": 0}
    esp = {"d7": 0, "d30": 0}
    detalle = []
    for est, d7, d7a, d30 in filas:
        d7, d7a, d30 = int(d7 or 0), int(d7a or 0), int(d30 or 0)
        clase = _clase_estado(est)
        for k, v in (("d7", d7), ("d7_antes", d7a), ("d30", d30)):
            tot[k] += v
            if clase == "malo":
                mal[k] += v
        if clase == "espera":
            esp["d7"] += d7
            esp["d30"] += d30
        if clase != "ok" and d30:
            detalle.append((est, d30, d7))
    tasa = lambda ok, n: round(100.0 * ok / n, 1) if n else None
    t7 = tasa(tot["d7"] - mal["d7"] - esp["d7"], tot["d7"])
    t30 = tasa(tot["d30"] - mal["d30"] - esp["d30"], tot["d30"])
    proy = int(round((mal["d7"] + esp["d7"]) / 7.0 * 30))
    sube = mal["d7"] > mal["d7_antes"]
    if t7 is None:
        tono = "warn"
    elif t7 >= 99 and not mal["d7"]:
        tono = "ok"
    elif t7 >= 95:
        tono = "warn"
    else:
        tono = "bad"
    lineas = ["Salud de fiscalDB: %s autorizado en 7 días (%s en 30 días) · %d documentos en 30 días." % (
        "%s%%" % t7 if t7 is not None else "sin datos", "%s%%" % t30 if t30 is not None else "-", tot["d30"])]
    if mal["d7"] or mal["d7_antes"]:
        lineas.append("Rechazos/errores: %d esta semana contra %d la anterior (%s)." % (
            mal["d7"], mal["d7_antes"], "SUBE" if sube else "baja o igual"))
    if esp["d30"]:
        lineas.append("Sin respuesta del ente (En proceso): %d en 30 días, %d esta semana." % (esp["d30"], esp["d7"]))
        if ctx and ctx.get("horas_consulta"):                                         # 1.15: contexto del appsettings
            lineas.append("  El Api consulta el estado %d veces cada %d min (~%s h); lo que pase de eso no se actualiza solo: "
                          "consultar en el portal." % (ctx["reintentos_consulta"], ctx["consultar_cada_min"], ctx["horas_consulta"]))
        elif ctx and ctx.get("consultar_estado") is False:
            lineas.append("  ConsultarEstadoComprobante=False en el appsettings: el Api no consulta el estado.")
    if proy:
        lineas.append("Si sigue igual: unos %d documentos con problema en los próximos 30 días." % proy)
    for est, n30, n7 in sorted(detalle, key=lambda x: -x[1])[:5]:
        lineas.append("  · %s: %d (7 días: %d)" % (est, n30, n7))
    if tono != "ok":
        lineas.append("Siguiente paso: «Traer problemas de fiscalDB» y diagnosticar; CR rechazado = Reemisión CR "
                      "(consecutivo nuevo); En proceso viejo = consultar en el portal.")
    return {"tasa_7": t7, "tasa_30": t30, "malos_7": mal["d7"], "malos_7_antes": mal["d7_antes"], "en_proceso_30": esp["d30"],
            "proyeccion_30": proy, "sube": sube, "tono": tono, "total_30": tot["d30"], "lineas": lineas}


def salud_fiscaldb(cn, ctx=None):
    """nuevo 1.14: lee TRANSACCION_FE (30 días, solo lectura) y evalúa. None si la tabla no tiene las columnas."""
    try:
        cur = cn.cursor()
        cur.execute(SQL_SALUD)
        filas = [tuple(r) for r in cur.fetchall()]
        cn.rollback()
    except Exception:
        try:
            cn.rollback()
        except Exception:
            pass
        return None
    return evaluar_salud(filas, ctx)


COLS_CSV_DIAG = ("entrada", "tf_num", "cheque", "estado", "estado_comprobante", "numero", "num_completo", "id_req", "cufe",
                 "camino", "motivo")


def exportar_diagnostico(diag, ruta):
    """nuevo 1.14: el diagnóstico a CSV (Excel, ; como separador) para el ticket o el portal. Devuelve la ruta."""
    import csv
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(COLS_CSV_DIAG)
        for d in diag:
            w.writerow(["" if d.get(c) is None else str(d.get(c)) for c in COLS_CSV_DIAG])
    return ruta


COLS_SEC = ("Id", "Tipo", "RucEmisor", "CodigoTipo", "Establecimiento", "Punto", "Secuencia", "ValidarRangos",
            "RangoInicioSecuencia", "RangoFinSecuencia", "RangoInicioFecha", "RangoFinFecha")


def listar_secuenciales(cn):
    cur = cn.cursor()
    cur.execute("SELECT %s FROM dbo.SECUENCIALES WITH (NOLOCK) ORDER BY Establecimiento, Punto, CodigoTipo" % ", ".join(COLS_SEC))
    filas = [dict(zip(COLS_SEC, r)) for r in cur.fetchall()]
    cn.rollback()
    return filas


SQL_FILTRO_SEC = ("TRY_CONVERT(int, CodigoTipo) = TRY_CONVERT(int, ?) AND TRY_CONVERT(int, Establecimiento) = TRY_CONVERT(int, ?)"
                  " AND Punto = ?")


def validar_reserva(tipo, est, punto, cantidad):
    if not re.fullmatch(r"\d{1,5}", str(tipo or "")):
        raise ValueError("Tipo de documento: solo digitos (01 factura, 04 tiquete...).")
    if not re.fullmatch(r"[\w-]{1,10}", str(est or "")) or not re.fullmatch(r"[\w-]{1,10}", str(punto or "")):
        raise ValueError("Establecimiento y punto: hasta 10 letras, numeros o guion (ej. 001 y 00002).")
    try:
        cantidad = int(cantidad)
    except (TypeError, ValueError):
        raise ValueError("La cantidad debe ser un numero.")
    if not 1 <= cantidad <= MAX_RESERVA:
        raise ValueError("Cantidad: de 1 a %d." % MAX_RESERVA)
    return cantidad


def reservar(cn, tipo, est, punto, cantidad, ensayo=True):
    """Reserva 'cantidad' numeros: Secuencia pasa de N a N + cantidad (los reservados son N+1 .. N+cantidad).
    Mismo criterio que spfdb_get_secuencial. UPDLOCK/HOLDLOCK, exactamente 1 fila, dentro del rango si ValidarRangos,
    UPDATE por Id y Secuencia anterior. ensayo = ROLLBACK. Cualquier error = ROLLBACK."""
    cantidad = validar_reserva(tipo, est, punto, cantidad)
    cur = cn.cursor()
    try:
        cur.execute("SELECT %s FROM dbo.SECUENCIALES WITH (UPDLOCK, HOLDLOCK) WHERE %s" % (", ".join(COLS_SEC), SQL_FILTRO_SEC),
                    (str(tipo), str(est), str(punto)))
        filas = [dict(zip(COLS_SEC, r)) for r in cur.fetchall()]
        if len(filas) != 1:
            raise RuntimeError("Coinciden %d secuenciales para %s / %s / %s: debe ser exactamente 1." % (len(filas), tipo, est, punto))
        f = filas[0]
        antes = int(f["Secuencia"] or 0)
        nuevo = antes + cantidad
        if f["ValidarRangos"] and f["RangoFinSecuencia"] is not None and nuevo >= int(f["RangoFinSecuencia"]):
            raise RuntimeError("%d pasa el RangoFinSecuencia (%s)." % (nuevo, f["RangoFinSecuencia"]))
        cur.execute("UPDATE dbo.SECUENCIALES SET Secuencia = ? WHERE Id = ? AND Secuencia = ?", (nuevo, f["Id"], antes))
        if cur.rowcount != 1:
            raise RuntimeError("El secuencial cambio mientras tanto (concurrencia): no se aplico.")
        if ensayo:
            cn.rollback()
        else:
            cn.commit()
        return {"id": f["Id"], "antes": antes, "desde": antes + 1, "hasta": nuevo, "ensayo": bool(ensayo)}
    except Exception:
        cn.rollback()
        raise


def traer_documentos(cn, valor):
    """nuevo v1.2: payload (TF_PAYLOAD_REQUEST) y requerimiento (TF_TRAMA_SAT) guardados en TRANSACCION_FE, por numero
    de cheque o por TF_NUM (si se escribe 'TF:123'). Devuelve la fila mas reciente o None."""
    valor = str(valor or "").strip()
    if not valor:
        raise ValueError("Escribe el numero de cheque (o TF:numero).")
    cur = cn.cursor()
    sel = ("SELECT TOP (1) TF_NUM, TF_CHECK_NUM, TF_ESTADO, TF_NUMERO_DOCUMENTO, CAST(TF_PAYLOAD_REQUEST AS nvarchar(max)),"
           " CAST(TF_TRAMA_SAT AS nvarchar(max)) FROM dbo.TRANSACCION_FE WITH (NOLOCK) WHERE ")
    if valor.upper().startswith("TF:"):
        cur.execute(sel + "TF_NUM = ?", (int(valor[3:]),))
    else:
        cur.execute(sel + "TF_CHECK_NUM = ? ORDER BY TF_NUM DESC", (valor,))
    r = cur.fetchone()
    cn.rollback()
    if not r:
        return None
    req = (r[5] or "").strip()
    util = bool(req) and re.search(r"<Establecimiento>[^<]+</Establecimiento>", req) is not None
    return {"tf_num": r[0], "cheque": r[1], "estado": r[2], "numero": r[3], "payload": (r[4] or "").strip(),
            "requerimiento": req if util else ""}


def buscar_transacciones(cn, cheque):
    cur = cn.cursor()
    cur.execute("SELECT TOP (10) TF_NUM, TF_CHECK_NUM, TF_TIPO_DOCUMENTO, TF_ESTABLECIMIENTO, TF_PUNTO, TF_NUMERO_DOCUMENTO,"
                " TF_ESTADO, TF_ESTADO_COMPROBANTE, LEFT(TF_MENSAJE, 200), TF_FECHA_ENVIO FROM dbo.TRANSACCION_FE WITH (NOLOCK)"
                " WHERE TF_CHECK_NUM = ? ORDER BY TF_NUM DESC", (str(cheque),))
    cols = ("TF_NUM", "Cheque", "Tipo", "Est", "Pto", "Numero", "Estado", "EstadoComprobante", "Mensaje", "FechaEnvio")
    filas = [dict(zip(cols, r)) for r in cur.fetchall()]
    cn.rollback()
    return filas


# =========================================================================== diagnostico: reenviar o reprocesar (nuevo v1.6)
RUTA_PENDIENTES = "api/Harmony/ProcesarComprobantesPendientes"     # Reenvio Simphony: reproceso nativo por TF_NUM
REENVIAR, REPROCESAR, NADA = "REENVIAR", "REPROCESAR", "NADA"
MIN_TRAMA = 500                                                 # requerimiento mas corto que esto no es confiable
REPROCESOS_EN_BUCLE = 20                                        # nuevo v1.12.2: mas reintentos que esto = el servicio no lo saca
ISO_PAIS = {506: "CR", 57: "CO", 593: "EC", 507: "PA", 591: "BO", 51: "PE", 504: "HN", 595: "PY"}
NOMBRE_ENTE = {"CR": "Hacienda", "CO": "La DIAN", "EC": "El SRI", "BO": "El SIN", "PA": "La DGI"}


def pais_del_documento(trama):
    """nuevo v1.12.2: 'CR', 'CO'... segun <Pais> del requerimiento; '' si no lo trae o no se puede leer."""
    try:
        return ISO_PAIS.get(codigo_pais(analizar(trama).get("pais")), "") if (trama or "").startswith("<") else ""
    except Exception:
        return ""


def _brujula(detalle, pais_iso, con_numero):
    """nuevo v1.12.2: la regla por pais de la brujula (la misma de Pendientes) para el mensaje del ente. None si no hay
    mensaje o la brujula no esta."""
    if not (detalle or "").strip():
        return None
    try:
        import brujula
        return brujula.analizar_uno(detalle, pais_iso or "", "simphony", bool(con_numero), 1)
    except Exception:
        return None


def _no_reenviar(detalle):
    """nuevo v1.16: (causa, accion) del Doctor si el mensaje del ente dice que reenviar no sirve o duplica; si no, None."""
    try:
        import doctor_tramas
        return doctor_tramas.no_reenviar(str(detalle or ""))
    except Exception:
        return None


def _cr_otro(detalle):
    try:
        import doctor_tramas
        return doctor_tramas.cr_consecutivo_usado(detalle) or ""
    except Exception:
        return ""


def _decidir_base(fila, pais="cr"):
    """Elige el camino para una fila de TRANSACCION_FE (o None si no hay fila). Devuelve dict(camino, motivo,
    mantener). Reglas (pedido de Julian 30/11: juntar Reenvio y Reprocesador):
      c) TF_ESTADO 0 -> NADA (ya autorizado).
      a) TF_ESTADO 1 o -1 con TF_TRAMA_SAT completo (<Requerimiento> con NumeroDocumento distinto de 0) -> REENVIAR
         con el mismo numero y clave (ProcesarComprobantesPendientes por TF_NUM).
      b) Sin fila, otro estado (p. ej. 6), trama vacia o corta, o rechazado de CR (pide consecutivo nuevo) ->
         REPROCESAR el payload por PruebaV2; mantiene el numero original salvo en el rechazado de CR."""
    if not fila:
        return {"camino": REPROCESAR, "motivo": "No esta en TRANSACCION_FE: buscar el payload en carpetas", "mantener": False}
    estado = str(fila.get("estado") if fila.get("estado") is not None else "").strip()
    trama = (fila.get("trama") or "").strip()
    numero = str(fila.get("numero") or "").strip()
    num_trama = re.search(r"<NumeroDocumento>\s*([^<]*?)\s*</NumeroDocumento>", trama)
    num_trama = num_trama.group(1) if num_trama else ""
    con_numero = bool(re.search(r"[1-9]", num_trama or numero))
    if estado == "0":
        # nuevo v1.13 (MARINA 03/12): TF_ESTADO 0 = el Api lo envio, NO que este autorizado; manda TF_ESTADO_COMPROBANTE
        ec = str(fila.get("estado_comprobante") or "").strip()
        pais0 = pais_del_documento(trama) or ISO_PAIS.get(codigo_pais(pais), "")
        donde = "verlo en el portal mySatcom%s" % (" (clave %s)" % fila.get("clave") if fila.get("clave") else "")
        if re.search(r"(?i)rechaz", ec):
            if pais0 == "CR":
                return {"camino": REPROCESAR, "motivo": "TF_ESTADO 0 pero Hacienda lo rechazo (%s): nunca con el mismo numero, "
                        "reemitir con consecutivo nuevo (Reemision CR); motivo: %s" % (ec, donde), "mantener": False}
            return {"camino": REPROCESAR, "motivo": "TF_ESTADO 0 pero %s: corregir primero (motivo: %s) y reprocesar %s" % (
                ec, donde, "con su mismo numero" if pais0 == "EC" else "con consecutivo nuevo"), "mantener": pais0 == "EC"}
        if re.search(r"(?i)^error", ec):
            return {"camino": NADA, "motivo": "TF_ESTADO 0 pero '%s': confirmar en el portal (%s); si nunca llego al ente va "
                    "con el mismo numero (Reenvio avanzado)" % (ec, donde), "mantener": False}
        if re.search(r"(?i)en proceso", ec):
            return {"camino": NADA, "motivo": "TF_ESTADO 0 pero sigue '%s': consultar en el portal antes de hacer nada "
                    "(%s); puede estar autorizado" % (ec, donde), "mantener": False}
        return {"camino": NADA, "motivo": "Estado 0: ya autorizado, no se reenvia (duplicaria)", "mantener": False}
    if estado not in ("1", "-1", "6", ""):            # nuevo v1.12.2: estado sin significado confirmado -> no se toca
        return {"camino": NADA, "motivo": "Estado %s sin significado confirmado (solo 1 error, -1 pendiente y 6 ingresado se "
                "trabajan): confirmar en mySatcom que no este autorizado antes de enviarlo a mano" % estado, "mantener": False}
    detalle = " ".join(str(fila.get(k) or "").strip() for k in ("mensaje", "rechazo")).strip()   # nuevo v1.12.2
    pais_doc = pais_del_documento(trama) or ISO_PAIS.get(codigo_pais(pais), "")
    br = _brujula(detalle, pais_doc, con_numero)
    if br and str(br.get("causa", "")).startswith("cr_consec"):   # nuevo v1.12.2: Hacienda ya tiene ese consecutivo
        otro = _cr_otro(detalle)
        return {"camino": REPROCESAR, "motivo": "Costa Rica: Hacienda ya tiene ese consecutivo; nunca se reenvia con el mismo "
                "numero: reemitir con consecutivo nuevo (Reemision CR o reservalo en Secuencial)%s" % (
                    "; corregir primero: %s" % otro[:160] if otro else ""), "mantener": False}
    alto = _no_reenviar(detalle)                      # nuevo v1.16: catalogo del Doctor (reglas_pais con no_reenviar)
    if alto:
        return {"camino": NADA, "motivo": "No se reenvia: %s %s" % alto, "mantener": False}
    rechazo = re.search(r"(?i)rechaz", str(fila.get("estado_comprobante") or "") + " " + detalle)
    if pais_doc == "CR" and rechazo:                  # cambio v1.12.2: el pais del documento, no solo el de la ruta
        return {"camino": REPROCESAR, "motivo": "Rechazado en CR: Hacienda no acepta la misma clave, va con consecutivo "
                                                  "nuevo (reservalo en Secuencial)", "mantener": False}
    if br and br.get("accion") == "no_reenviar" and br.get("causa") == "ya_en_ente":    # nuevo v1.12.2
        return {"camino": NADA, "motivo": "El ente ya lo tiene (%s): no se reenvia" % detalle[:120], "mantener": False}
    if br and str(br.get("llego") or "").startswith("S") and br.get("accion") != "mismo":   # nuevo v1.12.2: rechazo de
        mantener = not str(br.get("gasta_numero") or "").startswith("S") and pais_doc not in ("CO", "BO")   # contenido:
        return {"camino": REPROCESAR, "motivo": "%s lo rechazo (%s): reenviar lo mismo vuelve a fallar; corregir el "   # reenviar
                "documento y reprocesar %s" % (NOMBRE_ENTE.get(pais_doc, "El ente"), detalle[:140],     # igual no sirve
                                               "con su mismo numero" if mantener else "con consecutivo nuevo"),
                "mantener": mantener}
    completa = len(trama) >= MIN_TRAMA and trama.startswith("<Requerimiento") and bool(re.search(r"[1-9]", num_trama))
    if estado in ("1", "-1") and completa:
        n = int(fila.get("reprocesos") or 0) if str(fila.get("reprocesos") or "").isdigit() else 0
        return {"camino": REENVIAR, "motivo": "Estado %s con requerimiento completo (numero %s): mismo numero y clave%s"
                                               % (estado, num_trama, (
                    "; OJO: el servicio ya lo reintento %d veces: reenviarlo igual no lo arregla, revisar la causa" % n)
                    if n >= REPROCESOS_EN_BUCLE else ""), "mantener": True}
    if not trama or trama.startswith("<Requerimiento/>"):
        por = "sin requerimiento (fallo antes de armarlo)"
    elif not trama.startswith("<Requerimiento"):
        por = "la trama no es un <Requerimiento>"
    elif len(trama) < MIN_TRAMA:
        por = "requerimiento corto (%d caracteres)" % len(trama)
    elif not re.search(r"[1-9]", num_trama):
        por = "requerimiento sin numero"
    else:                                              # cambio v1.10: requerimiento completo en un estado que no se reenvia
        return {"camino": REPROCESAR, "motivo": "Estado %s%s con requerimiento completo (numero %s): se manda ese requerimiento "
                "tal cual%s" % (estado or "?", " (Ingresado: el servicio no lo toma)" if estado == "6" else "", num_trama,
                                " manteniendo el numero %s" % numero if con_numero else ""), "mantener": con_numero}
    return {"camino": REPROCESAR, "motivo": "Estado %s, %s: reprocesar el payload%s" % (
        estado or "?", por, " manteniendo el numero %s" % numero if con_numero else ""), "mantener": con_numero}


def decidir(fila, pais="cr", nuevo_numero=False, fecha_hoy=False):
    """Camino para la fila (ver _decidir_base) con las dos opciones de la 1.7 (apagadas por defecto; valen para
    cualquier pais):
    - nuevo_numero: consecutivo nuevo del secuencial del documento;
    - fecha_hoy: FechaEmision a la fecha/hora de hoy.
    Si alguna esta marcada, lo que seria REENVIAR pasa a REPROCESAR (reenviar conserva numero, clave y fecha). NADA
    (estado 0) sigue en NADA con el aviso de que ya esta autorizado y cambiarlo duplicaria."""
    d = dict(_decidir_base(fila, pais))
    pedidos = [t for t, on in (("numero nuevo pedido", nuevo_numero), ("fecha a hoy pedida", fecha_hoy)) if on]
    d.update({"nuevo_numero": bool(nuevo_numero), "fecha_hoy": bool(fecha_hoy)})
    if not pedidos:
        return d
    if d["camino"] == NADA:
        d["motivo"] += "; OJO: ya autorizado, cambiar %s lo DUPLICARIA (pide confirmacion extra)" % " y ".join(
            p.replace(" pedido", "").replace(" pedida", "") for p in pedidos)
        return d
    if d["camino"] == REENVIAR:
        d["camino"] = REPROCESAR
        d["motivo"] = "%s; pasa a REPROCESAR porque reenviar conserva numero, clave y fecha" % ", ".join(pedidos).capitalize()
    else:
        d["motivo"] += "; " + ", ".join(pedidos)
    if nuevo_numero:
        d["mantener"] = False
    return d


FORMATOS_FECHA = ((r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}$", "%d/%m/%Y %H:%M:%S"),
                  (r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}$", "%d/%m/%Y %H:%M"),
                  (r"^\d{2}/\d{2}/\d{4}$", "%d/%m/%Y"),
                  (r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$", "%Y-%m-%dT%H:%M:%S"),
                  (r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", "%Y-%m-%d %H:%M:%S"),
                  (r"^\d{4}-\d{2}-\d{2}$", "%Y-%m-%d"))


def hora_del_pais(pais_iso, ahora_utc=None):
    """nuevo v1.12.2: hora local del pais del documento (UTC_PAIS del Doctor: CR -6, BO -4, CO/EC/PA -5); si no se
    sabe el pais, la del equipo."""
    try:
        import doctor_tramas
        desfase = doctor_tramas.UTC_PAIS.get(pais_iso or "")
    except Exception:
        desfase = None
    if desfase is None:
        return datetime.now()
    from datetime import timedelta, timezone
    return (ahora_utc or datetime.now(timezone.utc).replace(tzinfo=None)) + timedelta(hours=desfase)


def fecha_a_hoy(req, ahora=None, pais=None):
    """nuevo v1.7: FechaEmision del requerimiento a la hora local, con el MISMO formato que trae (normalmente
    dd/MM/yyyy HH:mm:ss). Limpia ClaveAcceso y NumeroAutorizacion (se generan de nuevo). Devuelve (req, vieja, nueva).
    cambio v1.12.2: la hora es la del pais del documento (o 'pais'), no la del equipo; tambien limpia EstadoComprobante,
    FechaIN y FechaAutorizacion si vienen."""
    ahora = ahora or hora_del_pais(pais_del_documento(req) or pais)
    raiz = ET.fromstring(req.encode("utf-8"))
    f = raiz.find("FechaEmision")
    if f is None:
        raise ValueError("El requerimiento no trae FechaEmision.")
    vieja = (f.text or "").strip()
    fmt = next((fm for rx, fm in FORMATOS_FECHA if re.match(rx, vieja)), "%d/%m/%Y %H:%M:%S")
    nueva = ahora.strftime(fmt)
    f.text = nueva
    for c in ("ClaveAcceso", "NumeroAutorizacion", "EstadoComprobante", "FechaIN", "FechaAutorizacion"):   # cambio v1.12.2
        e = raiz.find(c)
        if e is not None:
            e.text = ""
    return ET.tostring(raiz, encoding="unicode"), vieja, nueva


def documento_para_reserva(info, pais="cr"):
    """nuevo v1.7: (tipo, establecimiento, punto) del secuencial que hay que reservar para 'Cambiar secuencial', tal cual
    vienen en el documento (cualquier pais). Unica excepcion, porque es logica del Api (PayloadManagerCr.
    ValidarTipoDocumento): si el documento es de Costa Rica, 01 sin identificacion del cliente sale como 04 (tiquete).
    El pais es el del documento (<Pais> / campo Pais); si no lo trae, el de la ruta elegida."""
    tipo = str(info.get("codigo") or "").strip() or "01"
    pais_doc = str(info.get("pais") or "").strip().lower().replace(" ", "")
    es_cr = pais_doc in ("cr", "costarica") if pais_doc else pais == "cr"
    if es_cr and tipo == "01" and not info.get("identificacion"):
        tipo = "04"
    est, pto = str(info.get("establecimiento") or "").strip(), str(info.get("punto") or "").strip()
    if not est or not pto:
        raise ValueError("El documento no trae Establecimiento/Punto: no se puede saber que secuencial reservar.")
    return tipo, est, pto


def leer_filas(cn, entrada):
    """Fila mas reciente de TRANSACCION_FE para un cheque, 'TF:n', numero de documento o GUID (solo lectura)."""
    v = str(entrada or "").strip()
    if not v:
        return None
    # cambio v1.12.2: mensaje completo, reintentos y motivo de rechazo de la respuesta (decidir los necesita); TOP 5 para
    # avisar si el cheque (se reciclan) o el numero coinciden con mas de una fila
    sel = ("SELECT TOP (5) TF_NUM, TF_CHECK_NUM, TF_ESTADO, TF_NUMERO_DOCUMENTO, TF_ESTADO_COMPROBANTE, LEFT(TF_MENSAJE, 2000),"
           " CAST(TF_TRAMA_SAT AS nvarchar(max)), CAST(TF_PAYLOAD_REQUEST AS nvarchar(max)), TF_ID_RESPUESTA, TF_CLAVE_ACCESO,"
           " TF_FECHA_RESPUESTA, TF_ESTABLECIMIENTO, TF_PUNTO, TF_TIPO_DOCUMENTO, TF_NUMERO_REPROCESOS,"
           " CAST(TF_PAYLOAD_RESPONSE AS nvarchar(max)) FROM dbo.TRANSACCION_FE WITH (NOLOCK) WHERE ")
    cur = cn.cursor()
    como = ""
    if v.upper().startswith("TF:"):
        cur.execute(sel + "TF_NUM = ?", (int(v[3:]),))
    else:
        cur.execute(sel + "TF_CHECK_NUM = ? OR TF_NUMERO_DOCUMENTO = ? OR TF_GUID = ? ORDER BY TF_NUM DESC", (v, v, v))
    filas = cur.fetchall()
    if not filas and not v.upper().startswith("TF:"):          # nuevo v1.13: numero con o sin ceros, guiones, tipo o clave
        filas, como = _buscar_flexible(cur, sel, v)
    cn.rollback()
    if not filas:
        return None
    r = filas[0]
    return {"tf_num": r[0], "cheque": r[1], "estado": r[2], "numero": r[3], "estado_comprobante": r[4], "mensaje": r[5],
            "trama": (r[6] or "").strip(), "payload": (r[7] or "").strip(), "id_respuesta": (r[8] or "").strip(),
            "clave": (r[9] or "").strip(), "fecha_respuesta": r[10], "establecimiento": (r[11] or "").strip(),
            "punto": (r[12] or "").strip(), "tipo": (r[13] or "").strip(), "reprocesos": r[14],
            "rechazo": motivo_de_respuesta(r[15]), "otras": [x[0] for x in filas[1:]], "como": como}


def partes_numero(v):
    """nuevo v1.13 (MARINA 03/12): como escribir un numero de Simphony de cualquier forma. Devuelve dict con 'clave'
    (50 digitos), o 'est','pto','tipo','num' (consecutivo de 20 o 001-00002-01-0000005217), o 'est','pto','num'
    (001-00002-0000005217, como TF_NUMERO_DOCUMENTO), o solo 'num' (5217, 0000005217, FE5217). num sin ceros a la izquierda."""
    s = str(v or "").strip()
    d = re.sub(r"\D", "", s)
    if re.fullmatch(r"\d{50}", s):
        return {"clave": s}
    m = re.fullmatch(r"(\d{3})-?(\d{5})-?(\d{2})-?(\d{10})", s)
    if m:
        return {"est": m.group(1), "pto": m.group(2), "tipo": m.group(3), "num": m.group(4).lstrip("0") or "0"}
    m = re.fullmatch(r"(\d{3})-(\d{5})-(\d+)", s)
    if m:
        return {"est": m.group(1), "pto": m.group(2), "num": m.group(3).lstrip("0") or "0"}
    if d and re.fullmatch(r"[A-Za-z]{0,4}-?\d+", s):
        return {"num": d.lstrip("0") or "0"}
    return {}


def _ultimo_numero(numero):
    m = re.search(r"(\d+)\D*$", str(numero or ""))
    return (m.group(1).lstrip("0") or "0") if m else ""


def _buscar_flexible(cur, sel, v):
    """nuevo v1.13: segunda vuelta de leer_filas cuando la busqueda exacta no da nada. Devuelve (filas, como)."""
    p = partes_numero(v)
    if not p or (p.get("num") and len(p["num"]) < 3 and "est" not in p):
        return [], ""
    sel50 = sel.replace("TOP (5)", "TOP (50)")
    if "clave" in p:
        cur.execute(sel + "TF_CLAVE_ACCESO = ? ORDER BY TF_NUM DESC", (p["clave"],))
        return cur.fetchall(), "por la clave (TF_CLAVE_ACCESO)"
    cur.execute(sel50 + "TF_NUMERO_DOCUMENTO LIKE ? ORDER BY TF_NUM DESC", ("%" + p["num"],))
    filas = [r for r in cur.fetchall() if _ultimo_numero(r[3]) == p["num"]]
    if "est" in p:
        filas = [r for r in filas if str(r[11] or "").strip().lstrip("0") == p["est"].lstrip("0")
                 and str(r[12] or "").strip().lstrip("0") == p["pto"].lstrip("0")] or [
            r for r in filas if str(r[3] or "").startswith("%s-%s-" % (p["est"], p["pto"]))]
    if p.get("tipo"):
        filas = [r for r in filas if str(r[13] or "").strip() in ("", p["tipo"])]   # mismo numero, otro tipo = otro documento
    return filas, ("numero %s parecido (%s)" % (filas[0][3], v)) if filas else ""


def motivo_de_respuesta(texto):
    """nuevo v1.12.2: OraPayloadResponseRejectReason de TF_PAYLOAD_RESPONSE (lo que dijo el Api / el ente); '' si no hay."""
    m = re.search(r"<OraPayloadResponseRejectReason>(.*?)</OraPayloadResponseRejectReason>", str(texto or ""), re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:1500] if m else ""


def numero_armado(fila):
    """nuevo v1.11: numero completo como lo arma el ApiClient (est-pto-tipo-numero, p. ej. 001-FE-01-FE100004) con lo que
    ya tiene la fila, aunque no se haya enviado. Si el numero ya viene compuesto (CR: 001-00002-0000000007) va tal cual."""
    f = fila or {}
    num = str(f.get("numero") or "").strip()
    if not num or not re.search(r"[1-9]", num):
        return ""
    if "-" in num:
        return num
    est, pto, tipo = (str(f.get(k) or "").strip() for k in ("establecimiento", "punto", "tipo"))
    return "-".join((est, pto, tipo, num)) if est and pto and tipo else num


def identificadores(cn, fila, base_apiclient="sat_comprobante"):
    """nuevo v1.9: lo que sirve para encontrar el comprobante en el portal mySatcom. IdRequerimiento = TF_ID_RESPUESTA
    (id del comprobante en el ApiClient). Del registro del ApiClient (com_log_comprobante_xml, solo lectura) salen el
    numero completo (est-pto-tipo-numero), la clave/CUFE (co_clave_acceso) y la fecha de emision. Si esa base no esta
    o no hay permiso, queda lo de TRANSACCION_FE. Devuelve dict(id_req, numero, num_completo, cufe, fecha, estado_apiclient)."""
    f = fila or {}
    ids = {"id_req": f.get("id_respuesta") or "", "numero": f.get("numero") or "", "num_completo": numero_armado(f),
           "cufe": f.get("clave") or "", "fecha": "", "estado_apiclient": ""}               # v1.11: armado aunque no se haya enviado
    if not re.fullmatch(r"\d{6,30}", ids["id_req"]) or cn is None:
        return ids
    try:
        cur = cn.cursor()
        cur.execute("SELECT TOP (1) co_num_comprobante, co_clave_acceso, co_fecha_emision, co_estatus, co_secuencia "
                    "FROM [%s].dbo.com_log_comprobante_xml WITH (NOLOCK) WHERE co_id_comprobante = ?" % base_apiclient, (int(ids["id_req"]),))
        r = cur.fetchone()
        cn.rollback()
    except Exception:
        try:
            cn.rollback()
        except Exception:
            pass
        return ids
    if r:
        ids["num_completo"] = (r[0] or "").strip() or ids["num_completo"]
        ids["cufe"] = (r[1] or "").strip() or ids["cufe"]
        ids["fecha"] = r[2].strftime("%d/%m/%Y %H:%M:%S") if hasattr(r[2], "strftime") else str(r[2] or "")
        ids["estado_apiclient"] = str(r[3] if r[3] is not None else "")
        ids["numero"] = ids["numero"] or (r[4] or "")
    return ids


def ids_de_respuesta(texto):
    """nuevo v1.9: identificadores que trae la respuesta del Api (OraPayloadResponseEntity, segun la plantilla de
    respuesta): PartnerId (est-pto-tipo-numero), HarmonyId (numero) y Clave."""
    t = (texto or "").replace('\\"', '"')
    ids = {}
    for nombre, rx in (("PartnerId", r'PartnerId="([^"]+)"'), ("HarmonyId", r'HarmonyId="([^"]+)"'),
                       ("Clave", r'field="Clave" type="Value" value="([^"]+)"')):
        m = re.search(rx, t)
        if m and m.group(1).strip():
            ids[nombre] = m.group(1).strip()
    return ids


def linea_identificadores(d):
    """Una linea para pegar donde haga falta (soporte, correo, portal)."""
    partes = [("Cheque", d.get("cheque")), ("TF_NUM", d.get("tf_num")), ("IdRequerimiento", d.get("id_req")),
              ("Numero", d.get("num_completo") or d.get("numero")), ("CUFE/Clave", d.get("cufe")), ("Fecha emision", d.get("fecha"))]
    return "; ".join("%s=%s" % (k, v) for k, v in partes if str(v or "").strip())


def url_portal(base, emisor):
    """Ingreso del emisor en el portal mySatcom (la URL del portal no esta en el appsettings del Api: se configura)."""
    base = (base or "").strip()
    if not base.lower().startswith(("http://", "https://")):
        raise ValueError("Escribe la URL del portal mySatcom en Conexion (en el lab: http://localhost:9020/).")
    return base.rstrip("/") + "/Ingreso/" + (emisor or "ADMIN")


def url_cufe(cn, cufe, pais_num, pruebas):
    """nuevo v1.9: consulta publica del documento por su CUFE (Colombia), con la URL del catalogo UrlCUFE de sat_catalogo
    (valor1 = pruebas/habilitacion, valor2 = produccion; se elige por AmbientePruebas). '' si no aplica."""
    if not cufe or str(pais_num) != "57" or cn is None:
        return ""
    try:
        cur = cn.cursor()
        cur.execute("SELECT TOP (1) cd_valor1, cd_valor2 FROM sat_catalogo.dbo.sc_catalogo_detalle WITH (NOLOCK) "
                    "WHERE cd_codigo1 = 'UrlCUFE' AND (cd_pais = '57' OR cd_pais IS NULL OR cd_pais = '') ORDER BY cd_pais DESC")
        r = cur.fetchone()
        cn.rollback()
    except Exception:
        return ""
    if not r:
        return ""
    base = (r[0] if pruebas else (r[1] or r[0])) or ""
    return (base.strip() + cufe) if base.strip().lower().startswith("http") else ""


def diagnosticar(cn, entradas, pais="cr", nuevo_numero=False, fecha_hoy=False):
    """Por cada entrada (cheque, TF:n, numero o GUID): fila, camino elegido e identificadores. Solo lectura."""
    res = []
    for e in dict.fromkeys(x.strip() for x in re.split(r"[\s,;]+", entradas or "") if x.strip()):
        fila = leer_filas(cn, e)
        d = decidir(fila, pais, nuevo_numero, fecha_hoy)
        if fila and fila.get("otras"):                  # nuevo v1.12.2: cheques reciclados / numero repetido
            d["motivo"] += "; OJO: '%s' tambien coincide con TF_NUM %s: si no es el %s, escribe TF:n" % (
                e, ", ".join(map(str, fila["otras"])), fila["tf_num"])
        if fila and fila.get("como"):                   # nuevo v1.13
            d["motivo"] += "; encontrado por %s: confirma que es el documento" % fila["como"]
        if fila and re.search(r"(?i)rechaz|^error", str(fila.get("estado_comprobante") or "").strip()) \
                and not (fila.get("mensaje") or fila.get("rechazo")) and "portal" not in d["motivo"]:
            d["motivo"] += "; el motivo no esta en fiscalDB: verlo en el portal mySatcom%s" % (   # nuevo v1.13
                " (clave %s)" % fila["clave"] if fila.get("clave") else "")
        res.append({"entrada": e, "fila": fila, "tf_num": fila["tf_num"] if fila else "", "cheque": fila["cheque"] if fila else e,
                    "estado": fila["estado"] if fila else "", "numero": fila["numero"] if fila else "",
                    "estado_comprobante": (fila.get("estado_comprobante") or "").strip() if fila else "",   # 1.14
                    **identificadores(cn, fila), **d})
    return res


def documentos_para_reprocesar(fila):
    """nuevo v1.10: que cargar para REPROCESAR una fila de TRANSACCION_FE. Si TF_TRAMA_SAT es un requerimiento completo y
    numerado (p. ej. estado 6 'Ingresado' o 1 con trama buena), se manda ESE requerimiento con la plantilla literal y el
    payload guardado (o uno minimo) -> conserva numero, fecha e items tal cual. Si no, el payload (TF_PAYLOAD_REQUEST)
    con la plantilla. Devuelve (documento, payload_original, origen) o None si no hay nada."""
    f = fila or {}
    trama, payload = (f.get("trama") or "").strip(), (f.get("payload") or "").strip()
    num = re.search(r"<NumeroDocumento>\s*([^<]*?)\s*</NumeroDocumento>", trama)
    if trama.startswith("<Requerimiento") and len(trama) >= MIN_TRAMA and num and re.search(r"[1-9]", num.group(1)):
        return trama, payload, "el requerimiento guardado (TF_TRAMA_SAT) con el payload %s" % (
            "guardado" if payload else "minimo")
    if payload:
        return payload, "", "el payload guardado (TF_PAYLOAD_REQUEST); el requerimiento sale de la plantilla"
    return None


def xml_bonito(texto):
    """nuevo v1.8: decodifica (Base64/gzip/ofuscado) y sangra el XML para leerlo o pegarlo; si no parsea, va tal cual."""
    t, _ = decodificar(texto or "")
    try:
        r = ET.fromstring(t.encode("utf-8"))
    except ET.ParseError:
        return t
    ET.indent(r)
    return ET.tostring(r, encoding="unicode")


def texto_para_copiar(d, que="requerimiento"):
    """nuevo v1.8: XML completo de la fila del Diagnostico para copiar/guardar. que = 'requerimiento' (TF_TRAMA_SAT) o
    'payload' (TF_PAYLOAD_REQUEST). ValueError con el aviso si no hay."""
    f = (d or {}).get("fila")
    nombre = "requerimiento" if que == "requerimiento" else "payload"
    if not f:
        raise ValueError("%s no esta en TRANSACCION_FE: no hay %s que copiar." % ((d or {}).get("entrada", "?"), nombre))
    x = ((f.get("trama") if que == "requerimiento" else f.get("payload")) or "").strip()
    if not x or (que == "requerimiento" and re.fullmatch(r"<Requerimiento\s*/>", x)):
        raise ValueError("TF_NUM %s no tiene %s%s." % (f.get("tf_num"), nombre,
                         " (fallo antes de armarlo: copia el payload)" if que == "requerimiento" else ""))
    return xml_bonito(x)


def reenviar_pendientes(base, tf_nums):
    """ProcesarComprobantesPendientes (8098) por TF_NUM: reprocesa lo guardado con el mismo numero y clave."""
    ids = [int(x) for x in tf_nums]
    s, t = http("POST", _url(base, RUTA_PENDIENTES), json.dumps({"ids": ids}), "application/json; charset=utf-8", espera=180)
    return {"http": s, "texto": t}


# =========================================================================== armado del envio
def numero_original(info, numero_bd=""):
    """nuevo v1.4: el numero que ya tenia el comprobante, para reenviarlo SIN sacar consecutivo nuevo (lo normal fuera
    de CR). Toma NumeroDocumento del requerimiento o, si no hay, TF_NUMERO_DOCUMENTO de la BD; usa los digitos finales
    (en Colombia el numero puede venir con el prefijo del punto). 0 = no se encontro. El Api lo recibe como
    SecuenciaDocumento y GenerarSecuencial lo usa sin tocar SECUENCIALES."""
    for v in ((info or {}).get("numero"), numero_bd):
        m = re.search(r"(\d+)\s*$", str(v or ""))
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    return 0


# =========================================================================== n29: guía automática (Julian, 03/12/2026)
_PAIS_TXT = {"CR": 506, "COSTARICA": 506, "506": 506, "CO": 57, "COL": 57, "COLOMBIA": 57, "57": 57,
             "EC": 593, "ECUADOR": 593, "593": 593, "PA": 507, "PANAMA": 507, "507": 507, "PE": 51, "PERU": 51, "51": 51,
             "HN": 504, "HONDURAS": 504, "504": 504, "PY": 595, "PARAGUAY": 595, "595": 595,
             "BO": 591, "BOV2": 591, "BOLIVIA": 591, "591": 591}


def codigo_pais(v):
    """'CR', 'CostaRica', '506', 506 -> 506. None si no se sabe."""
    if isinstance(v, int):
        return v if v in PAIS_POR_CODIGO else None
    t = re.sub(r"[^A-Z0-9]", "", str(v or "").upper().replace("Á", "A"))
    return _PAIS_TXT.get(t)


def choques_documento(info, cfg=None, pais_cfg=None):
    """Lo que no cuadra entre el documento y la configuración cargada. [dict(texto, bloquea)]. bloquea = el envío REAL
    no se permite (el ensayo sí). País y emisor bloquean; el ambiente solo avisa (no se sabe con certeza el par)."""
    out = []
    pd, pc = codigo_pais((info or {}).get("pais")), codigo_pais(pais_cfg) if pais_cfg is not None else None
    if pd and pc and pd != pc:
        out.append(dict(bloquea=True, texto="Este documento es de %s y la configuración es de %s: no lo envíes con esta "
                                            "configuración (otro emisor/servidor)." % (PAIS_POR_CODIGO[pd], PAIS_POR_CODIGO[pc])))
    ed, ec = str((info or {}).get("emisor") or "").strip(), str((cfg or {}).get("emisor") or "").strip()
    if not ed.strip("0"):                                # cambio 1.12.3: <CodigoEmisor>0</CodigoEmisor> = vacío (lab 03/12:
        ed = ""                                          # bloqueaba en falso «emisor 0 vs SCOL» todo requerimiento de la BD)
    if ed and ec and ed.upper() != ec.upper():
        out.append(dict(bloquea=True, texto="El documento es del emisor %s y la configuración del emisor %s: no lo envíes "
                                            "con esta configuración." % (ed, ec)))
    amb = str((info or {}).get("ambiente") or "").strip()
    if cfg and amb in ("1", "2"):
        prod_doc, pruebas_cfg = amb == "2", bool(cfg.get("ambiente_pruebas"))
        if prod_doc == pruebas_cfg:
            out.append(dict(bloquea=False, texto="El documento dice Ambiente %s (%s) y la configuración AmbientePruebas=%s: "
                                                 "revísalo antes del envío real." % (
                                                     amb, "producción" if prod_doc else "pruebas", "sí" if pruebas_cfg else "no")))
    return out


def siguiente_paso(info, numero_bd=""):
    """(pestaña, por qué): requerimiento ya numerado -> 5 · Enviar con su mismo número (la decisión «reenviar» de
    _decidir_base); payload o requerimiento sin número -> 4 · Secuencial."""
    if (info or {}).get("tipo") == "requerimiento" and numero_original(info, numero_bd) > 0:
        return "5 · Enviar", "requerimiento con número %d: se manda con el mismo número" % numero_original(info, numero_bd)
    return "4 · Secuencial", "necesita número: revisa el secuencial del documento"


def _num(v):
    t = str(v if v is not None else "").strip()
    return str(int(t)) if t.isdigit() else t.upper()


def fila_de_documento(filas, info):
    """Índice de la fila de SECUENCIALES del documento (CodigoTipo + Establecimiento + Punto), o -1."""
    c, e, p = _num((info or {}).get("codigo")), _num((info or {}).get("establecimiento")), _num((info or {}).get("punto"))
    if not (c and e):
        return -1
    for i, f in enumerate(filas or []):
        if _num(f.get("CodigoTipo")) == c and _num(f.get("Establecimiento")) == e and (not p or _num(f.get("Punto")) == p):
            return i
    return -1


def aviso_tipo(tipo_form, info):
    """«El documento es tipo 01 y vas a reservar tipo 04» si no coinciden; '' si coinciden o no se sabe."""
    cd = str((info or {}).get("codigo") or "").strip()
    tf = str(tipo_form or "").strip()
    if cd and tf and _num(cd) != _num(tf):
        return "El documento es tipo %s y vas a reservar tipo %s." % (cd, tf)
    return ""


COLS_SEC_VISTA = ("Tipo", "CodigoTipo", "Establecimiento", "Punto", "Secuencia", "RangoFinSecuencia", "Id", "RucEmisor",
                  "ValidarRangos", "RangoInicioSecuencia", "RangoInicioFecha", "RangoFinFecha")   # n29: lo útil primero


def payload_minimo(info):
    """nuevo v1.3: payload de Oracle minimo (CheckNum y Guid) para mandar un requerimiento suelto por PruebaV2, que
    siempre pide payloadSatcom. La plantilla literal ignora el payload; el Api toma de ahi el cheque."""
    def q(v):
        return (v or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    campos = (("CheckNumber", info.get("cheque")), ("Guid", info.get("guid")), ("CurrentDateTime", ""), ("Pais", ""))
    f = "".join('<OraPayloadEntityField field="%s" type="Value" value="%s" />' % (k, q(v)) for k, v in campos)
    return ('<OraPayloadEntity version="24.5.1.0"><Check CheckNum="%s" Id="" HarmonyId="" WsID="" Timestamp="">'
            '<Header Index="1" LinkId="0"><FieldList>%s</FieldList></Header><MenuItemList /><TenderMediaList /></Check>'
            '</OraPayloadEntity>' % (q(info.get("cheque")), f))


# =========================================================================== pendientes en carpetas
RUTA_MYSATCOM_CONFIG = r"C:\MySatcom\mySatcom.config"
EXT_DOCS = (".xml", ".txt", ".req", ".sat")
CARPETAS_API_INTEGRACIONES = ("NoAuthorizedRequerimientosSAT", "NoAuthorizedPayloads", "ErrorRequerimientosSAT")   # n28
PISTA_BUSCAR = "Cheque o factura (vacío = todos)"                                                            # n28


# claves de ruta que interesan (donde quedan comprobantes) y las que no (plantillas, logs, colas, respaldos...)
CLAVE_RUTA = re.compile(r"(?i)(path|ruta|carpeta|directorio|folder|ftp|buzon|original|payload|requerim|noauthor|noprocess|error|pendiente|entrada|salida|enviad|procesad)")
CLAVE_NO = re.compile(r"(?i)(template|xslt|xsd|log|script|resource|recurso|sps|paquete|backup|respaldo|cola|temp|logo|counter|mapping|url|uri|http|proxy|archivo_?trama|formato)")
CONFIGS_POS_API = (r"C:\MySatcom\Satcom.POS.API\Web.config", r"C:\MySatcom\Satcom.POS.API\appsettings.json",
                   r"C:\MySatcom\POS.API\Web.config", r"C:\inetpub\wwwroot\Satcom.POS.API\Web.config",
                   r"C:\inetpub\wwwroot\POS.API\Web.config")


def _claves_config(ruta):
    """(clave, valor) de un config: JSON (appsettings, aplanado), <add key value> (web.config/app.config) o
    <myKey><Nombre/><Valor/> (mySatcom.config)."""
    with open(ruta, encoding="utf-8-sig", errors="replace") as f:
        texto = f.read()
    pares = []
    if texto.lstrip().startswith("{"):
        def plano(o, pre=""):
            if isinstance(o, dict):
                for k, v in o.items():
                    plano(v, (pre + "." if pre else "") + str(k))
            elif isinstance(o, str):
                pares.append((pre, o))
        plano(json.loads(texto))
        return pares
    raiz = ET.fromstring(texto)
    for e in raiz.iter("add"):
        if e.get("key") is not None:
            pares.append((e.get("key"), e.get("value") or ""))
    for k in raiz.iter("myKey"):
        pares.append((_texto(k.find("Nombre")), _texto(k.find("Valor"))))
    return pares


def rutas_de_config(ruta, etiqueta=None):
    """nuevo v1.5: carpetas de comprobantes declaradas en un config (cada cliente las tiene distintas). Toma las claves
    con nombre de ruta (Path, Ruta, Carpeta, FTP, Buzon, Original, Payload, Requerimiento, Error...) cuyo valor parece
    carpeta; las relativas se resuelven contra la carpeta del config y su Api\\. Devuelve [(etiqueta, clave, carpeta)]."""
    etiqueta = etiqueta or os.path.basename(os.path.dirname(os.path.abspath(ruta))) or "Config"
    base = os.path.dirname(os.path.abspath(ruta))
    salida = []
    for clave, valor in _claves_config(ruta):
        v = (valor or "").strip().strip('"')
        hoja = clave.rsplit(".", 1)[-1]
        if not v or not CLAVE_RUTA.search(hoja) or CLAVE_NO.search(hoja) or CLAVE_NO.search(v[:8]):
            continue
        if re.search(r"[;=]|^\w+://", v) or re.search(r"\.(txt|xml|json|config|exe|dll|xslt?|csv)$", v, re.I):
            continue                                       # cadenas de conexion, URLs y archivos
        if not (os.path.isabs(v) or re.fullmatch(r"[\w .-]+([\\/][\w .-]+)*", v)):
            continue
        if os.path.isabs(v) or v.startswith("\\\\"):
            salida.append((etiqueta, clave, v))
        else:
            for b in (base, os.path.join(base, "Api")):
                salida.append((etiqueta, clave, os.path.join(b, v)))
    return salida


def rutas_pendientes(cfg=None, mysatcom_config=RUTA_MYSATCOM_CONFIG, otros_configs=()):
    """Donde quedan los comprobantes que no llegaron al portal; se revisan las DOS rutas, leidas de los configs
    (no siempre se llaman igual):
    - Api Integraciones: claves de ruta de su appsettings.json (NoAuthorizedPayloads, NoAuthorizedRequerimientosSAT,
      ErrorRequerimientosSAT o como esten configuradas), en la carpeta del servicio y bajo Api\\;
    - Satcom.POS.API / mySatcom: claves de ruta del mySatcom.config (BuzonFTP...) y del config del POS.API si esta
      instalado, mas las carpetas de originales junto al buzon.
    'otros_configs' = configs extra que se quieran leer. Devuelve [(etiqueta, carpeta)] sin repetidos."""
    rutas = []
    fuentes = []
    if cfg and cfg.get("ruta"):
        fuentes.append(("Api Integraciones", cfg["ruta"]))
    fuentes.append(("POS.API / mySatcom", mysatcom_config))
    fuentes += [("POS.API / mySatcom", c) for c in CONFIGS_POS_API]
    fuentes += [("Config", c) for c in otros_configs]
    for etq, c in fuentes:
        if not c or not os.path.isfile(c):
            continue
        try:
            for _, clave, p in rutas_de_config(c, etq):
                rutas.append((etq, p))
                if re.search(r"(?i)buzon|ftp", clave):     # carpetas de originales junto al buzon del FTP
                    padre = os.path.dirname(p.rstrip("\\/"))
                    try:
                        for n in sorted(os.listdir(padre)):
                            q = os.path.join(padre, n)
                            if os.path.isdir(q) and re.search(r"(?i)origin", n):
                                rutas.append((etq, q))
                    except OSError:
                        pass
        except (OSError, ValueError, ET.ParseError):
            continue
    base = os.path.dirname(os.path.abspath((cfg or {}).get("ruta") or RUTA_APPSETTINGS))   # n28: junto al appsettings
    for n in CARPETAS_API_INTEGRACIONES:                 # (o el de siempre si no se leyó): sin \Api (Julian) y con \Api (SARA)
        rutas += [("Api Integraciones", os.path.join(base, n)), ("Api Integraciones", os.path.join(base, "Api", n))]
    vistos, salida = set(), []
    for etq, p in rutas:
        k = os.path.normcase(os.path.abspath(p))
        if k not in vistos:
            vistos.add(k)
            salida.append((etq, p))
    return salida


RE_FACTURA_ARCHIVO = re.compile(r"Sec_(.+?)-\d{2}-\d{2}-\d{4}")      # RequerimientoSATSec_FE-FE100006-02-12-2026-...


def factura_de(info, archivo):
    """n28: el número de factura del documento: NumeroDocumento del requerimiento o el que trae el nombre del archivo
    (RequerimientoSATSec_<número>-dd-mm-aaaa / PayloadSec_<número>-...)."""
    if info.get("numero"):
        return str(info["numero"])
    m = RE_FACTURA_ARCHIVO.search(os.path.basename(archivo or ""))
    return m.group(1) if m else ""


def _digitos(s):
    """Solo los dígitos, sin ceros a la izquierda: «FE-0100006» -> «100006»."""
    return re.sub(r"\D", "", str(s or "")).lstrip("0")


def como_coincide(aguja, info, archivo):
    """cambio 1.12.5 (03/12/2026, Julian: «que no sea tan riguroso»): el número a veces viene con prefijo pegado
    (FE100006, SETT-1234) y a veces solo el número (100006, 0000100006). Devuelve CÓMO coincidió, o "":
    cheque (igual, o los mismos dígitos) · factura (el texto completo dentro del número) · numero (mismos dígitos,
    con o sin prefijo en cualquiera de los dos lados) · ultimos digitos (3 o más) · nombre del archivo (una parte igual).
    Las mismas reglas usan el PowerShell para el CAPS y el Kit web."""
    a = str(aguja or "").strip()
    if not a:
        return "todos"
    serie = partes_numero(a)                            # nuevo 1.14 (MARINA 04/12): 001-00002-01-0000005217 / clave de 50
    if serie.get("clave"):
        return "clave" if serie["clave"] in str(info.get("clave") or "") + " " + os.path.basename(archivo or "") else ""
    if serie.get("est"):
        if _digitos(info.get("numero")) != serie["num"].lstrip("0"):
            return ""
        for k, campo in (("est", "establecimiento"), ("pto", "punto"), ("tipo", "codigo")):
            v = str(info.get(campo) or "").strip()
            if serie.get(k) and v and v.lstrip("0") != serie[k].lstrip("0"):
                return ""
        return "numero y serie"
    an, ad = re.sub(r"[\W_]", "", a).upper(), _digitos(a)
    ch = str(info.get("cheque") or "").strip()
    if ch and (ch == a or (ad and _digitos(ch) == ad)):
        return "cheque"
    if not an:
        return ""
    nombre = os.path.basename(archivo or "")
    cands = [str(info.get(k) or "") for k in ("numero", "secuencia", "clave")] + [factura_de(info, archivo)]
    for c in cands + [nombre]:
        cn = re.sub(r"[\W_]", "", c).upper()
        if cn and an in cn and (len(an) >= 6 or cn == an or not an.isdigit()):
            return "factura"
    if ad and len(re.sub(r"\D", "", a)) >= 3:          # «FE0000000007»: 10 dígitos aunque sin ceros quede «7»
        for c in cands:
            cd = _digitos(c)
            if cd and cd == ad:
                return "numero"                         # «FE100006» encuentra 100006 y «100006» encuentra FE-0100006
    if len(ad) >= 3:
        for c in cands:
            cd = _digitos(c)
            if cd and cd.endswith(ad):
                return "ultimos digitos"                # «183188» encuentra 001-001-000183188
    for parte in re.split(r"[^A-Za-z0-9]+", os.path.splitext(nombre)[0]):
        if parte and (parte.upper() == an or (len(ad) >= 3 and _digitos(parte) == ad)):
            return "nombre del archivo"
    return ""


def en_el_texto(aguja, texto):
    """1.12.5: la aguja tal cual (sin mayúsculas, 4+ caracteres) o sus dígitos como número suelto (4+) dentro del XML."""
    a, ad, t = str(aguja or "").strip(), _digitos(aguja), str(texto or "")
    if len(a) >= 4 and re.search(r"[A-Za-z]", a) and a.upper() in t.upper():   # con letras: el texto tal cual
        return True                                                           # (solo dígitos: número suelto, abajo)
    # cambio 1.14 (MARINA 04/12): no vale dentro de un decimal («19.8685217» de una hora, «5217.50» de un monto)
    return len(ad) >= 4 and re.search(r"(?<![\d.,])0*%s(?![\d]|[.,]\d)" % ad, t) is not None


def coincide(aguja, info, archivo):
    """n28: el campo de búsqueda acepta cheque O factura. Vacío = todos. Desde 1.12.5 las reglas viven en
    como_coincide (más flexibles con el prefijo pegado o sin él)."""
    return bool(como_coincide(aguja, info, archivo))


# nuevo 1.12.4 (03/12/2026, pedido de Julian): en producción los cheques que no llegaron (p. ej. TF_ESTADO 6) se
# rescatan a mano en el CAPS: vista previa del Explorador en NoAuthorizedPayloads y buscar dentro de cada XML el
# cheque o la factura que reporta el cliente (el nombre del archivo casi nunca lo trae). En el CAPS no hay Python:
# esto arma un PowerShell 5.1 en ASCII, de solo lectura, que hace esa búsqueda y dice qué apareció y qué no.
PS_NO_AUTORIZADOS = r"""# Satcom - Buscar en las carpetas NoAuthorized* de Simphony (SOLO LECTURA: no envia ni cambia nada)
# Generado __FECHA__ por Reprocesador Simphony __VERSION__. Pegalo completo en PowerShell del CAPS.
$Buscar = @(__BUSCAR__)   # lo que reporta el cliente: cheque o factura (completa o ultimos digitos)
$Desde  = '__DESDE__'     # opcional, dd/MM/yyyy (fecha del archivo)
$Hasta  = '__HASTA__'     # opcional, dd/MM/yyyy
$Copiar = __COPIAR__      # $true = copia lo encontrado a Descargas con un indice CSV
$Extra  = @(__EXTRA__)    # carpetas extra (una por elemento)
$base = 'C:\MySatcom\Satcom.Api.Integracion'

# 1. Carpetas: las de siempre (con y sin \Api) + las que declare el appsettings.json del Api Integraciones
$dirs = New-Object System.Collections.ArrayList
foreach ($n in 'NoAuthorizedPayloads', 'NoAuthorizedRequerimientosSAT', 'ErrorRequerimientosSAT', 'ErrorPayloads', 'NoProcessRequerimientosSAT') {
  [void]$dirs.Add((Join-Path $base $n)); [void]$dirs.Add((Join-Path $base "Api\$n")) }
foreach ($c in @(Get-ChildItem -LiteralPath $base -Recurse -Depth 1 -Filter appsettings.json -ErrorAction SilentlyContinue)) {
  $t = [IO.File]::ReadAllText($c.FullName)
  foreach ($m in [regex]::Matches($t, '"(\w*(?:NoAuthorized|NoProcess|Error)\w*)"\s*:\s*"([^"]+)"')) {
    $v = $m.Groups[2].Value -replace '\\\\', '\'
    if ($v -match '^\w+://|[;=]') { continue }
    if (![IO.Path]::IsPathRooted($v)) { $v = Join-Path $c.DirectoryName $v }
    [void]$dirs.Add($v) } }
$dirs = @(@($dirs) + $Extra | ? { $_ -and (Test-Path -LiteralPath $_ -PathType Container) } | sort -Unique)
if (!$dirs.Count) { Write-Warning "No encontre carpetas NoAuthorized*: agrega la ruta en `$Extra."; return }
'Carpetas revisadas:'; $dirs | % { "  $_" }

# 2. Archivos (por fecha del archivo si se pidio)
$f = @(foreach ($d in $dirs) { Get-ChildItem -LiteralPath $d -File -Recurse -ErrorAction SilentlyContinue | ? { $_.Extension -match '^\.(xml|txt)$' } })
$ci = [Globalization.CultureInfo]::InvariantCulture
if ($Desde) { $ini = [datetime]::ParseExact($Desde, 'dd/MM/yyyy', $ci); $f = @($f | ? { $_.LastWriteTime -ge $ini }) }
if ($Hasta) { $fin = [datetime]::ParseExact($Hasta, 'dd/MM/yyyy', $ci).AddDays(1); $f = @($f | ? { $_.LastWriteTime -lt $fin }) }

# 3. Lee cada XML (lo que hoy se mira con la vista previa): cheque, documento, fecha, total
$g = { param($t, $p) if ($t -match $p) { $Matches[1].Trim() } else { '' } }
$rows = @(foreach ($x in $f) {
  try { $t = [IO.File]::ReadAllText($x.FullName) } catch { continue }
  $tipo = 'Otro'; $chk = ''; $doc = ''; $est = ''; $pto = ''; $fec = ''; $tot = ''
  if ($t -match '<OraPayloadEntity') {
    $tipo = 'Payload'; $chk = & $g $t 'CheckNum="(\d+)"'
    if (!$chk) { $chk = & $g $t 'field="CheckNumber" type="Value" value="([^"]*)"' }
    $fec = & $g $t 'field="CurrentDateTime" type="Value" value="([^"]*)"'
    $tot = & $g $t 'field="CheckTotalDue" type="Value" value="([^"]*)"'
  } elseif ($t -match '<Requerimiento') {
    $tipo = 'Requerimiento'
    $chk = & $g $t '(?is)<Descripcion>\s*CHECK\s*NUM(?:BER)?\s*</Descripcion>\s*<Valor>([^<]*)'
    $doc = & $g $t '<NumeroDocumento>([^<]*)'; $est = & $g $t '<Establecimiento>([^<]*)'; $pto = & $g $t '<Punto>([^<]*)'
    $fec = & $g $t '<FechaEmision>([^<]*)'
    foreach ($n in 'TotalComprobante', 'ImporteTotal', 'TotalConImpuestos') { if (!$tot) { $tot = & $g $t "<$n>([^<]*)" } }
  }
  [pscustomobject]@{ Tipo = $tipo; Cheque = $chk; Num = $doc; Documento = (@($est, $pto, $doc) | ? { $_ }) -join '-'
    Fecha = $fec; Total = $tot; Archivo = $x.Name; Clave = ($x.BaseName -replace '^[^_]*_', ''); F = $x
    EnTexto = @($Buscar | ? { $b = $_; $bd = ($b -replace '\D', '').TrimStart('0')
      ($b.Length -ge 4 -and $b -match '[A-Za-z]' -and $t.IndexOf($b, [StringComparison]::OrdinalIgnoreCase) -ge 0) -or
      ($bd.Length -ge 4 -and $t -match "(?<![\d.,])0*$bd(?![\d]|[.,]\d)") }) } })
"Archivos leidos: $($rows.Count)"
$req = @{}; foreach ($r in $rows) { if ($r.Tipo -eq 'Requerimiento' -and $r.Num) { $req[$r.Clave] = $r } }
foreach ($r in $rows) { if ($r.Tipo -eq 'Payload' -and $req.ContainsKey($r.Clave)) {   # el payload y su requerimiento comparten el nombre
  $r.Num = $req[$r.Clave].Num; $r.Documento = $req[$r.Clave].Documento } }

# 4. Cruce con la lista del cliente
$norm = { param($s) ("$s" -replace '[\W_]', '').ToUpper() }
$dig = { param($s) ("$s" -replace '\D', '').TrimStart('0') }
# Flexible (03/12): el numero puede venir con prefijo pegado (FE100006) o solo (100006, 0000100006), de los dos lados
$como = { param($r, $b)
  $bn = & $norm $b; $dn = & $norm $r.Num; $bd = & $dig $b; $dd = & $dig $r.Num
  if ($r.Cheque -and ($r.Cheque -eq $b -or ($bd -and (& $dig $r.Cheque) -eq $bd))) { return 'cheque' }
  if ($dn -and $bn -and $dn.Contains($bn) -and ($bn.Length -ge 6 -or $dn -eq $bn -or $bn -match '\D')) { return 'factura' }
  if ($bd -and ("$b" -replace '\D', '').Length -ge 3 -and $dd -eq $bd) { return 'numero' }
  if ($bd.Length -ge 3 -and $dd -and $dd.EndsWith($bd)) { return 'ultimos digitos' }
  foreach ($p in ([IO.Path]::GetFileNameWithoutExtension($r.Archivo) -split '[^A-Za-z0-9]+')) {
    if ($p -and ($p.ToUpper() -eq $bn -or ($bd.Length -ge 3 -and (& $dig $p) -eq $bd))) { return 'nombre del archivo' } }
  if ($r.EnTexto -contains $b) { return 'dentro del XML' }
  return '' }
if (!$Buscar.Count) {
  'Sin lista: los 60 mas nuevos'
  $rows | sort { $_.F.LastWriteTime } -Descending | select -First 60 Tipo, Cheque, Documento, Fecha, Total, Archivo | ft -Auto | Out-String -Width 250
  return }
$hall = @(foreach ($b in $Buscar) { foreach ($r in $rows) { $c = & $como $r $b
  if ($c) { [pscustomobject]@{ Buscado = $b; Como = $c; Tipo = $r.Tipo; Cheque = $r.Cheque; Documento = $r.Documento
    Fecha = $r.Fecha; Total = $r.Total; Archivo = $r.Archivo; Carpeta = $r.F.Directory.Name; F = $r.F } } } })
$orden = @{ 'cheque' = 1; 'factura' = 2; 'numero' = 3; 'ultimos digitos' = 4; 'nombre del archivo' = 5; 'dentro del XML' = 6 }
$hall | sort Buscado, { $orden[$_.Como] }, Tipo | ft Buscado, Como, Tipo, Cheque, Documento, Fecha, Total, Archivo -Auto | Out-String -Width 250
if (@($Buscar | ? { $_.Length -lt 3 }).Count) { Write-Warning 'Con menos de 3 caracteres solo se busca como cheque exacto.' }
$ok = @($hall | % { $_.Buscado } | sort -Unique)
$falta = @($Buscar | ? { $ok -notcontains $_ })
"Aparecieron $($ok.Count) de $($Buscar.Count)."
if ($falta.Count) { Write-Warning "No aparecieron ($($falta.Count)): $($falta -join ', ')" }
if (!$Copiar -or !$hall.Count) { 'Para copiar lo encontrado a Descargas: pon $Copiar = $true y vuelve a pegarlo.'; return }

# 5. Copia a Descargas (los originales no se tocan)
$dst = Join-Path $env:USERPROFILE ('Downloads\Simphony_NoAutorizados_' + (Get-Date -f yyyyMMdd_HHmm))
New-Item -ItemType Directory -Force $dst | Out-Null
foreach ($x in @($hall | % { $_.F } | sort FullName -Unique)) { Copy-Item -LiteralPath $x.FullName -Destination (Join-Path $dst ($x.Directory.Name + '__' + $x.Name)) }
$hall | select Buscado, Como, Tipo, Cheque, Documento, Fecha, Total, Archivo, Carpeta | Export-Csv (Join-Path $dst '_indice.csv') -NoTypeInformation -Encoding UTF8
"Copiado a $dst"
"""


def _ps_literal(s):
    """Texto en comillas simples de PowerShell, solo ASCII imprimible (los acentos no viajan bien por el portapapeles)."""
    s = "".join(ch for ch in str(s) if 32 <= ord(ch) < 127)
    return "'" + s.replace("'", "''") + "'"


def ps_buscar_no_autorizados(lista="", desde="", hasta="", copiar=False, extra=()):
    """nuevo 1.12.4: PowerShell (5.1, ASCII, solo lectura) para pegar en el CAPS: busca dentro de los XML de
    NoAuthorizedPayloads / NoAuthorizedRequerimientosSAT / Error* los cheques o facturas de la lista del cliente
    y dice cómo apareció cada uno (cheque, factura, últimos dígitos, nombre, dentro del XML) y cuáles faltan."""
    items = [x for x in re.split(r"[\s,;|]+", str(lista or "")) if x.strip()]
    items = list(dict.fromkeys(re.sub(r"[^\w\-.]", "", x) for x in items))
    items = [x for x in items if x]
    for etq, f in (("Desde", desde), ("Hasta", hasta)):
        if f and not re.fullmatch(r"\d{2}/\d{2}/\d{4}", str(f).strip()):
            raise ValueError("%s debe ser dd/MM/aaaa: %r" % (etq, f))
    texto = (PS_NO_AUTORIZADOS.replace("__FECHA__", datetime.now().strftime("%d/%m/%Y %H:%M"))
             .replace("__VERSION__", VERSION)
             .replace("__BUSCAR__", ", ".join(_ps_literal(x) for x in items))
             .replace("__DESDE__", str(desde or "").strip()).replace("__HASTA__", str(hasta or "").strip())
             .replace("__COPIAR__", "$true" if copiar else "$false")
             .replace("__EXTRA__", ", ".join(_ps_literal(x) for x in extra if str(x).strip())))
    texto.encode("ascii")                                # que nunca salga algo que no sea ASCII
    return texto


MAX_ARCHIVOS_ESCANEO = 6000          # nuevo 1.14: en el CAPS (disco lento, C:\MySatcom\FTP enorme) leer todo congelaba


def escanear(rutas, cheque="", limite=500, max_bytes=5 * 1024 * 1024, max_archivos=MAX_ARCHIVOS_ESCANEO,
             avisar=None, parar=None, resumen=None):
    """Lee los archivos de esas carpetas (y subcarpetas), los decodifica y deja solo payloads y requerimientos.
    Devuelve lista de dict(origen, ruta, archivo, tipo, cheque, factura, fecha, codigo, total, pasos, fecha_archivo),
    mas nuevos primero; 'cheque' filtra por cheque o por factura (n28, ver coincide).
    nuevo 1.14 (MARINA 04/12): lee como mucho 'max_archivos' (los más nuevos); avisar(i, n) da el avance, parar()
    True corta; 'resumen' (dict) recibe revisados, total y si se cortó."""
    cheque = str(cheque or "").strip()
    cortado_listado = False
    archivos = []
    vistos = set()                                       # cambio v1.5: una carpeta puede contener a otra (FTP y FTP\Entrada)
    for etq, carpeta in rutas:
        if not os.path.isdir(carpeta):
            continue
        for raiz, _, nombres in os.walk(carpeta):
            if parar and parar():
                cortado_listado = True                   # cambio 1.14: detenido mientras listaba
                break
            for n in nombres:
                if n.lower().endswith(EXT_DOCS):
                    p = os.path.join(raiz, n)
                    if os.path.normcase(p) in vistos:
                        continue
                    vistos.add(os.path.normcase(p))
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    if st.st_size <= max_bytes:
                        archivos.append((st.st_mtime, etq, p))
    archivos.sort(reverse=True)
    total = len(archivos)
    archivos = archivos[:max_archivos] if max_archivos else archivos
    _s = partes_numero(cheque) if cheque else {}
    aguja_digitos = "" if _s.get("clave") else (_s.get("num") or "") if _s.get("est") else _digitos(cheque)
    aguja_digitos = aguja_digitos if len(aguja_digitos) >= 3 else ""
    res = []
    revisados, cortado = 0, cortado_listado
    for i, (mt, etq, p) in enumerate(archivos):
        if len(res) >= limite:
            break
        if parar and parar():
            cortado = True
            break
        if avisar and i % 50 == 0:
            avisar(i, len(archivos))
        revisados += 1
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as f:
                crudo = f.read()
            if aguja_digitos and crudo.lstrip()[:1] == "<" and aguja_digitos not in crudo \
                    and aguja_digitos not in _digitos(os.path.basename(p)):
                continue                                 # nuevo 1.14: XML plano sin esos dígitos -> no se analiza
            t, pasos = decodificar(crudo)
            info = analizar(t)
        except (OSError, ValueError, EOFError, binascii.Error):
            continue
        como = como_coincide(cheque, info, p) if cheque else ""   # n28: cheque o factura
        if cheque and not como and en_el_texto(cheque, t):   # 1.12.5: como la vista previa, dentro del XML
            como = "dentro del XML"
        if cheque and not como:
            continue
        res.append({"origen": etq, "ruta": p, "archivo": os.path.basename(p), "carpeta": os.path.dirname(p),
                    "como": como,
                    "tipo": info["tipo"], "cheque": info.get("cheque") or "", "factura": factura_de(info, p),
                    "fecha": info.get("fecha") or "",
                    "codigo": info.get("codigo") or "", "total": info.get("total") or "", "pasos": pasos,
                    "fecha_archivo": datetime.fromtimestamp(mt).strftime("%Y-%m-%d %H:%M")})
    if resumen is not None:
        resumen.update(revisados=revisados, total=total, tope=len(archivos) < total, cortado=cortado)
    return res


def mensaje_falta_col(nombre, codigo):
    return ("Colombia, Codigo %s: el Api calcula el CUFE/CUDE con '%s' (InformacionAdicional/Campo %s) y este documento "
            "no la trae: el Api respondera 'GenerarClaveAcceso-%s'. Ponla en 'Clave tecnica / Pin (CO)' en Enviar, o "
            "conectate a la BD para tomarla de otra transaccion del mismo emisor (payload de Simphony, campo %s)." % (
                codigo or "-", nombre, nombre,
                "Clave tecnica no proporcionada." if nombre == CAMPO_CLAVE_TECNICA else "Pin no proporcionado.", nombre))


def preparar_envio(doc, pais, numero, plantilla_ruta=None, payload_original=None, secretos=None):
    """Devuelve (payload, xslt, avisos) para PruebaV2.
    doc = payload o requerimiento (ya decodificado). numero = SecuenciaDocumento (0 = que el Api lo saque).
    Con requerimiento se usa el payload original si se tiene; si no, uno minimo (payload_minimo).
    v1.12: Colombia necesita ClaveTecnica (01/02) o Pin (resto); secretos = {nombre: (valor, origen)} la completa."""
    if pais not in PAIS_ENUM:
        raise ValueError("Pais no valido: " + ", ".join(PAISES))
    info = analizar(doc)
    avisos = []
    falta = ""                                                    # v1.12: nombre del campo de Colombia a completar
    if pais == "col":
        nombre = campo_col_requerido(info.get("codigo"))
        if not valor_campo_doc(doc, nombre):
            valor, origen = (secretos or {}).get(nombre) or ("", "")
            if info["tipo"] == "requerimiento" and not valor and (payload_original or "").strip():
                valor, origen = valor_campo_doc(payload_original, nombre), "payload original"
            if not valor:
                raise ValueError(mensaje_falta_col(nombre, info.get("codigo")))
            falta = nombre
            avisos.append("Colombia: %s %s tomada de %s (se agrega al requerimiento; no se muestra)." % (
                nombre, _oculto(valor), origen))
    if info["tipo"] == "payload":
        if not plantilla_ruta:
            raise ValueError("Falta la plantilla XSLT para transformar el payload.")
        xslt = plantilla_con_secuencia(plantilla_texto(plantilla_ruta), numero)
        if pais == "col":                                         # v1.12: la plantilla no siempre mapea ClaveTecnica/Pin
            nombre = campo_col_requerido(info.get("codigo"))
            if falta or nombre not in xslt:
                valor = (secretos or {}).get(nombre, ("", ""))[0] if falta else valor_campo_doc(doc, nombre)
                if not valor:
                    raise ValueError(mensaje_falta_col(nombre, info.get("codigo")))
                xslt = plantilla_con_campo(xslt, nombre, valor)
        payload = doc
    else:
        if (payload_original or "").strip():
            po = analizar(payload_original)
            if po["tipo"] != "payload":
                raise ValueError("El 'payload original' no es un <OraPayloadEntity>.")
            if info.get("cheque") and po.get("cheque") and info["cheque"] != po["cheque"]:
                raise ValueError("El requerimiento es del cheque %s y el payload del %s." % (info["cheque"], po["cheque"]))
            payload = payload_original
        else:                                            # cambio v1.3: probado en el lab (modo prueba): codigo 1, clave de 50
            if not info.get("cheque"):
                raise ValueError("El requerimiento no trae CHECKNUMBER: carga tambien el payload original.")
            payload = payload_minimo(info)
            avisos.append("Sin payload original: se manda un payload minimo (cheque %s y Guid del requerimiento); "
                          "en TRANSACCION_FE quedara ese payload minimo." % info["cheque"])
        req = requerimiento_con_secuencia(doc, numero) if int(numero) > 0 else doc
        if falta:                                                 # v1.12
            req = requerimiento_con_campo(req, falta, (secretos or {}).get(falta, ("", ""))[0] or valor_campo_doc(payload_original, falta))
        xslt = plantilla_literal(req)
        for c in ("Establecimiento", "Punto", "FechaEmision"):
            if not info.get({"Establecimiento": "establecimiento", "Punto": "punto", "FechaEmision": "fecha"}[c]):
                avisos.append("El requerimiento no trae %s." % c)
    if info.get("pais") and info["pais"] not in (PAIS_NOMBRE[pais], pais.upper(), "CR" if pais == "cr" else ""):
        avisos.append("El documento dice Pais=%s y se manda a /%s: revisa la plantilla." % (info["pais"], pais))
    if info.get("ambiente") == "2":
        avisos.append("Ambiente=2 en el documento: confirma que es el ambiente correcto antes del envio real.")
    if pais == "cr" and info.get("codigo") == "01" and not info.get("identificacion"):
        avisos.append("CR: Codigo 01 sin identificacion del cliente sale como tiquete (04): el secuencial es el 04.")
    if int(numero) <= 0:
        avisos.append("Sin SecuenciaDocumento: el Api pedira el numero a SECUENCIALES.")
    return payload, xslt, avisos


# =========================================================================== ventana
def orden_reenvio_avanzado_numeros(texto, diag=None):
    """nuevo 02/12/2026: los números para «Reenvío avanzado»: los cheques del diagnóstico (si hay) o lo escrito."""
    nums = [str(d.get("cheque") or "").strip() for d in (diag or []) if str(d.get("cheque") or "").strip()]
    if not nums:
        nums = [x for x in re.split(r"[\s,;]+", texto or "") if x.strip()]
    return ",".join(dict.fromkeys(nums))


def orden_reenvio_avanzado(script, numeros):
    """La orden para abrir reenvio_simphony.py con la ventana y esos números (dentro del .exe, por --ejecutar)."""
    base = [sys.executable, "--ejecutar", script] if getattr(sys, "frozen", False) else [sys.executable, script]
    return base + ["--ventana-con", numeros]


def gui():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                                   QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                                   QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget, QMenu)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
    QSS_TEMA = """
    QTabWidget::pane { background: @surface; border: 1px solid @line; border-radius: 10px; top: -1px; }
    QTabWidget > QStackedWidget > QWidget { background: @surface; }
    QLabel { color: @ink; }
    QCheckBox { color: @ink; }
    QTabBar::tab { background: @surface2; color: @ink; border: 1px solid @line; border-bottom: none;
                   border-top-left-radius: 8px; border-top-right-radius: 8px; padding: 7px 14px; margin-right: 2px; }
    QTabBar::tab:selected { background: @surface; color: @accent_hover; border-color: @accent; font-weight: 700; }
    QTabBar::tab:hover:!selected { background: @accent_soft; }
    QSpinBox { background: @surface2; color: @ink; border: 1px solid @line; border-radius: 6px; padding: 5px 8px; }
    """                                                  # n30: pestañas con el tema oscuro y etiquetas legibles
    if ST:
        QSS = QSS + QSS_TEMA
        ST.preparar(app)
        app.setStyleSheet(ST.hoja(QSS))
    else:
        app.setStyleSheet(QSS)

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.cfg = None
            self.cn = None
            self.pais_cfg = None                                  # n29: país del emisor de la config (em_pais), si se sabe
            self.setWindowTitle("Reprocesador Simphony  v%s" % VERSION)
            w = QWidget()
            self.setCentralWidget(w)
            col = QVBoxLayout(w)
            col.setContentsMargins(28, 20, 28, 14)
            col.addWidget(QLabel("Reprocesador Simphony", objectName="titulo"))
            col.addWidget(QLabel("Payload o requerimiento -> secuencial reservado -> Swagger del Api Integraciones (8098). "
                                 "Ensayo por defecto; las claves no se muestran.", objectName="suave"))
            # nuevo v1.11: configuracion Satcom cargada, siempre visible arriba
            arriba = QHBoxLayout()
            self.t_cfg_top = QPlainTextEdit(readOnly=True); self.t_cfg_top.setMaximumHeight(150)
            self.t_cfg_top.setPlaceholderText("Sin configuracion cargada: usa 'Cambiar config...'")
            arriba.addWidget(self.t_cfg_top, 1)
            botones = QVBoxLayout()
            b = QPushButton("Recargar", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.cargar_config)); botones.addWidget(b)
            b = QPushButton("Cambiar config...", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.cambiar_config)); botones.addWidget(b)
            botones.addStretch(1); arriba.addLayout(botones)
            col.addLayout(arriba)
            self.xslt_manual = self.resp_manual = False
            self.tabs = QTabWidget()
            col.addWidget(self.tabs, 1)
            self.log = QPlainTextEdit(readOnly=True)
            self.log.setMaximumHeight(170)
            col.addWidget(self.log)
            col.addWidget(QLabel("Powered by: Julian Arroyave", objectName="suave"), 0, Qt.AlignmentFlag.AlignRight)
            self._tab_diagnostico(QHBoxLayout, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QLabel, QCheckBox, QTableWidget)
            self._tab_conexion(QFormLayout, QLineEdit, QPushButton, QHBoxLayout, QCheckBox, QPlainTextEdit, QWidget, QVBoxLayout)
            self._tab_carpetas(QHBoxLayout, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QLabel, QLineEdit, QTableWidget)
            self._tab_documento(QHBoxLayout, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QLabel)
            self._tab_secuencial(QFormLayout, QLineEdit, QSpinBox, QCheckBox, QPushButton, QTableWidget, QWidget, QVBoxLayout, QHBoxLayout)
            self._tab_envio(QFormLayout, QComboBox, QLineEdit, QSpinBox, QCheckBox, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QHBoxLayout)
            self.QFileDialog, self.QMessageBox, self.QTableWidgetItem = QFileDialog, QMessageBox, QTableWidgetItem
            if ST:
                ST.pulir(self)
            if os.path.exists(RUTA_APPSETTINGS):                                         # se carga sola al abrir
                self._seguro(self.cargar_config)

        # ---------------------------------------------------------------- util
        def escribir(self, t):
            self.log.appendPlainText("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), t))

        def _seguro(self, fn):
            try:
                fn()
            except Exception as ex:                                  # todo error va al log, nunca con claves
                self.escribir("ERROR: %s" % ex)

        # ---------------------------------------------------------------- 1 conexion
        # ---------------------------------------------------------------- 0 diagnostico (nuevo v1.6)
        def _tab_diagnostico(self, QHBoxLayout, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QLabel, QCheckBox, QTableWidget):
            p = QWidget(); v = QVBoxLayout(p)
            self.l_salud = QLabel(""); self.l_salud.setWordWrap(True); self.l_salud.hide(); v.addWidget(self.l_salud)   # 1.14
            v.addWidget(QLabel("Escribe o pega cheques, TF:numero, numeros de documento o GUID (uno por linea o separados por coma). "
                               "Por cada uno mira TRANSACCION_FE (solo lectura) y elige: REENVIAR (estado 1/-1 con requerimiento "
                               "completo: mismo numero y clave), REPROCESAR (sin fila, sin requerimiento o rechazado de CR) o NADA (estado 0).",
                               objectName="suave", wordWrap=True))
            self.t_diag = QPlainTextEdit(); self.t_diag.setMaximumHeight(90); v.addWidget(self.t_diag)
            fila = QHBoxLayout()
            b = QPushButton("Diagnosticar", objectName="primario"); b.clicked.connect(lambda: self._seguro(self.diagnosticar)); fila.addWidget(b)
            b = QPushButton("Traer problemas de fiscalDB", objectName="secundario")   # nuevo 1.14 (MARINA 04/12)
            b.setToolTip("Solo lectura: trae de TRANSACCION_FE (últimos 30 días) los TF_ESTADO 1/-1/6 y los que en\n"
                         "TF_ESTADO_COMPROBANTE dicen Rechazado, Error o En proceso hace más de 6 h, y los diagnostica.")
            b.clicked.connect(lambda: self._seguro(self.traer_problemas)); fila.addWidget(b)
            b = QPushButton("Ejecutar el camino de lo seleccionado", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.ejecutar_camino)); fila.addWidget(b)
            self.c_ens_diag = QCheckBox("Ensayo (no envía nada)"); self.c_ens_diag.setChecked(True); fila.addWidget(self.c_ens_diag)
            fila.addStretch(1); v.addLayout(fila)
            fila = QHBoxLayout()                                                         # 1.14: segunda fila (en el CAPS se cortaban)
            for txt, que in (("Copiar requerimiento", "requerimiento"), ("Copiar payload", "payload")):   # nuevo v1.8
                b = QPushButton(txt, objectName="secundario"); b.clicked.connect(lambda _=False, q=que: self._seguro(lambda: self.copiar_xml(q))); fila.addWidget(b)
            b = QPushButton("Guardar como...", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.guardar_xml)); fila.addWidget(b)
            b = QPushButton("Copiar identificadores", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.copiar_ids)); fila.addWidget(b)   # v1.9
            b = QPushButton("Abrir en el portal", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.abrir_portal)); fila.addWidget(b)
            b = QPushButton("Reenvío avanzado...", objectName="secundario")   # nuevo 02/12/2026: kit para el CAPS / ApiClientV5
            b.setToolTip("Abre «Reenvío Simphony» con estos mismos cheques/números: arma el SQL y el PowerShell para el CAPS "
                         "(sin Python) o manda TF_TRAMA_SAT al ApiClientV5 (9040). No envía nada por sí solo.")
            b.clicked.connect(lambda: self._seguro(self.reenvio_avanzado)); fila.addWidget(b)
            b = QPushButton("Exportar CSV", objectName="secundario")                     # nuevo 1.14
            b.setToolTip("Guarda el diagnóstico (con estado del comprobante, clave y motivo) en un CSV para el ticket o el portal.")
            b.clicked.connect(lambda: self._seguro(self.exportar_csv)); fila.addWidget(b)
            fila.addStretch(1); v.addLayout(fila)
            fila = QHBoxLayout()                                                         # nuevo v1.7: apagadas al abrir
            self.c_nuevo_num = QCheckBox("Cambiar secuencial (numero nuevo)")
            self.c_nuevo_num.setToolTip("Reserva el siguiente numero del secuencial del documento (tipo, establecimiento y punto).")
            self.c_fecha_hoy = QCheckBox("Fecha de emision a hoy")
            self.c_fecha_hoy.setToolTip("FechaEmision a la hora de este equipo, con el mismo formato que trae; limpia ClaveAcceso.")
            for c in (self.c_nuevo_num, self.c_fecha_hoy):
                c.setChecked(False); fila.addWidget(c)
                c.toggled.connect(lambda _=False: self.diag and self._seguro(self.diagnosticar))
            fila.addStretch(1); v.addLayout(fila)
            self.cambios = []
            self.COLS_DIAG = ("entrada", "tf_num", "cheque", "estado", "estado_comprobante", "numero", "id_req", "num_completo",
                              "cufe", "camino", "motivo")   # v1.9; 1.14: estado_comprobante (TF_ESTADO 0 no es autorizado)
            self.tb_diag = QTableWidget(0, len(self.COLS_DIAG)); self.tb_diag.setHorizontalHeaderLabels(self.COLS_DIAG)
            self.tb_diag.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            self.tb_diag.cellDoubleClicked.connect(lambda *_: self._seguro(self.ejecutar_camino))
            self.tb_diag.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)          # nuevo v1.8: copiar el XML
            self.tb_diag.customContextMenuRequested.connect(lambda pos: self._seguro(lambda: self.menu_diag(pos)))
            v.addWidget(self.tb_diag, 1)
            self.diag = []
            self.tabs.addTab(p, "0 · Diagnostico")

        def reenvio_avanzado(self):
            """nuevo 02/12/2026: abre reenvio_simphony.py con lo que ya está escrito o diagnosticado (cheques / TF / números)."""
            numeros = orden_reenvio_avanzado_numeros(self.t_diag.toPlainText(), self.diag)
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reenvio_simphony.py")
            if not os.path.isfile(script):
                return self.escribir("No encuentro reenvio_simphony.py junto a este archivo.")
            import subprocess
            subprocess.Popen(orden_reenvio_avanzado(script, numeros), cwd=os.path.dirname(script))
            self.escribir("Abriendo Reenvío Simphony%s." % ((" con " + numeros) if numeros else ""))

        def diagnosticar(self):
            pais = self.c_pais.currentData() if hasattr(self, "c_pais") else "cr"
            self.diag = diagnosticar(self._conn(), self.t_diag.toPlainText(), pais,
                                     self.c_nuevo_num.isChecked(), self.c_fecha_hoy.isChecked())
            self.tb_diag.setRowCount(len(self.diag))
            for i, d in enumerate(self.diag):
                for j, c in enumerate(self.COLS_DIAG):
                    v = "" if d.get(c) is None else str(d.get(c))
                    it = self.QTableWidgetItem(v[:16] + "..." if c == "cufe" and len(v) > 20 else v)   # v1.9: CUFE largo
                    it.setToolTip(v)
                    self.tb_diag.setItem(i, j, it)
            self.tb_diag.resizeColumnsToContents()
            cuenta = {}
            for d in self.diag:
                cuenta[d["camino"]] = cuenta.get(d["camino"], 0) + 1
            self.escribir("Diagnostico: " + ", ".join("%s %d" % kv for kv in cuenta.items()) if cuenta else "Diagnostico: nada que revisar.")

        def traer_problemas(self):
            """nuevo 1.14: lo que está mal en fiscalDB, sin esperar a que el cliente lo reporte (solo lectura)."""
            probs = problemas_fiscaldb(self._conn())
            self.mostrar_salud()                                                     # 1.14: el panorama primero
            if not probs:
                return self.escribir("fiscalDB: nada pendiente, rechazado ni con error en los últimos 30 días.")
            self.t_diag.setPlainText("\n".join("TF:%s" % p["tf_num"] for p in probs))
            self.escribir("fiscalDB: %d para revisar (%s)%s." % (len(probs), resumen_problemas(probs),
                                                                 " · máximo 200, los más nuevos" if len(probs) >= 200 else ""))
            self.diagnosticar()

        def exportar_csv(self):
            if not self.diag:
                raise ValueError("Primero diagnostica (o usa «Traer problemas de fiscalDB»).")
            sug = os.path.join(os.path.expanduser("~"), "Downloads",
                               "diagnostico_simphony_%s.csv" % datetime.now().strftime("%Y%m%d_%H%M"))
            ruta, _ = self.QFileDialog.getSaveFileName(self, "Guardar diagnóstico", sug, "CSV (*.csv)")
            if ruta:
                self.escribir("Diagnóstico guardado: %s" % exportar_diagnostico(self.diag, ruta))

        def _fila_diag(self):
            fila = self.tb_diag.currentRow()
            if fila < 0 or fila >= len(self.diag):
                raise ValueError("Elige una fila del diagnostico.")
            return self.diag[fila]

        def copiar_xml(self, que="requerimiento"):                                          # nuevo v1.8
            d = self._fila_diag()
            x = texto_para_copiar(d, que)
            QApplication.clipboard().setText(x)
            self.escribir("Copiado el %s de %s (TF_NUM %s, %d caracteres)." % (que, d["entrada"], d["tf_num"], len(x)))
            return x

        def guardar_xml(self):
            d = self._fila_diag()
            que = "requerimiento"
            try:
                x = texto_para_copiar(d, que)
            except ValueError:
                que = "payload"
                x = texto_para_copiar(d, que)
            ruta, _ = self.QFileDialog.getSaveFileName(self, "Guardar %s" % que, "%s_%s_TF%s.xml" % (
                "REQ" if que == "requerimiento" else "PAYLOAD", d.get("cheque") or d["entrada"], d["tf_num"]), "XML (*.xml)")
            if ruta:
                with open(ruta, "w", encoding="utf-8") as f:
                    f.write(x)
                self.escribir("Guardado el %s de %s en %s." % (que, d["entrada"], ruta))

        def copiar_ids(self):                                                                # nuevo v1.9
            d = self._fila_diag()
            linea = linea_identificadores(d)
            if not d.get("id_req") and not d.get("cufe"):
                self.escribir("%s: todavia sin IdRequerimiento ni CUFE (el ApiClient no lo ha procesado); copio lo que hay." % d["entrada"])
            QApplication.clipboard().setText(linea)
            self.escribir("Copiado: " + linea)
            return linea

        def abrir_portal(self):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            d = self._fila_diag()
            url = url_portal(self.e_portal.text(), (self.cfg or {}).get("emisor"))
            QApplication.clipboard().setText(linea_identificadores(d))
            QDesktopServices.openUrl(QUrl(url))
            self.escribir("Abierto %s. En Facturacion > Comprobantes busca el numero %s (los identificadores quedaron copiados)." % (
                url, d.get("num_completo") or d.get("numero") or "-"))

        def abrir_cufe(self):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            d = self._fila_diag()
            url = url_cufe(self._conn(), d.get("cufe"), "57" if self.c_pais.currentData() == "col" else "",
                           (self.cfg or {}).get("ambiente_pruebas", True))
            if not url:
                raise ValueError("Solo para documentos de Colombia con CUFE (elige 'col' en Enviar); esta fila no lo tiene.")
            QDesktopServices.openUrl(QUrl(url))
            self.escribir("Abierta la consulta del CUFE: %s" % url)

        def menu_diag(self, pos):
            fila = self.tb_diag.rowAt(pos.y())
            if fila < 0:
                return
            self.tb_diag.selectRow(fila)
            m = QMenu(self)
            for txt, fn in (("Copiar requerimiento", lambda: self.copiar_xml("requerimiento")), ("Copiar payload", lambda: self.copiar_xml("payload")),
                            ("Guardar como...", self.guardar_xml), ("Copiar identificadores", self.copiar_ids),
                            ("Abrir en el portal", self.abrir_portal), ("Ver en la DIAN (CUFE)", self.abrir_cufe),
                            ("Ejecutar el camino", self.ejecutar_camino)):
                m.addAction(txt).triggered.connect(lambda _=False, fn=fn: self._seguro(fn))
            m.exec(self.tb_diag.viewport().mapToGlobal(pos))

        def ejecutar_camino(self):
            filas = sorted({ix.row() for ix in self.tb_diag.selectedIndexes()}) or list(range(len(self.diag)))
            elegidos = [self.diag[i] for i in filas if i < len(self.diag)]
            if not elegidos:
                raise ValueError("Primero diagnostica.")
            reenv = [d for d in elegidos if d["camino"] == REENVIAR]
            repro = [d for d in elegidos if d["camino"] == REPROCESAR]
            pide = self.c_nuevo_num.isChecked() or self.c_fecha_hoy.isChecked()
            for d in elegidos:
                if d["camino"] != NADA:
                    continue
                self.escribir("%s: %s" % (d["entrada"], d["motivo"]))
                if pide and not repro and self.QMessageBox.warning(
                        self, "Ya autorizado", "%s (TF_NUM %s) esta en estado 0: YA ESTA AUTORIZADO.\nCambiarle %s y enviarlo "
                        "DUPLICA el comprobante. ¿Seguro que quieres hacerlo?" % (
                            d["entrada"], d["tf_num"], " y ".join(t for t, on in (("el numero", self.c_nuevo_num.isChecked()),
                                                                                  ("la fecha", self.c_fecha_hoy.isChecked())) if on)),
                        self.QMessageBox.StandardButton.Yes | self.QMessageBox.StandardButton.No,
                        self.QMessageBox.StandardButton.No) == self.QMessageBox.StandardButton.Yes:
                    repro = [dict(d, camino=REPROCESAR, mantener=not self.c_nuevo_num.isChecked())]
                    self.escribir("%s: confirmado reprocesar un comprobante ya autorizado." % d["entrada"])
            if reenv and not self.c_ens_diag.isChecked():      # nuevo v1.12.2: se vuelve a leer justo antes del envio real
                frescos = []
                for d in reenv:
                    fila = leer_filas(self._conn(), "TF:%s" % d["tf_num"])
                    ahora = decidir(fila, self.c_pais.currentData())
                    if ahora["camino"] != REENVIAR:
                        self.escribir("%s (TF_NUM %s) cambio desde el diagnostico: %s. No se reenvia." % (
                            d["entrada"], d["tf_num"], ahora["motivo"]))
                    else:
                        frescos.append(d)
                reenv = frescos
            if reenv:
                ids = [d["tf_num"] for d in reenv]
                if self.c_ens_diag.isChecked():
                    self.escribir("ENSAYO: se mandaria ProcesarComprobantesPendientes con TF_NUM %s (mismo numero y clave)." % ids)
                elif self.QMessageBox.question(self, "Reenviar", "ENVIO REAL: ProcesarComprobantesPendientes en %s para TF_NUM %s.\n"
                                               "Se reprocesan con su mismo numero y clave. ¿Seguir?" % (self.e_api.text(), ids)
                                               ) == self.QMessageBox.StandardButton.Yes:
                    r = reenviar_pendientes(self.e_api.text(), ids)
                    self.escribir("ProcesarComprobantesPendientes %s: HTTP %s %s" % (ids, r["http"],
                                                                                     enmascarar_secretos(r["texto"][:300])))   # v1.12.2
            if repro:
                d = repro[0]
                if len(repro) > 1:
                    self.escribir("REPROCESAR va de a uno: abro %s; los demas quedan en la tabla." % d["entrada"])
                f = d.get("fila")
                docs = documentos_para_reprocesar(f) if f else None                 # cambio v1.10
                if docs:
                    self.t_doc.setPlainText(docs[0]); self.t_orig.setPlainText(docs[1])
                    self.escribir("%s: se carga %s." % (d["entrada"], docs[2]))
                    self.numero_bd = str(f.get("numero") or "")
                    self.tf_num_doc = f.get("tf_num")                                 # v1.12
                    self.c_mantener.setChecked(bool(d["mantener"]))
                    self.s_num.setValue(0)
                    self.cambios = []
                    self.analizar_doc()
                    if self.c_fecha_hoy.isChecked():                                    # nuevo v1.7
                        self._aplicar_fecha_hoy(f)
                    if self.c_nuevo_num.isChecked():                                    # nuevo v1.7
                        self._reservar_nuevo()
                    self.tabs.setCurrentWidget(self.p_envio)
                    self.escribir("%s: TF_NUM %s cargado; %s. Revisa en Enviar (vista previa / modo prueba)." % (
                        d["entrada"], f["tf_num"], "; ".join(self.cambios) or (
                            "se mantiene el numero %s" % f.get("numero") if d["mantener"] else "numero nuevo: reservalo en Secuencial")))
                else:
                    self.e_ch_buscar.setText(str(d.get("cheque") or d["entrada"]))
                    self.tabs.setCurrentWidget(self.p_carpetas)
                    self.buscar_carpetas()
                    self.escribir("%s: no hay payload en la BD; lo busco en las carpetas (doble clic para abrirlo)." % d["entrada"])

        def _aplicar_fecha_hoy(self, f):
            """v1.7: requerimiento (TF_TRAMA_SAT completo o el payload transformado con la plantilla) con FechaEmision a hoy;
            queda arriba en Documento y el payload original abajo (se manda con la plantilla literal)."""
            trama = (f.get("trama") or "").strip()
            if trama.startswith("<Requerimiento") and len(trama) >= MIN_TRAMA:
                req, origen = trama, "TF_TRAMA_SAT"
            else:
                plantilla = self.e_xslt.text().strip()
                if not plantilla:
                    raise ValueError("Para la fecha a hoy hace falta la plantilla PAYLOAD_TO_REQ (pestana Enviar).")
                req = transformar(self.e_api.text(), self.c_pais.currentData(), f["payload"], plantilla_texto(plantilla), self.cfg)
                origen = "payload transformado con %s" % os.path.basename(plantilla)
            req, vieja, nueva = fecha_a_hoy(req, pais=ISO_PAIS.get(codigo_pais(self.c_pais.currentData()), ""))   # v1.12.2
            self.t_doc.setPlainText(req); self.t_orig.setPlainText(f["payload"])
            self.cambios.append("FechaEmision %s -> %s (%s; ClaveAcceso limpia)" % (vieja, nueva, origen))
            self.analizar_doc()

        def _reservar_nuevo(self):
            """v1.7: reserva UN numero del secuencial del documento (UPDLOCK/HOLDLOCK; ensayo = ROLLBACK). Si no existe el
            secuencial lanza el error y no se sigue."""
            doc, _ = decodificar(self.t_doc.toPlainText())
            tipo, est, pto = documento_para_reserva(analizar(doc), self.c_pais.currentData())
            ens = self.c_ens_diag.isChecked()
            if not ens and self.QMessageBox.question(              # nuevo v1.12.2: igual que la pestana Secuencial
                    self, "Reservar", "Cambio REAL en SECUENCIALES: reservar 1 numero de %s / %s / %s. ¿Seguir?" % (
                        tipo, est, pto)) != self.QMessageBox.StandardButton.Yes:
                raise ValueError("Reserva cancelada: no se toco SECUENCIALES.")
            try:
                r = reservar(self._conn(), tipo, est, pto, 1, ensayo=ens)
            except Exception as ex:
                raise ValueError("No se pudo reservar el secuencial %s / %s / %s: %s. No se envia." % (tipo, est, pto, str(ex).rstrip(".")))
            self.c_mantener.setChecked(False)
            self.s_num.setValue(0 if ens else r["desde"])      # cambio v1.12.2: el numero del ensayo no se reservo de
            #                                                    verdad: no queda listo para un envio real (duplicaria)
            self.cambios.append("numero nuevo %d del secuencial %s / %s / %s%s" % (
                r["desde"], tipo, est, pto, " (ENSAYO: reserva deshecha con ROLLBACK, el numero es ilustrativo)" if ens else " (RESERVADO)"))

        def _tab_conexion(self, QFormLayout, QLineEdit, QPushButton, QHBoxLayout, QCheckBox, QPlainTextEdit, QWidget, QVBoxLayout):
            p = QWidget(); v = QVBoxLayout(p); f = QFormLayout()
            self.e_cfg = QLineEdit(RUTA_APPSETTINGS)
            fila = QHBoxLayout(); fila.addWidget(self.e_cfg, 1)
            b = QPushButton("Leer appsettings", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.cargar_config))
            fila.addWidget(b)
            f.addRow("appsettings.json del Api", fila)
            self.e_api = QLineEdit("http://localhost:8098/")
            self.e_portal = QLineEdit("http://localhost:9020/")                                  # nuevo v1.9
            self.e_portal.setToolTip("Portal mySatcom (SiteV5). No esta en el appsettings del Api: en el lab es http://localhost:9020/; "
                                     "en cada cliente pon la suya")
            f.addRow("Swagger (Api Integraciones)", self.e_api)
            f.addRow("Portal mySatcom", self.e_portal)
            self.e_srv = QLineEdit(); self.e_base = QLineEdit("fiscalDB")
            self.c_win = QCheckBox("Autenticacion de Windows (si no, usuario SQL del appsettings)")
            f.addRow("Servidor SQL", self.e_srv); f.addRow("Base", self.e_base); f.addRow("", self.c_win)
            v.addLayout(f)
            fila = QHBoxLayout()
            for txt, fn in (("Probar BD", self.probar_bd), ("Probar Swagger", self.probar_api)):
                b = QPushButton(txt, objectName="primario"); b.clicked.connect(lambda _=False, fn=fn: self._seguro(fn)); fila.addWidget(b)
            fila.addStretch(1); v.addLayout(fila)
            self.t_cfg = QPlainTextEdit(readOnly=True); v.addWidget(self.t_cfg, 1)
            self.tabs.addTab(p, "1 · Conexion")

        def cargar_config(self):
            self.cfg = leer_appsettings(self.e_cfg.text().strip())
            self.cn = None
            try:                                                                         # 1.15: configuracion efectiva
                self.plano_api = leer_config_api(self.cfg["ruta"])
                self.ctx_api = contexto_api(self.plano_api)
            except Exception:
                self.plano_api, self.ctx_api = None, {}
            self.e_api.setText(self.cfg["url_api"])
            self.e_srv.setText(self.cfg["conn"]["servidor"]); self.e_base.setText(self.cfg["conn"]["base"])
            self.c_win.setChecked(self.cfg["conn"]["win_auth"])
            pais = ""
            try:                                                                         # v1.11: pais del emisor (sat_catalogo)
                cur = self._conn().cursor()
                cur.execute("SELECT TOP (1) em_pais FROM sat_catalogo.dbo.sc_emisor WITH (NOLOCK) WHERE em_nemonico = ?", (self.cfg["emisor"],))
                r = cur.fetchone(); self._conn().rollback()
                if r and r[0] is not None:
                    cod = int(r[0])
                    self.pais_cfg = cod                                                  # n29
                    pais = "%s (%d)" % (PAIS_POR_CODIGO.get(cod, "?"), cod)
                    if hasattr(self, "c_pais") and RUTA_POR_CODIGO.get(cod):
                        self.c_pais.setCurrentIndex(self.c_pais.findData(RUTA_POR_CODIGO[cod]))
            except Exception:
                pass
            if not pais and self.cn is not None:                                         # 1.14: CAPS sin sat_catalogo
                try:
                    cod = pais_de_bd(self._conn())
                except Exception:
                    cod = None
                if cod:
                    self.pais_cfg = cod
                    pais = "%s (%d, por fiscalDB)" % (PAIS_POR_CODIGO.get(cod, "?"), cod)
                    if hasattr(self, "c_pais") and RUTA_POR_CODIGO.get(cod):
                        self.c_pais.setCurrentIndex(self.c_pais.findData(RUTA_POR_CODIGO[cod]))
            if hasattr(self, "e_xslt"):                                                  # v1.11: plantillas del config, salvo que se elijan a mano
                if not self.xslt_manual:
                    self.e_xslt.setText(self.cfg["plantilla"])
                if not self.resp_manual and plantilla_info(self.cfg["plantilla_resp"])[0]:
                    self.e_resp.setText(self.cfg["plantilla_resp"])
                self._origen_plantillas()
            if self.cn is not None and hasattr(self, "l_salud"):                       # 1.14: salud al abrir
                try:
                    self.mostrar_salud()
                except Exception:
                    pass
            carpetas = rutas_pendientes(self.cfg)
            texto = resumen_config(self.cfg, pais, self.e_portal.text().strip(), carpetas)
            avisos = [txt for t, _, txt in alertas_config(self.plano_api)] if self.plano_api else []
            efectiva = texto_config_efectiva(self.cfg["ruta"], self.plano_api) if self.plano_api else ""
            self.t_cfg.setPlainText(texto + ("\n\n" + efectiva if efectiva else ""))
            self.t_cfg_top.setPlainText(texto + ("\nLo que puede explicar un caso (pestaña 1 · Conexion: todas las llaves):\n  "
                                                 + "\n  ".join(avisos) if avisos else ""))
            self.escribir("Config cargada de %s: emisor %s, AmbientePruebas %s." % (self.cfg["ruta"], self.cfg["emisor"], self.cfg["ambiente_pruebas"]))
            for n, ruta in (("PAYLOAD_TO_REQ", self.cfg["plantilla"]), ("respuesta", self.cfg["plantilla_resp"])):
                if not plantilla_info(ruta)[0]:
                    self.escribir("AVISO: la plantilla %s del config no existe: %s" % (n, ruta))

        def cambiar_config(self):                                                        # nuevo v1.11
            ruta, _ = self.QFileDialog.getOpenFileName(self, "appsettings.json del Api Integraciones (tambien \\\\EQUIPO\\C$\\...)",
                                                       os.path.dirname(self.e_cfg.text() or RUTA_APPSETTINGS), "appsettings (*.json);;Todos (*.*)")
            if ruta:
                self.e_cfg.setText(ruta)
                self.xslt_manual = self.resp_manual = False
                self.cargar_config()

        def _origen_plantillas(self):
            for e, manual, clave in ((self.e_xslt, self.xslt_manual, "Name_File_Request"), (self.e_resp, self.resp_manual, "Name_File_Response")):
                ruta = e.text().strip()
                if not ruta:
                    e.setToolTip("Vacia: el Api usa la suya")
                    continue
                existe, b64, _ = plantilla_info(ruta)
                e.setToolTip("%s%s%s" % ("Elegida a mano" if manual else "Del config (DirectoryXSLT\\%s)" % clave,
                                         "" if existe else " - NO EXISTE", " - en Base64" if b64 else ""))

        def _conn(self):
            c = dict((self.cfg or {}).get("conn") or {"usuario": "", "clave": ""})
            c["servidor"] = self.e_srv.text().strip(); c["base"] = self.e_base.text().strip() or "fiscalDB"
            if not c["servidor"]:
                raise ValueError("Falta el servidor SQL.")
            if self.cn is None:
                self.cn = conectar(c, self.c_win.isChecked())
            return self.cn

        def probar_bd(self):
            self.cn = None
            self.escribir("BD: " + probar_bd(self._conn()))
            self.mostrar_salud()

        def mostrar_salud(self):
            """nuevo 1.14: salud de fiscalDB en el log y en una franja de color arriba del Diagnóstico."""
            s = salud_fiscaldb(self._conn(), getattr(self, "ctx_api", None))
            if not s:
                return None
            for l in s["lineas"]:
                self.escribir(l)
            try:
                import avisos_ui as AV
                AV.aplicar(self.l_salud, s["lineas"][0] + (("  " + s["lineas"][1]) if len(s["lineas"]) > 1 else ""),
                           s["tono"])
                self.l_salud.setVisible(True)
            except Exception:
                pass
            return s

        def probar_api(self):
            ok, t = probar_api(self.e_api.text())
            self.escribir(("Swagger OK\n" if ok else "Swagger con problemas\n") + t)

        # ---------------------------------------------------------------- 2 buscar en carpetas (nuevo v1.3)
        def _tab_carpetas(self, QHBoxLayout, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QLabel, QLineEdit, QTableWidget):
            p = QWidget(); v = QVBoxLayout(p)
            v.addWidget(QLabel("Carpetas donde quedan los que no llegaron al portal (una por linea; sirve \\\\EQUIPO\\C$\\...). "
                               "Se revisan las dos rutas: Api Integraciones (NoAuthorized*/Error*) y POS.API/mySatcom (buzon FTP y originales).",
                               objectName="suave", wordWrap=True))
            self.t_rutas = QPlainTextEdit(); self.t_rutas.setMaximumHeight(110); v.addWidget(self.t_rutas)
            fila = QHBoxLayout()
            b = QPushButton("Rutas de los configs", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.rutas_defecto)); fila.addWidget(b)
            b = QPushButton("Leer config...", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.leer_otro_config)); fila.addWidget(b)
            self.e_ch_buscar = QLineEdit(); self.e_ch_buscar.setPlaceholderText(PISTA_BUSCAR)
            # n28 (Julian): que el texto se lea entero: ancho mínimo por la fuente + margen, y se estira si hay espacio
            self.e_ch_buscar.setMinimumWidth(self.e_ch_buscar.fontMetrics().horizontalAdvance(PISTA_BUSCAR) + 48)
            self.e_ch_buscar.setToolTip(PISTA_BUSCAR + "\nNúmero de cheque, o número de factura completo (SETT1234, FE-…, "
                                        "00100001010000012345) o solo sus dígitos finales.")
            self.e_ch_buscar.returnPressed.connect(lambda: self._seguro(self.buscar_carpetas))
            fila.addWidget(self.e_ch_buscar, 2)
            b = QPushButton("Buscar", objectName="primario"); b.clicked.connect(lambda: self._seguro(self.buscar_carpetas)); fila.addWidget(b)
            self.b_buscar_enc = b                                                   # 1.14: pasa a «Detener» mientras busca
            b = QPushButton("Abrir en Documento", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.abrir_encontrado)); fila.addWidget(b)
            b = QPushButton("PowerShell para el CAPS", objectName="secundario")   # nuevo 1.12.4 (Julian): sin Python en el CAPS
            b.setToolTip("Copia un PowerShell de solo lectura para pegar en el CAPS: busca DENTRO de los XML de NoAuthorizedPayloads,\n"
                         "NoAuthorizedRequerimientosSAT y Error* (lo que hoy se hace con la vista previa) los cheques o facturas\n"
                         "escritos en el campo de búsqueda (varios separados por coma o espacio), y dice cuáles aparecieron y cuáles no.\n"
                         "Arriba del script: $Desde/$Hasta (fechas) y $Copiar = $true para llevarlos a Descargas.")
            b.clicked.connect(lambda: self._seguro(self.copiar_ps_caps)); fila.addWidget(b)
            fila.addStretch(1); v.addLayout(fila)
            self.COLS_ENC = ("origen", "como", "tipo", "cheque", "factura", "fecha", "codigo", "total", "fecha_archivo", "archivo", "carpeta")   # n28: factura
            self.tb_enc = QTableWidget(0, len(self.COLS_ENC)); self.tb_enc.setHorizontalHeaderLabels(self.COLS_ENC)
            self.tb_enc.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            self.tb_enc.cellDoubleClicked.connect(lambda *_: self._seguro(self.abrir_encontrado))
            v.addWidget(self.tb_enc, 1)
            self.encontrados = []
            self.p_carpetas = p; self.tabs.addTab(p, "2 · Buscar en carpetas")

        def copiar_ps_caps(self):                                                     # nuevo 1.12.4
            lista = self.e_ch_buscar.text()
            extra = [l.strip() for l in self.t_rutas.toPlainText().splitlines() if l.strip()]
            ps = ps_buscar_no_autorizados(lista, extra=extra)
            QApplication.clipboard().setText(ps)
            n = len([x for x in re.split(r"[\s,;|]+", lista) if x.strip()])
            self.escribir("PowerShell para el CAPS copiado (%s; solo lectura, ASCII). Pégalo en PowerShell del CAPS; "
                          "arriba puedes poner $Desde/$Hasta y $Copiar = $true." % (
                              "%d buscado%s" % (n, "" if n == 1 else "s") if n else "sin lista: muestra los 60 más nuevos"))

        def rutas_defecto(self):
            rs = rutas_pendientes(self.cfg)
            self.t_rutas.setPlainText("\n".join(r for _, r in rs))
            self.escribir("%d carpetas por defecto (%d existen en este equipo)." % (len(rs), sum(os.path.isdir(r) for _, r in rs)))

        def leer_otro_config(self):                                                   # nuevo v1.5
            ruta, _ = self.QFileDialog.getOpenFileName(self, "Config del cliente (POS.API, servicio, mySatcom...)", r"C:\MySatcom",
                                                       "Configs (*.config *.json);;Todos (*.*)")
            if not ruta:
                return
            nuevas = rutas_de_config(ruta, "Config")
            actuales = [l.strip() for l in self.t_rutas.toPlainText().splitlines() if l.strip()]
            agregar = [p for _, _, p in nuevas if p not in actuales]
            self.t_rutas.setPlainText("\n".join(actuales + list(dict.fromkeys(agregar))))
            self.escribir("%s: %d carpeta(s) de comprobantes (%s)." % (ruta, len(agregar),
                          ", ".join(sorted({k.rsplit('.', 1)[-1] for _, k, _ in nuevas})) or "ninguna clave de ruta"))

        def buscar_carpetas(self):
            """cambio 1.14 (MARINA 04/12): la búsqueda va en un hilo aparte (en el CAPS se quedaba «No responde»), con
            avance y botón Detener; lee como mucho los MAX_ARCHIVOS_ESCANEO más nuevos."""
            hilo = getattr(self, "_hilo_enc", None)
            if hilo is not None and hilo.isRunning():
                self._parar_enc = True
                return self.escribir("Deteniendo la búsqueda…")
            if not self.t_rutas.toPlainText().strip():
                self.rutas_defecto()
            rutas = [("Carpeta", l.strip()) for l in self.t_rutas.toPlainText().splitlines() if l.strip()]
            etq = {os.path.normcase(r): e for e, r in rutas_pendientes(self.cfg)}
            rutas = [(etq.get(os.path.normcase(r), "Carpeta"), r) for _, r in rutas]
            aguja = self.e_ch_buscar.text()
            self._parar_enc, self._resumen_enc = False, {}
            from PySide6.QtCore import QThread, Signal

            class HiloEscaneo(QThread):
                avance = Signal(int, int)
                listo = Signal(object)

                def run(h):
                    try:
                        r = escanear(rutas, aguja, avisar=lambda i, n: h.avance.emit(i, n),
                                     parar=lambda: self._parar_enc, resumen=self._resumen_enc)
                    except Exception as ex:                  # se informa en el log, nunca se cae la ventana
                        r = ex
                    h.listo.emit(r)

            self._hilo_enc = HiloEscaneo()
            self._hilo_enc.avance.connect(lambda i, n: self.b_buscar_enc.setText("Detener (%d/%d)" % (i, n)))
            self._hilo_enc.listo.connect(lambda r: self._seguro(lambda: self._carpetas_listo(r, rutas)))
            self.b_buscar_enc.setText("Detener")
            self.escribir("Buscando «%s» en %d carpeta(s)…" % (aguja or "todo", len(rutas)))
            self._hilo_enc.start()

        def _carpetas_listo(self, r, rutas):
            self.b_buscar_enc.setText("Buscar")
            if isinstance(r, Exception):
                raise r
            faltan = [x for _, x in rutas if not os.path.isdir(x)]
            self.encontrados = r
            rs = self._resumen_enc or {}
            if rs.get("tope") or rs.get("cortado"):
                self.escribir("Revisados %d de %d archivos%s (los más nuevos primero)." % (
                    rs.get("revisados", 0), rs.get("total", 0), ", detenido" if rs.get("cortado") else
                    "; para lo más viejo usa «PowerShell para el CAPS» o quita carpetas grandes (FTP)"))
            self.tb_enc.setRowCount(len(self.encontrados))
            for i, d in enumerate(self.encontrados):
                for j, c in enumerate(self.COLS_ENC):
                    self.tb_enc.setItem(i, j, self.QTableWidgetItem(str(d.get(c, ""))))
            self.tb_enc.resizeColumnsToContents()
            existen = [r for _, r in rutas if os.path.isdir(r)]           # n28: que se vea dónde SÍ buscó
            self.escribir("%d documento(s) encontrados en %d carpeta(s): %s.%s" % (
                len(self.encontrados), len(existen), ", ".join(existen) or "ninguna",
                (" No están en este equipo (normal: cada servidor usa una de las dos variantes, con o sin \\Api): "
                 + ", ".join(faltan)) if faltan else ""))

        def abrir_encontrado(self):
            fila = self.tb_enc.currentRow()
            if fila < 0 or fila >= len(self.encontrados):
                raise ValueError("Elige un documento de la lista.")
            d = self.encontrados[fila]
            with open(d["ruta"], encoding="utf-8-sig", errors="replace") as f:
                t, _ = decodificar(f.read())
            self.t_doc.setPlainText(t)
            self.t_orig.setPlainText("")                  # cambio v1.10: no arrastrar el payload de otro cheque
            self.numero_bd = ""
            self.tf_num_doc = None                                                         # v1.12
            if d["tipo"] == "requerimiento":              # v1.10: requerimiento ya numerado -> se mantiene su numero
                self.c_mantener.setChecked(numero_original(analizar(t)) > 0)
            self.escribir("Abierto %s (%s, cheque %s)." % (d["ruta"], d["tipo"], d["cheque"]))
            self.tabs.setCurrentWidget(self.p_doc)
            self._despues_de_cargar(os.path.basename(d["ruta"]))                            # n29: analiza, avisa y avanza

        # ---------------------------------------------------------------- 3 documento
        def _tab_documento(self, QHBoxLayout, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QLabel):
            p = QWidget(); v = QVBoxLayout(p)
            self.l_paso = QLabel("Abre un documento en «2 · Buscar en carpetas», cárgalo o pégalo aquí.", objectName="suave")
            self.l_paso.setWordWrap(True); v.addWidget(self.l_paso)                         # n29: el siguiente paso, arriba
            self.l_choque_doc = QLabel(""); self.l_choque_doc.setWordWrap(True); self.l_choque_doc.hide()
            v.addWidget(self.l_choque_doc)                                                 # n29: país / emisor / ambiente
            fila = QHBoxLayout()
            for txt, fn in (("Cargar archivo...", self.cargar_doc), ("Decodificar / analizar", self.analizar_doc)):
                b = QPushButton(txt, objectName="secundario"); b.clicked.connect(lambda _=False, fn=fn: self._seguro(fn)); fila.addWidget(b)
            fila.addSpacing(20)
            from PySide6.QtWidgets import QLineEdit
            self.e_buscar = QLineEdit(); self.e_buscar.setPlaceholderText("Cheque o TF:numero")
            self.e_buscar.setMaximumWidth(180); fila.addWidget(self.e_buscar)
            b = QPushButton("Traer de la BD", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.traer_bd)); fila.addWidget(b)
            fila.addStretch(1); v.addLayout(fila)
            v.addWidget(QLabel("Payload (<OraPayloadEntity>) o requerimiento (<Requerimiento>), en claro o \"encriptado\" (Base64/gzip/ofuscado):"))
            self.t_doc = QPlainTextEdit(); v.addWidget(self.t_doc, 2)
            self._t_doc_ocupado = False                                                    # n29: al pegar, se analiza solo
            from PySide6.QtCore import QTimer as _QT
            self._t_doc_reloj = _QT(self); self._t_doc_reloj.setSingleShot(True); self._t_doc_reloj.setInterval(600)
            self._t_doc_reloj.timeout.connect(lambda: self._despues_de_cargar("pegado", avanzar=False, callado=True))
            self.t_doc.textChanged.connect(lambda: self._t_doc_ocupado or self._t_doc_reloj.start())
            v.addWidget(QLabel("Payload original del cheque (opcional, solo con requerimiento; sin el se manda un payload minimo):"))
            fila = QHBoxLayout()
            b = QPushButton("Cargar payload original...", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.cargar_orig)); fila.addWidget(b)
            fila.addStretch(1); v.addLayout(fila)
            self.t_orig = QPlainTextEdit(); v.addWidget(self.t_orig, 1)
            self.l_doc = QLabel("", objectName="suave"); self.l_doc.setWordWrap(True); v.addWidget(self.l_doc)
            self.p_doc = p; self.tabs.addTab(p, "3 · Documento")

        def _abrir(self, destino):
            ruta, _ = self.QFileDialog.getOpenFileName(self, "Abrir", "", "XML o texto (*.xml *.txt);;Todos (*.*)")
            if ruta:
                with open(ruta, encoding="utf-8-sig", errors="replace") as f:
                    destino.setPlainText(f.read())
                self.escribir("Cargado %s" % ruta)

        def cargar_doc(self):
            self._abrir(self.t_doc)
            if self.t_doc.toPlainText().strip():
                self._despues_de_cargar("archivo")                                         # n29

        # ---- n29: guía automática ----------------------------------------------------------
        def _aviso(self, etiqueta, texto, tono):
            """n30 (Julian): las alertas y advertencias siempre llamativas: franja de color con fondo, borde y letra
            grande en negrita. ok = verde, warn = ámbar, bad = rojo (lo que bloquea)."""
            try:
                import avisos_ui as AV                                                    # el estilo común (n30)
                if AV.nivel_de(tono):
                    return AV.aplicar(etiqueta, texto, tono)
            except ImportError:
                pass
            T = getattr(ST, "TEMA", None) or {}
            etiqueta.setText(texto)
            etiqueta.setStyleSheet("color: %s;" % T.get("muted", "gray"))
            etiqueta.setVisible(bool(texto))

        def _pais_cfg(self):
            return getattr(self, "pais_cfg", None)

        def _info_actual(self):
            doc, _ = decodificar(self.t_doc.toPlainText())
            return analizar(doc) if doc.strip() else None

        def _pintar_choques(self, info):
            ch = choques_documento(info, self.cfg, self._pais_cfg()) if info else []
            texto = "\n".join(c["texto"] for c in ch)
            tono = "bad" if any(c["bloquea"] for c in ch) else ("warn" if ch else "")   # n30: lo que bloquea, en rojo
            for et in (self.l_choque_doc, getattr(self, "l_choque_env", None)):
                if et is not None:
                    self._aviso(et, texto, tono)
            return ch

        def _despues_de_cargar(self, origen="", avanzar=True, callado=False):
            """n29: decodifica y analiza solo, dice el siguiente paso (verde o ámbar), avisa choques y, si no hay nada que
            corregir, pasa a la pestaña que corresponde."""
            self._t_doc_ocupado = True
            try:
                if not self.t_doc.toPlainText().strip():
                    return
                try:
                    info = self.analizar_doc()
                except ValueError as ex:
                    if not callado:
                        self._aviso(self.l_paso, "No reconozco el documento: %s" % ex, "warn")
                        self.escribir("AVISO: %s" % ex)
                    return
                ch = self._pintar_choques(info)
                pest, por_que = siguiente_paso(info, getattr(self, "numero_bd", ""))
                pais = PAIS_POR_CODIGO.get(codigo_pais(info.get("pais")), info.get("pais") or "?")
                que = "%s %s" % ("cheque" if info.get("cheque") else info["tipo"], info.get("cheque") or "")
                bloquea = [c for c in ch if c["bloquea"]]
                if bloquea:
                    texto = "Revisar: %s (%s) tiene %d aviso(s) abajo. Siguiente, cuando esté claro: %s →" % (que.strip(), pais, len(ch), pest)
                    self._aviso(self.l_paso, texto, "warn")
                elif ch:                                                                    # solo avisos (ambiente): sigue
                    texto = "Listo, con %d aviso(s): %s (%s). Siguiente: %s → (%s)" % (len(ch), que.strip(), pais, pest, por_que)
                    self._aviso(self.l_paso, texto, "warn")
                else:
                    texto = "Listo: %s (%s). Siguiente: %s → (%s)" % (que.strip(), pais, pest, por_que)
                    self._aviso(self.l_paso, texto, "ok")
                self.escribir(texto)
                if pest.startswith("5") and info["tipo"] == "requerimiento":
                    self.c_mantener.setChecked(True)
                if avanzar and not bloquea:
                    destino = self.p_envio if pest.startswith("5") else self.p_sec
                    self.tabs.setCurrentWidget(destino)
            finally:
                self._t_doc_ocupado = False
                self._t_doc_reloj.stop()

        def traer_bd(self):
            buscar = self.e_buscar.text().strip()
            if not buscar:                                                              # n29: casilla vacía
                info = None
                try:
                    info = self._info_actual()
                except ValueError:
                    info = None
                if not (info and info.get("cheque")):
                    self._aviso(self.l_paso, "Escribe el cheque o abre un documento en 2 · Buscar en carpetas.", "warn")
                    self.escribir("Escribe el cheque o abre un documento en 2 · Buscar en carpetas.")
                    return
                buscar = str(info["cheque"])
                self.e_buscar.setText(buscar)
                self.escribir("Uso el cheque del documento: %s." % buscar)
            d = traer_documentos(self._conn(), buscar)
            if not d:
                raise ValueError("No hay fila en TRANSACCION_FE para '%s'." % buscar)
            if d["requerimiento"]:
                self.t_doc.setPlainText(d["requerimiento"]); self.t_orig.setPlainText(d["payload"])
                que = "requerimiento (TF_TRAMA_SAT) arriba y payload original abajo"
            else:
                self.t_doc.setPlainText(d["payload"]); self.t_orig.setPlainText("")
                que = "payload (TF_PAYLOAD_REQUEST); el requerimiento no se alcanzo a armar"
            self.numero_bd = str(d["numero"] or "")                                       # nuevo v1.4: para "mantener el numero"
            self.tf_num_doc = d.get("tf_num")                                                       # v1.12
            self.escribir("TF_NUM %s cheque %s (estado %s, numero %s): %s." % (d["tf_num"], d["cheque"], d["estado"], d["numero"], que))
            self._despues_de_cargar("BD")                                                    # n29

        def cargar_orig(self):
            self._abrir(self.t_orig)

        def analizar_doc(self):
            t, pasos = decodificar(self.t_doc.toPlainText())
            if pasos:
                self.t_doc.setPlainText(t)
                self.escribir("Decodificado: " + " -> ".join(pasos))
            o, pasos2 = decodificar(self.t_orig.toPlainText())
            if pasos2:
                self.t_orig.setPlainText(o)
            info = analizar(t)
            self.l_doc.setText("%s  cheque %s  fecha %s  Codigo %s  Est/Pto %s-%s  RUC %s  Ambiente %s  Pais %s%s" % (
                info["tipo"].upper(), info.get("cheque"), info.get("fecha"), info.get("codigo"), info.get("establecimiento"),
                info.get("punto"), info.get("ruc"), info.get("ambiente"), info.get("pais"),
                ("  SecuenciaDocumento %s" % info["secuencia"]) if info.get("secuencia") else ""))
            if info.get("establecimiento") and hasattr(self, "e_est"):
                self.e_est.setText(info["establecimiento"])
            if info.get("punto") and hasattr(self, "e_pto"):
                self.e_pto.setText(info["punto"])
            return info

        # ---------------------------------------------------------------- 3 secuencial
        def _tab_secuencial(self, QFormLayout, QLineEdit, QSpinBox, QCheckBox, QPushButton, QTableWidget, QWidget, QVBoxLayout, QHBoxLayout):
            p = QWidget(); v = QVBoxLayout(p)
            from PySide6.QtWidgets import QLabel, QAbstractItemView, QHeaderView
            # n29 (Julian): formulario compacto en una fila; la tabla ocupa el resto y muestra todas las filas
            fila = QHBoxLayout()
            self.e_tipo = QLineEdit("04"); self.e_tipo.setToolTip("CodigoTipo. CR: consumidor final sin identificacion = 04 (tiquete)")
            self.e_est = QLineEdit("001"); self.e_pto = QLineEdit("")
            for w, ancho in ((self.e_tipo, 50), (self.e_est, 70), (self.e_pto, 80)):
                w.setMaximumWidth(ancho)
            self.s_cant = QSpinBox(); self.s_cant.setRange(1, MAX_RESERVA); self.s_cant.setValue(1)
            self.c_ens_sec = QCheckBox("Ensayo (ROLLBACK)"); self.c_ens_sec.setChecked(True)
            self.c_ens_sec.setToolTip("Hace el cambio y lo deshace: ROLLBACK. Reservar de verdad pide confirmacion.")
            for n, wdg in (("Tipo", self.e_tipo), ("Establecimiento", self.e_est), ("Punto", self.e_pto), ("Cantidad", self.s_cant)):
                fila.addWidget(QLabel(n)); fila.addWidget(wdg)
            fila.addWidget(self.c_ens_sec)
            b = QPushButton("Reservar", objectName="primario"); b.clicked.connect(lambda: self._seguro(self.reservar)); fila.addWidget(b)
            fila.addStretch(1)
            b = QPushButton("Ver SECUENCIALES", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.ver_sec)); fila.addWidget(b)
            v.addLayout(fila)
            self.l_tipo_aviso = QLabel(""); self.l_tipo_aviso.setWordWrap(True); self.l_tipo_aviso.hide(); v.addWidget(self.l_tipo_aviso)
            self.l_res = QLabel("", objectName="suave"); v.addWidget(self.l_res)
            self.tb_sec = QTableWidget(0, len(COLS_SEC_VISTA)); self.tb_sec.setHorizontalHeaderLabels(COLS_SEC_VISTA)
            self.tb_sec.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.tb_sec.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            self.tb_sec.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.tb_sec.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            self.tb_sec.cellClicked.connect(lambda r, _c: self._fila_sec_a_form(r))
            v.addWidget(self.tb_sec, 1)
            self.filas_sec = []
            self.e_tipo.textChanged.connect(lambda _t: self._pintar_aviso_tipo())
            self.p_sec = p; self.tabs.addTab(p, "4 · Secuencial")
            self.tabs.currentChanged.connect(lambda _i: self.tabs.currentWidget() is self.p_sec and self._al_entrar_sec())

        def ver_sec(self):
            filas = listar_secuenciales(self._conn())
            self.filas_sec = filas
            self.tb_sec.setRowCount(len(filas))
            for i, fl in enumerate(filas):
                for j, c in enumerate(COLS_SEC_VISTA):
                    self.tb_sec.setItem(i, j, self.QTableWidgetItem("" if fl.get(c) is None else str(fl.get(c))))
            self.tb_sec.resizeColumnsToContents()
            alto = self.tb_sec.horizontalHeader().height() + 4 + sum(self.tb_sec.rowHeight(i) for i in range(min(len(filas), 8)))
            self.tb_sec.setMinimumHeight(alto + (self.tb_sec.horizontalScrollBar().sizeHint().height() if len(filas) else 0))
            self.escribir("%d secuenciales." % len(filas))
            return filas

        def _al_entrar_sec(self):
            """n29: con un documento cargado, lee los secuenciales solo (SELECT), marca la fila del documento y llena el
            formulario desde ella."""
            try:
                info = self._info_actual()
            except ValueError:
                info = None
            if not info:
                return
            try:
                filas = self.ver_sec()
            except Exception as ex:
                self.escribir("No pude leer SECUENCIALES: %s" % str(ex)[:160])
                self._pintar_aviso_tipo()
                return
            i = fila_de_documento(filas, info)
            if i >= 0:
                self.tb_sec.selectRow(i)
                self._fila_sec_a_form(i)
                self.escribir("Secuencial del documento: fila %d (CodigoTipo %s, %s-%s)." % (
                    i + 1, filas[i].get("CodigoTipo"), filas[i].get("Establecimiento"), filas[i].get("Punto")))
            else:
                self.escribir("AVISO: no hay fila de SECUENCIALES para CodigoTipo %s, %s-%s del documento." % (
                    info.get("codigo"), info.get("establecimiento"), info.get("punto")))
            self._pintar_aviso_tipo()

        def _fila_sec_a_form(self, i):
            if 0 <= i < len(self.filas_sec):
                f = self.filas_sec[i]
                self.e_tipo.setText(str(f.get("CodigoTipo") or "").strip())
                self.e_est.setText(str(f.get("Establecimiento") or "").strip())
                self.e_pto.setText(str(f.get("Punto") or "").strip())

        def _pintar_aviso_tipo(self):
            try:
                info = self._info_actual()
            except ValueError:
                info = None
            self._aviso(self.l_tipo_aviso, aviso_tipo(self.e_tipo.text(), info), "warn")

        def reservar(self):
            ens = self.c_ens_sec.isChecked()
            if not ens and self.QMessageBox.question(self, "Reservar", "Cambio REAL en SECUENCIALES: reservar %d numero(s) de %s / %s / %s. ¿Seguir?" % (
                    self.s_cant.value(), self.e_tipo.text(), self.e_est.text(), self.e_pto.text())) != self.QMessageBox.StandardButton.Yes:
                return
            r = reservar(self._conn(), self.e_tipo.text().strip(), self.e_est.text().strip(), self.e_pto.text().strip(),
                         self.s_cant.value(), ensayo=ens)
            msg = "%s: numeros %d a %d (Id %s; estaba en %d)." % ("ENSAYO (ROLLBACK)" if r["ensayo"] else "RESERVADOS",
                                                                     r["desde"], r["hasta"], r["id"], r["antes"])
            self.l_res.setText(msg); self.escribir(msg)
            if not r["ensayo"]:
                self.s_num.setValue(r["desde"])
                self.ver_sec()

        # ---------------------------------------------------------------- 4 envio
        def _tab_envio(self, QFormLayout, QComboBox, QLineEdit, QSpinBox, QCheckBox, QPushButton, QPlainTextEdit, QWidget, QVBoxLayout, QHBoxLayout):
            p = QWidget(); v = QVBoxLayout(p); f = QFormLayout()
            from PySide6.QtWidgets import QLabel as _QL
            self.l_choque_env = _QL(""); self.l_choque_env.setWordWrap(True); self.l_choque_env.hide()   # n29
            v.addWidget(self.l_choque_env)
            self.c_pais = QComboBox()
            for c in PAISES:
                self.c_pais.addItem("%s (%s)" % (c, PAIS_NOMBRE[c]), c)
            self.e_xslt = QLineEdit(""); self.e_xslt.setToolTip("Solo para payload. Por defecto la del Api (DirectoryXSLT\\Name_File_Request)")
            self.e_xslt.textEdited.connect(lambda _t: (setattr(self, "xslt_manual", True), self._origen_plantillas()))   # v1.11
            fila = QHBoxLayout(); fila.addWidget(self.e_xslt, 1)
            b = QPushButton("...", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.elegir_xslt)); fila.addWidget(b)
            self.s_num = QSpinBox(); self.s_num.setRange(0, 999999999); self.s_num.setValue(0)
            self.s_num.setToolTip("SecuenciaDocumento: el numero reservado. 0 = que el Api lo pida a SECUENCIALES")
            self.c_prueba = QCheckBox("Modo prueba del Api (esPrueba = true: no gasta secuencial)"); self.c_prueba.setChecked(True)
            self.c_mantener = QCheckBox("Mantener el numero original (no saca consecutivo nuevo: NumeroDocumento del "
                                        "requerimiento o TF_NUMERO_DOCUMENTO de la BD)")                       # nuevo v1.4
            self.c_mantener.toggled.connect(lambda on: self.s_num.setEnabled(not on))
            self.numero_bd = ""
            self.tf_num_doc = None                                                     # v1.12
            self.e_resp = QLineEdit(""); self.e_resp.setToolTip("Opcional: REQUERIMIENTO_TO_RESPONSE del cliente (vacio = la del Api)")
            self.e_resp.textEdited.connect(lambda _t: (setattr(self, "resp_manual", True), self._origen_plantillas()))   # v1.11
            fila_r = QHBoxLayout(); fila_r.addWidget(self.e_resp, 1)
            b = QPushButton("...", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.elegir_resp)); fila_r.addWidget(b)
            self.e_secreto = QLineEdit("")                                                         # nuevo v1.12
            self.e_secreto.setEchoMode(QLineEdit.EchoMode.Password)
            self.e_secreto.setPlaceholderText("Vacio = se toma del documento, del payload original, de los configs o de la BD")
            self.e_secreto.setToolTip("Colombia: ClaveTecnica de la resolucion DIAN (facturas 01/02) o Pin del software (notas y "
                                      "demas). El Api la necesita para el CUFE/CUDE. Nunca se muestra ni va al log.")
            fila_s = QHBoxLayout(); fila_s.addWidget(self.e_secreto, 1)
            b = QPushButton("Buscar", objectName="secundario"); b.clicked.connect(lambda: self._seguro(self.buscar_secreto))
            b.setToolTip("Busca la ClaveTecnica / Pin en los configs y en TRANSACCION_FE (mismo emisor)"); fila_s.addWidget(b)
            from PySide6.QtWidgets import QLabel
            self.l_secreto = QLabel("", objectName="suave"); fila_s.addWidget(self.l_secreto)
            for n, wdg in (("Pais (ruta Harmony)", self.c_pais), ("Plantilla XSLT", fila), ("Plantilla respuesta", fila_r),
                           ("Numero (SecuenciaDocumento)", self.s_num), ("Clave tecnica / Pin (CO)", fila_s), ("", self.c_mantener),
                           ("", self.c_prueba)):
                f.addRow(n, wdg)
            v.addLayout(f)
            fila = QHBoxLayout()
            for txt, fn, nom in (("Vista previa (solo transforma)", self.vista, "secundario"), ("Enviar por el Swagger", self.enviar, "primario"),
                                 ("Ver fila en TRANSACCION_FE", self.ver_fila, "secundario")):
                b = QPushButton(txt, objectName=nom); b.clicked.connect(lambda _=False, fn=fn: self._seguro(fn)); fila.addWidget(b)
            fila.addStretch(1); v.addLayout(fila)
            self.t_res = QPlainTextEdit(readOnly=True); v.addWidget(self.t_res, 1)
            self.p_envio = p; self.tabs.addTab(p, "5 · Enviar")

        def elegir_xslt(self):
            ruta, _ = self.QFileDialog.getOpenFileName(self, "Plantilla", os.path.dirname(self.e_xslt.text() or RUTA_APPSETTINGS),
                                                       "XSLT (*.xslt *.xsl);;Todos (*.*)")
            if ruta:
                self.e_xslt.setText(ruta); self.xslt_manual = True; self._origen_plantillas()

        def elegir_resp(self):
            ruta, _ = self.QFileDialog.getOpenFileName(self, "Plantilla de respuesta", os.path.dirname(self.e_xslt.text() or RUTA_APPSETTINGS),
                                                       "XSLT (*.xslt *.xsl);;Todos (*.*)")
            if ruta:
                self.e_resp.setText(ruta); self.resp_manual = True; self._origen_plantillas()

        def _preparar(self):
            doc, _ = decodificar(self.t_doc.toPlainText())
            orig, _ = decodificar(self.t_orig.toPlainText())
            numero = self.s_num.value()
            if self.c_mantener.isChecked():                                           # nuevo v1.4
                numero = numero_original(analizar(doc), self.numero_bd)
                if numero <= 0:
                    raise ValueError("No encuentro el numero original: usa un requerimiento con NumeroDocumento o "
                                     "traelo de la BD (TF_NUMERO_DOCUMENTO).")
                self.escribir("Se mantiene el numero original %d." % numero)
            self._num_efectivo = numero                                                # nuevo v1.12.2: lo que de verdad va
            pais = self.c_pais.currentData()
            secretos = self._secretos(doc, orig) if pais == "col" else None                         # v1.12
            return preparar_envio(doc, pais, numero, self.e_xslt.text().strip(), orig, secretos)

        def _secretos(self, doc, orig=""):
            """v1.12: ClaveTecnica / Pin para Colombia. Orden: el documento, lo escrito en Enviar, el payload original,
            los configs (appsettings, mySatcom.config, config del POS API) y TRANSACCION_FE (misma fila, luego el emisor)."""
            info = analizar(doc)
            nombre = campo_col_requerido(info.get("codigo"))
            if valor_campo_doc(doc, nombre):
                self.l_secreto.setText("%s: viene en el documento" % nombre)
                return {}
            v, origen = self.e_secreto.text().strip(), "lo escrito en Enviar"
            if not v and orig.strip():
                v, origen = valor_campo_doc(orig, nombre), "payload original"
            if not v:
                rutas = [(self.cfg or {}).get("ruta") or self.e_cfg.text().strip(), RUTA_MYSATCOM_CONFIG] + list(CONFIGS_POS_API)
                v, origen = secreto_de_config(nombre, rutas)
            if not v:
                try:
                    v, origen = secreto_de_bd(self._conn(), nombre, info.get("ruc") or "", self.tf_num_doc)
                except Exception as ex:
                    self.escribir("No pude buscar %s en la BD: %s" % (nombre, ex))
            self.l_secreto.setText("%s: %s" % (nombre, ("%s, de %s" % (_oculto(v), origen)) if v else "NO ENCONTRADA"))
            return {nombre: (v, origen)} if v else {}

        def buscar_secreto(self):
            doc, _ = decodificar(self.t_doc.toPlainText())
            orig, _ = decodificar(self.t_orig.toPlainText())
            if not doc.strip():
                raise ValueError("Primero carga el documento.")
            r = self._secretos(doc, orig)
            nombre = campo_col_requerido(analizar(doc).get("codigo"))
            if r:
                self.escribir("%s %s encontrada en %s (no se muestra)." % (nombre, _oculto(r[nombre][0]), r[nombre][1]))
            elif not valor_campo_doc(doc, nombre):
                self.escribir("AVISO: " + mensaje_falta_col(nombre, analizar(doc).get("codigo")))

        def vista(self):
            payload, xslt, avisos = self._preparar()
            req = transformar(self.e_api.text(), self.c_pais.currentData(), payload, xslt, self.cfg)
            for a in avisos:
                self.escribir("AVISO: " + a)
            info = analizar(req)
            self.t_res.setPlainText("VISTA PREVIA (no se envio nada)\n%sFecha %s  Codigo %s  %s-%s  SecuenciaDocumento %s  Ambiente %s  Pais %s\n\n%s" % (
                "".join("CAMBIO: %s\n" % c for c in self.cambios),                   # v1.7: fecha vieja -> nueva, numero nuevo
                info.get("fecha"), info.get("codigo"), info.get("establecimiento"), info.get("punto"), info.get("secuencia") or "-",
                info.get("ambiente"), info.get("pais"), enmascarar_secretos(req)))

        def enviar(self):
            prueba = self.c_prueba.isChecked()
            bloqueos = [c["texto"] for c in self._pintar_choques(self._info_actual()) if c["bloquea"]]
            if bloqueos and not prueba:                                                     # n29: el ensayo sí se permite
                self._aviso(self.l_choque_env, "Envío real bloqueado: " + " ".join(bloqueos) +
                            " (El modo prueba sí se puede usar.)", "bad")                   # n30: también en la franja
                raise ValueError("Envío real bloqueado: " + " ".join(bloqueos) + " (El modo prueba sí se puede usar.)")
            payload, xslt, avisos = self._preparar()
            texto = "%s por %s%s\nNumero: %s\n%s%s" % ("Envio en MODO PRUEBA" if prueba else "ENVIO REAL", self.e_api.text().rstrip("/"),
                                                       "/" + RUTA_ENVIAR, getattr(self, "_num_efectivo", 0) or (   # cambio v1.12.2
                                                           "lo saca el Api" + ("" if prueba else
                                                                               " (GASTA un consecutivo de SECUENCIALES)")),
                                                       "".join("SE CAMBIA: %s\n" % c for c in self.cambios),
                                                       "\n".join("- " + a for a in avisos) or "")
            if self.QMessageBox.question(self, "Enviar", texto + "\n\n¿Enviar?") != self.QMessageBox.StandardButton.Yes:
                return
            resp = plantilla_texto(self.e_resp.text().strip()) if self.e_resp.text().strip() else None
            r = enviar(self.e_api.text(), self.c_pais.currentData(), payload, xslt, prueba, self.cfg, resp)
            estado = "RECHAZO codigo %s: %s" % (r["codigo"], r["motivo"]) if r["motivo"] else ("HTTP %s codigo %s" % (r["http"], r["codigo"] or "-"))
            if r.get("vacia"):                                                                   # nuevo 1.12.3
                estado = ("el Api respondió VACÍO (HTTP %s): no armó ni guardó nada. Suele ser un cheque que ya procesó; "
                          "revisa con Diagnosticar antes de repetir" % r["http"])
                self._aviso(self.l_choque_env, "Envío sin efecto: " + estado, "warn")
            self.escribir("Envio %s: %s" % ("(prueba)" if prueba else "REAL", estado))
            ids = ids_de_respuesta(r["texto"])                                                   # nuevo v1.9
            if ids:
                self.escribir("Respuesta del Api: " + "; ".join("%s=%s" % kv for kv in ids.items()))
            if not prueba:
                try:
                    doc, _ = decodificar(self.t_doc.toPlainText())
                    fila = leer_filas(self._conn(), analizar(doc).get("cheque"))
                    if fila:
                        d = {"cheque": fila["cheque"], "tf_num": fila["tf_num"], **identificadores(self._conn(), fila)}
                        self.escribir("Identificadores: %s%s" % (linea_identificadores(d), "" if d.get("id_req") else
                                      " (IdRequerimiento y CUFE aparecen cuando el ApiClient lo procesa: vuelve a Diagnosticar en un rato)"))
                        if str(fila.get("estado")) == "6":                               # nuevo 1.12.3 (lab 03/12)
                            self._aviso(self.l_choque_env, "TF_NUM %s quedó en estado 6 (Ingresado): el servicio no lo toma "
                                        "solo y NO llegó al portal. Revisa el error del Api arriba." % fila["tf_num"], "warn")
                except Exception as ex:
                    self.escribir("No pude leer los identificadores en la BD: %s" % ex)
            self.t_res.setPlainText("HTTP %s\n%s\n\n%s" % (r["http"], estado, enmascarar_secretos(r["texto"])))

        def ver_fila(self):
            doc, _ = decodificar(self.t_doc.toPlainText())
            ch = analizar(doc).get("cheque")
            if not ch:
                raise ValueError("El documento no trae numero de cheque.")
            filas = buscar_transacciones(self._conn(), ch)
            self.t_res.setPlainText("TRANSACCION_FE cheque %s:\n" % ch + ("\n".join(
                " | ".join("%s=%s" % (k, v) for k, v in fl.items()) for fl in filas) or "(sin filas)"))

    v = Ventana()
    v.resize(1150, 800)
    v.showMaximized()
    return app, v


def main(argv=None):
    app, _v = gui()
    return app.exec()


if __name__ == "__main__":
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import satcom_theme as _acceso
    except ImportError:
        sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    _acceso.exigir_clave_o_salir("Reprocesador Simphony")
    sys.exit(main())
