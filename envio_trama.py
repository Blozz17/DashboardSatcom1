#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
envio_trama.py 1.0 (07/12/2026) - «Buscar en EnvioTrama» (Centro de herramientas SatcomLa).

Pedido de Julian (07/12, caso HRI Ecuador, facturas 54577-54579): en los hoteles que usan el servicio Windows
Satcom.EnvioTrama (FLIP / Opera V5 -> mySatcom en la nube), buscar el IdComprobante de una factura escribiendo el
número de factura, el nombre del huésped o el folio.

Dónde mira (todo solo lectura, nunca mueve, copia ni reenvía nada):
  1. Satcom.EnvioTrama.WinService.exe.config: SOLO las llaves de LLAVES_PERMITIDAS (carpetas, país, establecimiento,
     punto, timers). Las claves del API, del proxy y la cadena de logs NUNCA se leen ni se guardan.
  2. Las carpetas de originales: pathRecibidos (FTP\\Entrada) y Procesados (al lado, o la que dice el log).
     Dentro de cada XML: NumeroDocumento, FOLIO y HUESPED (InformacionAdicional), Cliente/RazonSocial, IdExterno.
  3. logs\\logRoot*.txt (también los rotados): «TX PROCESAR», «RX PROCESAR: <archivo>; ESTADO: ...; IdComprobante N»,
     «MoverArchivoProcesados» y el XmlComprobante que el servicio escribe antes de enviar. El bloque «PARAMETROS
     CONFIGURADOS» del log trae claves: no se guarda ni se muestra ninguna línea cruda del log.

RecibidoMySatcom = mySatcom en la nube lo recibió; todavía NO es la autorización del SRI. El estado final se ve en el
portal o con «Ver estado en mySatcom» (estado_documento, solo si este equipo tiene la BD de mySatcom).

    python envio_trama.py                                   ventana
    python envio_trama.py 54577 [--carpeta C:\\MySatcom\\EnvioTrama] [--dias 7 | --todo]
"""
import argparse
import html
import os
import re
import sys
import unicodedata
from datetime import datetime, timedelta

VERSION = "1.0"

try:
    import satcom_theme as ST
except Exception:
    ST = None

# ---------------------------------------------------------------- config del servicio (sin claves)
# Solo estas llaves se leen del .config. Todo lo demás (userApi, passwordApi, proxy, userProxy, passwordProxy,
# ConLogs, apiClientUrl...) se ignora: ni siquiera se guarda en memoria.
LLAVES_PERMITIDAS = ("pathRecibidos", "pathTrabajo", "pathAutorizados", "patronBusqueda", "canalEnvio", "procesaOnline",
                     "pais", "establecimiento", "punto", "cliente", "hostname", "sistemaOrigen", "versionOrigen",
                     "timerProceso", "timerConsulta", "timerReproceso")
RAICES = (r"C:\MySatcom\EnvioTrama", r"C:\MySatcom\EnvioTramas", r"C:\MySatcom\Servicios\EnvioTrama",
          r"C:\MySatcom\Servicios\EnvioTramas", r"C:\MySatcom\Servicios\Satcom.EnvioTrama")
BASE_MYSATCOM = r"C:\MySatcom"
PATRON_CONFIG = re.compile(r"envio\s*tramas?.*\.exe\.config$", re.I)
PATRON_LOG = re.compile(r"^logroot", re.I)
TOPE_ARCHIVOS = 20000            # por carpeta, los más nuevos
TOPE_XML = 2 * 1024 * 1024       # un XML más grande no es una trama
TOPE_LOG = 64 * 1024 * 1024      # de un log enorme se lee solo el final


def es_config(nombre):
    return bool(PATRON_CONFIG.search(os.path.basename(nombre or "")))


def buscar_config(raices=RAICES, base=BASE_MYSATCOM):
    """Ruta del Satcom.EnvioTrama.WinService.exe.config, o None. Mira las raíces conocidas y, si no, las carpetas
    de C:\\MySatcom que digan EnvioTrama (un nivel)."""
    candidatas = list(raices)
    if base and os.path.isdir(base):
        try:
            candidatas += [e.path for e in os.scandir(base) if e.is_dir() and re.search(r"envio\s*trama", e.name, re.I)]
        except OSError:
            pass
    for c in candidatas:
        r = config_en(c)
        if r:
            return r
    return None


def config_en(carpeta):
    """El .config de EnvioTrama dentro de la carpeta (o la carpeta misma si es el archivo)."""
    if not carpeta:
        return None
    if os.path.isfile(carpeta):
        return carpeta if es_config(carpeta) else None
    if not os.path.isdir(carpeta):
        return None
    try:
        for e in sorted(os.scandir(carpeta), key=lambda x: x.name.lower()):
            if e.is_file() and es_config(e.name):
                return e.path
    except OSError:
        pass
    return None


def leer_texto(ruta, tope=None, desde_el_final=False):
    """Lee en modo compartido (Python abre sin bloquear al servicio que escribe). UTF-8 y si no, cp1252."""
    with open(ruta, "rb") as f:
        if tope:
            f.seek(0, os.SEEK_END)
            tam = f.tell()
            if tam > tope:
                f.seek(tam - tope if desde_el_final else 0)
            else:
                f.seek(0)
            datos = f.read(tope)
        else:
            datos = f.read()
    if datos.startswith(b"\xef\xbb\xbf"):
        datos = datos[3:]
    elif datos[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return datos.decode("utf-16", errors="replace")
    try:
        return datos.decode("utf-8")
    except UnicodeDecodeError:
        return datos.decode("cp1252", errors="replace")


def leer_config(ruta):
    """dict solo con LLAVES_PERMITIDAS. Nunca devuelve (ni guarda) usuarios, claves, proxy ni cadenas de conexión."""
    texto = leer_texto(ruta, tope=1024 * 1024)
    permitidas = {k.lower(): k for k in LLAVES_PERMITIDAS}
    cfg = {}
    for m in re.finditer(r"<add\b([^>]*?)/?>", texto, re.I):
        atrib = m.group(1)
        k = re.search(r"\bkey\s*=\s*\"([^\"]*)\"", atrib, re.I)
        if not k or k.group(1).strip().lower() not in permitidas:
            continue                                   # el resto (claves incluidas) ni se mira
        v = re.search(r"\bvalue\s*=\s*\"([^\"]*)\"", atrib, re.I)
        cfg.setdefault(permitidas[k.group(1).strip().lower()], html.unescape(v.group(1)).strip() if v else "")
    return cfg


def _num(x, defecto=0.0):
    try:
        return float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return defecto


def _ruta_local(r):
    """Ruta del config tal cual (C:\\...); en pruebas fuera de Windows también acepta rutas con /."""
    return str(r or "").strip().strip('"').rstrip("\\/") or ""


def fuentes(carpeta=None, config=None):
    """Dónde buscar. carpeta = la del servicio, una carpeta con copias (logs y XML) o vacío (detectar).
    Devuelve dict(config, cfg, carpetas=[(nombre, ruta)], logs=[rutas], avisos=[...])."""
    avisos = []
    cfg_ruta = config or (config_en(carpeta) if carpeta else None)
    if not cfg_ruta and carpeta and os.path.isdir(carpeta):
        cfg_ruta = config_en(os.path.dirname(os.path.abspath(carpeta)))      # eligió la carpeta logs
    if not cfg_ruta and not carpeta:
        cfg_ruta = buscar_config()
    cfg = {}
    if cfg_ruta:
        try:
            cfg = leer_config(cfg_ruta)
        except OSError as e:
            avisos.append("No pude leer el config del servicio (%s)." % e.__class__.__name__)
    carpetas = []

    def sumar(nombre, ruta):
        ruta = _ruta_local(ruta)
        if ruta and os.path.isdir(ruta) and os.path.normcase(os.path.abspath(ruta)) not in \
                [os.path.normcase(os.path.abspath(r)) for _n, r in carpetas]:
            carpetas.append((nombre, ruta))

    entrada = _ruta_local(cfg.get("pathRecibidos"))
    if entrada:
        sumar("Entrada", entrada)
        if not os.path.isdir(entrada):
            avisos.append("La carpeta de entrada del config (pathRecibidos) no existe en este equipo.")
        padre = os.path.dirname(entrada)
        if padre and os.path.isdir(padre):
            try:
                for e in sorted(os.scandir(padre), key=lambda x: x.name.lower()):
                    if e.is_dir() and re.fullmatch(r"(?i)procesados?|errore?s?|rechazados?", e.name):
                        sumar(e.name[:1].upper() + e.name[1:].lower(), e.path)
            except OSError:
                pass
    logs_dir = []
    for base in ([os.path.dirname(cfg_ruta)] if cfg_ruta else []) + ([carpeta] if carpeta and os.path.isdir(carpeta) else []):
        logs_dir += [os.path.join(base, "logs"), os.path.join(base, "Logs"), base]
    logs, vistos = [], set()
    for d in logs_dir:
        if not os.path.isdir(d):
            continue
        try:
            for e in os.scandir(d):
                k = os.path.normcase(os.path.abspath(e.path))
                if e.is_file() and PATRON_LOG.match(e.name) and k not in vistos:
                    vistos.add(k)
                    logs.append(e.path)
        except OSError:
            pass
    logs.sort(key=lambda r: _mtime(r), reverse=True)
    if carpeta and os.path.isdir(carpeta) and not carpetas:   # carpeta con copias de los XML
        sumar("Carpeta elegida", carpeta)
        for sub in ("Entrada", "Procesados"):
            sumar(sub, os.path.join(carpeta, sub))
    if not cfg_ruta:
        avisos.append("No encontré el config de EnvioTrama (Satcom.EnvioTrama.WinService.exe.config) en este equipo.")
    if not logs:
        avisos.append("No encontré logs de EnvioTrama (logs\\logRoot*.txt).")
    return dict(config=cfg_ruta, cfg=cfg, carpetas=carpetas, logs=logs, avisos=avisos)


def _mtime(r):
    try:
        return os.path.getmtime(r)
    except OSError:
        return 0


# ---------------------------------------------------------------- datos de una trama <Requerimiento>
def _tag(xml, nombre, dentro=None):
    s = xml
    if dentro:
        b = re.search(r"<%s\b[^>]*>(.*?)</%s>" % (dentro, dentro), xml, re.S)
        if not b:
            return ""
        s = b.group(1)
    m = re.search(r"<%s>(.*?)</%s>" % (nombre, nombre), s, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def campos_adicionales(xml):
    """InformacionAdicional -> {DESCRIPCION: valor} (FOLIO, HUESPED, ROOM, RESERVA...)."""
    out = {}
    b = re.search(r"<InformacionAdicional\b[^>]*>(.*?)</InformacionAdicional>", xml, re.S)
    for m in re.finditer(r"<Campo\b[^>]*>(.*?)</Campo>", b.group(1) if b else "", re.S):
        d = _tag(m.group(1), "Descripcion").upper()
        if d and d not in out:
            out[d] = _tag(m.group(1), "Valor")
    return out


def datos_trama(xml):
    """Lo que sirve para buscar, de un XML <Requerimiento> (archivo o XmlComprobante del log)."""
    if not xml or "<NumeroDocumento" not in xml:
        return {}
    ad = campos_adicionales(xml)
    return dict(numero=_tag(xml, "NumeroDocumento"), fecha=_tag(xml, "FechaEmision"),
                establecimiento=_tag(xml, "Establecimiento"), punto=_tag(xml, "Punto"),
                folio=ad.get("FOLIO", ""), huesped=re.sub(r"\s+", " ", ad.get("HUESPED", "")).strip(),
                razon_social=re.sub(r"\s+", " ", _tag(xml, "RazonSocial", "Cliente")).strip(),
                identificacion=_tag(xml, "NumeroIdentificacion", "Cliente"),
                id_externo=_tag(xml, "IdExterno"),
                total=_tag(xml, "TotalComprobante") or _tag(xml, "TotalConImpuestos"))


def clave_archivo(nombre):
    """El mismo archivo como lo escribe el log ('...]..xml') y como queda en disco ('...].xml')."""
    n = os.path.basename(str(nombre or "").strip().replace("\\", "/")).lower()
    return re.sub(r"\.+(xml|txt|json)$", r".\1", n)


# ---------------------------------------------------------------- log del servicio
RE_LINEA = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})[,.]?\d*\s+\[([^\]]*)\]\s+(\w+)\s+.*?\s-\s(.*)$")
RE_RX = re.compile(r"RX PROCESAR:\s*(.+?);\s*ESTADO:\s*([^;]*);?\s*(?:IdComprobante\s*:?\s*(\d*))?", re.I)
RE_TX = re.compile(r"TX PROCESAR:\s*(.+?)\s*$", re.I)
RE_MOVER = re.compile(r"MoverArchivoProcesados:\s*(.+?)\.\s*Hacia:\s*(.+?)\.\s*IdComprobante\s*:?\s*(\d*)", re.I)
RE_SEC = re.compile(r"Secuencia Documento XML:\s*(\S+)", re.I)


def _dt(s):
    try:
        return datetime.strptime(s.replace("T", " ")[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def parsear_log(texto, nombre_log=""):
    """dict(envios={clave_archivo: [envío...]}, reinicios=[datetime], procesados=[rutas destino]).
    Un envío: archivo, enviado, respuesta, estado, detalle, id_comprobante, destino, datos (del XmlComprobante), log.
    No guarda ninguna línea cruda (el log trae claves en «PARAMETROS CONFIGURADOS»)."""
    envios, reinicios, destinos = {}, [], []
    pend = {}                      # hilo -> datos del XmlComprobante + secuencia, hasta su «TX PROCESAR»
    ultimo = None                  # por si el TX sale en otro hilo
    xml, xml_hilo = None, None

    def cerrar_xml():
        nonlocal xml, ultimo
        if xml is not None:
            d = datos_trama("\n".join(xml))
            if d:
                pend.setdefault(xml_hilo, {}).update(datos=d)
                ultimo = pend[xml_hilo]
            xml = None

    for linea in texto.splitlines():
        m = RE_LINEA.match(linea)
        if not m:
            if xml is not None:
                xml.append(linea)
                if "</Requerimiento>" in linea:
                    cerrar_xml()
            continue
        cerrar_xml()
        cuando, hilo, msg = _dt(m.group(1)), m.group(2), m.group(4)
        if msg.startswith("XmlComprobante:"):
            xml, xml_hilo = [msg[len("XmlComprobante:"):]], hilo
            if "</Requerimiento>" in msg:
                cerrar_xml()
            continue
        if "Carga de Informaci" in msg and "Config" in msg:
            reinicios.append(cuando)
            continue
        s = RE_SEC.search(msg)
        if s:
            pend.setdefault(hilo, {})["secuencia"] = s.group(1)
            ultimo = pend[hilo]
            continue
        t = RE_TX.search(msg)
        if t:
            p = pend.pop(hilo, None) or ultimo or {}
            ultimo = None
            e = dict(archivo=os.path.basename(t.group(1).strip()), enviado=cuando, respuesta=None, estado="", detalle="",
                     id_comprobante="", destino="", datos=dict(p.get("datos") or {}), log=nombre_log)
            if p.get("secuencia") and not e["datos"].get("numero"):
                e["datos"]["numero"] = p["secuencia"]
            envios.setdefault(clave_archivo(e["archivo"]), []).append(e)
            continue
        r = RE_RX.search(msg)
        if r:
            k = clave_archivo(r.group(1))
            lista = envios.setdefault(k, [])
            e = next((x for x in reversed(lista) if x["respuesta"] is None), None)
            if e is None:
                e = dict(archivo=os.path.basename(r.group(1).strip()), enviado=None, respuesta=None, estado="",
                         detalle="", id_comprobante="", destino="", datos={}, log=nombre_log)
                lista.append(e)
            est = r.group(2).strip()
            estado, _sep, detalle = est.partition(" - ")
            e.update(respuesta=cuando, estado=estado.strip(" -"), detalle=detalle.strip(" -"),
                     id_comprobante=(r.group(3) or "").strip())
            continue
        mv = RE_MOVER.search(msg)
        if mv:
            k = clave_archivo(mv.group(1))
            destino = mv.group(2).strip()
            destinos.append(destino)
            for e in reversed(envios.get(k, [])):
                e["destino"] = destino
                if not e["id_comprobante"] and mv.group(3):
                    e["id_comprobante"] = mv.group(3)
                break
    cerrar_xml()
    return dict(envios=envios, reinicios=[r for r in reinicios if r], destinos=destinos)


def leer_logs(rutas, desde=None):
    """Junta los logs (del más viejo al más nuevo). desde = datetime: salta los logs que no cambian desde antes."""
    total = dict(envios={}, reinicios=[], destinos=[], leidos=[])
    for r in sorted(rutas, key=_mtime):
        if desde and datetime.fromtimestamp(_mtime(r)) < desde:
            continue
        try:
            p = parsear_log(leer_texto(r, tope=TOPE_LOG, desde_el_final=True), os.path.basename(r))
        except OSError:
            continue
        total["leidos"].append(os.path.basename(r))
        for k, lista in p["envios"].items():
            total["envios"].setdefault(k, []).extend(lista)
        total["reinicios"] += p["reinicios"]
        total["destinos"] += p["destinos"]
    return total


# ---------------------------------------------------------------- índice: archivos + log
def archivos_de(carpeta, desde=None, tope=TOPE_ARCHIVOS):
    out = []
    try:
        for e in os.scandir(carpeta):
            if not e.is_file() or not e.name.lower().endswith((".xml", ".txt", ".json")):
                continue
            try:
                m = e.stat().st_mtime
            except OSError:
                continue
            if desde and datetime.fromtimestamp(m) < desde:
                continue
            out.append((m, e.path))
    except OSError:
        return []
    out.sort(reverse=True)
    return out[:tope]


def indice(fuente, dias=7, ahora=None, cancelado=None):
    """Lista de registros (uno por archivo / envío) de las carpetas y los logs. dias=None = todo."""
    ahora = ahora or datetime.now()
    desde = ahora - timedelta(days=dias) if dias else None
    log = leer_logs(fuente.get("logs") or [], desde)
    carpetas = list(fuente.get("carpetas") or [])
    for d in log["destinos"]:                          # la carpeta de procesados que dice el log
        d = _ruta_local(d)
        if d and os.path.isdir(d) and os.path.normcase(os.path.abspath(d)) not in \
                [os.path.normcase(os.path.abspath(r)) for _n, r in carpetas]:
            carpetas.append(("Procesados", d))
    regs, por_clave = [], {}
    for nombre, carpeta in carpetas:
        for m, ruta in archivos_de(carpeta, desde):
            if cancelado and cancelado():
                break
            datos = {}
            if ruta.lower().endswith(".xml"):
                try:
                    if os.path.getsize(ruta) <= TOPE_XML:
                        datos = datos_trama(leer_texto(ruta))
                except OSError:
                    pass
            k = clave_archivo(ruta)
            r = dict(archivo=os.path.basename(ruta), ruta=ruta, carpeta=nombre, modificado=datetime.fromtimestamp(m),
                     datos=datos, envios=list(log["envios"].get(k, [])))
            regs.append(r)
            por_clave.setdefault(k, r)
    for k, lista in log["envios"].items():             # enviados que ya no están en las carpetas revisadas
        if k in por_clave or not lista:
            continue
        regs.append(dict(archivo=lista[-1]["archivo"], ruta="", carpeta="Solo en el log", modificado=None,
                         datos={}, envios=list(lista)))
    cfg = fuente.get("cfg") or {}
    for r in regs:
        ult = r["envios"][-1] if r["envios"] else None
        datos = dict((ult or {}).get("datos") or {})
        datos.update({k: v for k, v in r["datos"].items() if v})      # el archivo manda sobre el log
        r["datos"] = datos
        r["ultimo"] = ult
        r["veredicto"], r["tono"] = veredicto(r, cfg, ahora)
    regs.sort(key=lambda r: (r.get("ultimo") or {}).get("enviado") or r.get("modificado") or datetime.min, reverse=True)
    return dict(registros=regs, reinicios=sorted(log["reinicios"]), logs_leidos=log["leidos"],
                carpetas=carpetas, desde=desde)


# ---------------------------------------------------------------- qué quiere decir
def veredicto(r, cfg, ahora):
    """(texto, tono ok/warn/bad) de un registro."""
    e = r.get("ultimo")
    veces = len(r.get("envios") or [])
    extra = " Se envió %d veces." % veces if veces > 1 else ""
    if e and e.get("respuesta"):
        est = e.get("estado") or ""
        idc = e.get("id_comprobante") or ""
        bajo = est.lower()
        if re.search(r"no\s*autoriz|rechaz|error|devuel|duplic|fall", bajo):
            return ("mySatcom respondió «%s»%s. Revisa el motivo con «¿Qué hago con este rechazo?» antes de "
                    "reenviar.%s" % (est, (": " + e["detalle"]) if e.get("detalle") else "", extra)), "bad"
        if "autoriz" in bajo:
            return "Autorizado según el log (IdComprobante %s).%s" % (idc or "sin número", extra), "ok"
        if "recib" in bajo:
            return ("mySatcom lo recibió (IdComprobante %s). Todavía no es la autorización del SRI: mira el estado "
                    "final con «Ver estado en mySatcom» o en el portal.%s" % (idc or "sin número", extra)), "warn"
        return "mySatcom respondió «%s» (IdComprobante %s).%s" % (est or "sin estado", idc or "sin número", extra), "warn"
    if e and e.get("enviado"):
        return ("Se envió a las %s pero el log no trae la respuesta: revisa la conexión al API de mySatcom y que el "
                "servicio siga iniciado." % e["enviado"].strftime("%d/%m %H:%M")), "bad"
    if r.get("carpeta") == "Entrada":
        ciclo = max(_num(cfg.get("timerProceso"), 5.0), 1.0)
        mins = (ahora - r["modificado"]).total_seconds() / 60 if r.get("modificado") else 0
        if mins > max(2 * ciclo, 15):
            return ("Lleva %d min en Entrada y el servicio no la ha tomado: revisa que Satcom.EnvioTrama esté Iniciado "
                    "y el log de hoy." % mins), "bad"
        return "En Entrada: el servicio la toma en el próximo ciclo (cada %g min)." % ciclo, "warn"
    if r.get("carpeta") in ("Error", "Errores", "Rechazados", "Rechazado"):
        return "Está en la carpeta %s: el servicio no la pudo enviar. Revisa el XML con el Doctor de tramas." % r["carpeta"], "bad"
    return ("Ya salió de Entrada, pero los logs revisados no traen su envío (log rotado o fuera de los días): "
            "marca «Buscar en todo» o búscala en el portal."), "warn"


# ---------------------------------------------------------------- búsqueda
def sin_tildes(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip().lower()


def terminos(texto):
    """Varias búsquedas: una por línea, coma o punto y coma; una línea solo de números separa también por espacios."""
    out = []
    for parte in re.split(r"[\r\n,;]+", str(texto or "")):
        parte = parte.strip()
        if not parte:
            continue
        toks = parte.split()
        if len(toks) > 1 and all(re.search(r"\d", t) and not re.search(r"[a-zA-ZÀ-ÿ]{3,}", t) for t in toks):
            out += toks
        else:
            out.append(parte)
    vistos, unicos = set(), []
    for t in out:
        if t.lower() not in vistos:
            vistos.add(t.lower())
            unicos.append(t)
    return unicos


def _entero(s):
    d = re.sub(r"\D", "", str(s or ""))
    return int(d) if d else None


def como_coincide(termino, r):
    """'' si no coincide; si no, cómo: factura, folio, IdComprobante, IdExterno, huésped, cliente, archivo."""
    t = str(termino or "").strip()
    if not t:
        return ""
    d = r.get("datos") or {}
    ids = {(e.get("id_comprobante") or "") for e in r.get("envios") or []} - {""}
    if re.fullmatch(r"[A-Za-z]{0,4}[\d\-\s]+", t) and re.search(r"\d", t):
        solo = re.sub(r"\D", "", t)
        if solo in ids:
            return "IdComprobante"
        ultimo = t.replace(" ", "").split("-")[-1]
        n = _entero(ultimo)
        if n is not None and _entero(d.get("numero")) == n and (
                "-" not in t or _serie_ok(t, d)):
            return "factura"
        if n is not None and _entero(d.get("folio")) == n:
            return "folio"
        if solo and solo == re.sub(r"\D", "", d.get("id_externo") or ""):
            return "IdExterno"
        if len(solo) >= 5 and solo in re.sub(r"\D", " ", r.get("archivo") or "").split():
            return "archivo"
        return ""
    q = sin_tildes(t)
    palabras = q.split()
    for campo, nombre in (("huesped", "huésped"), ("razon_social", "cliente")):
        v = sin_tildes(d.get(campo))
        if v and all(p in v for p in palabras):
            return nombre
    if len(q) >= 5 and q in (r.get("archivo") or "").lower():
        return "archivo"
    return ""


def _serie_ok(t, d):
    """'001-011-000054577': si trae establecimiento y punto, que coincidan."""
    partes = [p for p in t.replace(" ", "").split("-") if p]
    if len(partes) < 3:
        return True
    return _entero(partes[-3]) == _entero(d.get("establecimiento")) and _entero(partes[-2]) == _entero(d.get("punto"))


def buscar(registros, texto):
    """[(término, [(registro, cómo), ...]), ...] en el orden en que se escribieron."""
    out = []
    for t in terminos(texto):
        hall = []
        for r in registros:
            c = como_coincide(t, r)
            if c:
                hall.append((r, c))
        out.append((t, hall))
    return out


# ---------------------------------------------------------------- textos
def _h(x):
    return x.strftime("%d/%m %H:%M") if isinstance(x, datetime) else ""


def fila(r, como=""):
    d, e = r.get("datos") or {}, r.get("ultimo") or {}
    serie = "-".join(x for x in (d.get("establecimiento"), d.get("punto")) if x)
    num = d.get("numero") or ""
    if serie and num.isdigit() and len(num) < 9:
        num = num.zfill(9)                             # como lo muestra el SRI: 001-011-000054577
    return dict(factura=(serie + "-" if serie else "") + num, folio=d.get("folio") or "",
                huesped=d.get("huesped") or d.get("razon_social") or "", emitida=d.get("fecha") or "",
                carpeta=r.get("carpeta") or "", enviada=_h(e.get("enviado") or e.get("respuesta")),
                estado=e.get("estado") or "", id_comprobante=e.get("id_comprobante") or "",
                archivo=r.get("archivo") or "", como=como, veredicto=r.get("veredicto") or "", tono=r.get("tono") or "")


def no_encontrado(termino, dias):
    if dias:
        return ("%s: no está en Entrada, Procesados ni en los logs de EnvioTrama de los últimos %d días. Si es más "
                "vieja, marca «Buscar en todo»; si no, FLIP nunca la generó: revísala en Opera (Buscar folio)."
                % (termino, dias))
    return ("%s: no está en Entrada, Procesados ni en ningún log de EnvioTrama de este equipo: FLIP nunca la generó "
            "o el archivo ya no existe. Revísala en Opera (Buscar folio) o en el portal." % termino)


def texto_resultados(resultados, dias=7):
    """Texto plano para copiar al ticket (sin rutas completas ni datos del config)."""
    lineas = []
    for t, hall in resultados:
        if not hall:
            lineas.append(no_encontrado(t, dias))
            continue
        for r, como in hall:
            f = fila(r, como)
            lineas.append("Factura %s · folio %s · %s · %s · enviada %s · %s · IdComprobante %s" % (
                f["factura"] or "?", f["folio"] or "-", f["huesped"] or "-", f["carpeta"], f["enviada"] or "-",
                f["estado"] or "sin respuesta", f["id_comprobante"] or "-"))
            lineas.append("   " + f["veredicto"])
    return "\n".join(lineas) + ("\n" if lineas else "")


def resumen_fuente(fuente, ind=None):
    cfg = fuente.get("cfg") or {}
    partes = []
    if cfg:
        partes.append("Servicio EnvioTrama%s · %s %s-%s" % ((" de " + cfg["cliente"]) if cfg.get("cliente") else "",
                                                            cfg.get("pais", ""), cfg.get("establecimiento", ""),
                                                            cfg.get("punto", "")))
        if cfg.get("timerProceso"):
            partes.append("envía cada %s min" % cfg["timerProceso"])
    if ind:
        partes.append("%d archivo(s)/envío(s) revisados, %d log(s)" % (len(ind["registros"]), len(ind["logs_leidos"])))
        if ind["reinicios"]:
            partes.append("último reinicio del servicio: %s" % _h(ind["reinicios"][-1]))
    return " · ".join(p for p in partes if p.strip(" ·-"))


def alerta_cola(resultados):
    """Varias facturas en RecibidoMySatcom a la vez = sospechar primero de la cola de Satcom (caso HRI 07/12)."""
    n = sum(1 for _t, hall in resultados for r, _c in hall
            if "recib" in ((r.get("ultimo") or {}).get("estado") or "").lower())
    if n >= 2:
        return ("%d facturas siguen en RecibidoMySatcom: si en el portal tampoco avanzan, sospecha primero de la cola "
                "de Satcom (mySatcom en la nube), no del servicio del hotel. No las vuelvas a copiar a Entrada: se "
                "duplican." % n)
    return ""


# ---------------------------------------------------------------- ventana
def gui(ejecutar=True, carpeta=None, buscar_al_abrir=""):
    from PySide6.QtCore import Qt, QThread, Signal
    from PySide6.QtGui import QBrush, QColor
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QHBoxLayout, QHeaderView,
                                   QLabel, QLineEdit, QMainWindow, QPushButton, QSpinBox, QTableWidget,
                                   QTableWidgetItem, QVBoxLayout, QWidget)
    try:
        import avisos_ui as AV
    except ImportError:
        AV = None

    T = getattr(ST, "TEMA", None) or {}
    COLOR_TONO = {"ok": T.get("ok", "#3F9E3F"), "warn": T.get("warn", "#C98A00"), "bad": T.get("bad", "#C0392B")}
    COLUMNAS = (("factura", "Factura"), ("folio", "Folio"), ("huesped", "Huésped / cliente"), ("emitida", "Emitida"),
                ("carpeta", "Dónde está"), ("enviada", "Enviada"), ("estado", "ESTADO"),
                ("id_comprobante", "IdComprobante"), ("como", "Coincide por"), ("archivo", "Archivo"))

    def boton(texto, tipo="secundario", fn=None):
        b = QPushButton(texto, objectName=tipo)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        if fn:
            b.clicked.connect(lambda _=False: fn())
        return b

    def etiqueta(texto, nombre=""):
        l = QLabel(texto, objectName=nombre) if nombre else QLabel(texto)
        l.setWordWrap(True)
        l.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return l

    def aviso(l, texto, tono):
        if AV:
            AV.aplicar(l, texto, tono)
        else:
            l.setText(texto)
            l.setVisible(bool(texto))

    class Trabajo(QThread):
        listo = Signal(object, object, object)

        def __init__(self, fuente, dias, texto):
            super().__init__()
            self.fuente, self.dias, self.texto, self.parar = fuente, dias, texto, False

        def run(self):
            try:
                ind = indice(self.fuente, self.dias, cancelado=lambda: self.parar)
                self.listo.emit(ind, buscar(ind["registros"], self.texto), None)
            except Exception as e:                      # nunca se cae la ventana
                self.listo.emit(None, None, "%s: %s" % (e.__class__.__name__, str(e)[:200]))

    class Estado(QThread):
        listo = Signal(str, str)

        def __init__(self, valor):
            super().__init__()
            self.valor = valor

        def run(self):
            try:
                import estado_documento as ED
                try:
                    c = ED.consultor_de_config()
                except Exception:
                    self.listo.emit("Este equipo no tiene conexión a la BD de mySatcom (es normal en el servidor del "
                                    "hotel con EnvioTrama): busca el IdComprobante %s en el portal de mySatcom."
                                    % self.valor, "warn")
                    return
                r = ED.consultar_estado(c, self.valor)
                self.listo.emit(r["veredicto"], r.get("tono") or "warn")
            except Exception as e:
                self.listo.emit("No pude consultar el estado (%s)." % e.__class__.__name__, "warn")

    class Ventana(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Buscar en EnvioTrama  v%s" % VERSION)
            self.setMinimumSize(980, 640)
            self.carpeta = carpeta
            self.fuente = fuentes(carpeta)
            self.filas, self.resultados, self.trabajo, self.est = [], [], None, None
            raiz = QWidget(objectName="raiz")
            self.setCentralWidget(raiz)
            col = QVBoxLayout(raiz)
            col.setContentsMargins(26, 18, 26, 14)
            col.setSpacing(10)
            col.addWidget(QLabel("Buscar en EnvioTrama", objectName="titulo"))
            col.addWidget(etiqueta("Escribe el número de factura, el nombre del huésped o el folio (varios: uno por "
                                   "línea o separados por coma). Busca en las carpetas de originales y en los logs del "
                                   "servicio y te da el IdComprobante. Solo lee: no mueve ni reenvía nada.", "suave"))
            fila_b = QHBoxLayout()
            self.entrada = QLineEdit()
            self.entrada.setPlaceholderText("Ej.: 54577   ·   001-011-000054577   ·   14228   ·   Zoltan Galicz")
            self.entrada.setMinimumHeight(36)
            self.entrada.returnPressed.connect(self.buscar)
            fila_b.addWidget(self.entrada, 1)
            self.b_buscar = boton("Buscar", "primario", self.buscar)
            fila_b.addWidget(self.b_buscar)
            col.addLayout(fila_b)
            fila_o = QHBoxLayout()
            fila_o.addWidget(QLabel("Últimos"))
            self.s_dias = QSpinBox()
            self.s_dias.setRange(1, 365)
            self.s_dias.setValue(7)
            self.s_dias.setSuffix(" días")
            self.s_dias.setMinimumHeight(32)
            self.s_dias.setStyleSheet("QSpinBox { background: %s; color: %s; border: 1px solid %s; border-radius: 8px; "
                                      "padding: 2px 8px; } QSpinBox:disabled { color: %s; }" % (
                                          T.get("surface2", "#F6F8FC"), T.get("ink", "#141B28"),
                                          T.get("line_fuerte", "#B7C3D6"), T.get("line_fuerte", "#B7C3D6")))
            fila_o.addWidget(self.s_dias)
            self.k_todo = QCheckBox("Buscar en todo (más lento)")
            self.k_todo.toggled.connect(lambda si: self.s_dias.setEnabled(not si))
            fila_o.addWidget(self.k_todo)
            fila_o.addStretch(1)
            fila_o.addWidget(boton("Elegir carpeta de EnvioTrama…", fn=self.elegir))
            col.addLayout(fila_o)
            self.l_fuente = etiqueta("", "suave")
            col.addWidget(self.l_fuente)
            self.l_aviso = QLabel()
            self.l_aviso.setWordWrap(True)
            self.l_aviso.setVisible(False)
            col.addWidget(self.l_aviso)
            self.tabla = QTableWidget(0, len(COLUMNAS))
            self.tabla.setHorizontalHeaderLabels([n for _k, n in COLUMNAS])
            self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.tabla.verticalHeader().setVisible(False)
            self.tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            self.tabla.horizontalHeader().setStretchLastSection(True)
            self.tabla.itemSelectionChanged.connect(self.seleccion)
            col.addWidget(self.tabla, 1)
            self.l_veredicto = QLabel()
            self.l_veredicto.setWordWrap(True)
            self.l_veredicto.setVisible(False)
            col.addWidget(self.l_veredicto)
            fila_a = QHBoxLayout()
            self.b_id = boton("Copiar IdComprobante", fn=self.copiar_id)
            self.b_estado = boton("Ver estado en mySatcom", fn=self.ver_estado)
            self.b_carpeta = boton("Abrir su carpeta", fn=self.abrir_carpeta)
            self.b_todo = boton("Copiar resultados", fn=self.copiar_todo)
            for b in (self.b_id, self.b_estado, self.b_carpeta, self.b_todo):
                b.setEnabled(False)
                fila_a.addWidget(b)
            fila_a.addStretch(1)
            col.addLayout(fila_a)
            self.estado = etiqueta("", "suave")
            col.addWidget(self.estado)
            pie = QLabel("Powered by: Julian Arroyave", objectName="suave")
            pie.setAlignment(Qt.AlignmentFlag.AlignRight)
            col.addWidget(pie)
            if ST:
                try:
                    self.setStyleSheet(ST.hoja())
                except Exception:
                    pass
            self.pintar_fuente()
            if buscar_al_abrir:
                self.entrada.setText(buscar_al_abrir)
                self.buscar()

        def pintar_fuente(self, ind=None):
            f = self.fuente
            txt = resumen_fuente(f, ind)
            if f.get("carpetas"):
                txt += ("\n" if txt else "") + "Carpetas: " + ", ".join(n for n, _r in f["carpetas"])
            if f.get("logs"):
                txt += (" · " if txt else "") + "%d log(s) de EnvioTrama" % len(f["logs"])
            self.l_fuente.setText(txt or "")
            aviso(self.l_aviso, " ".join(f.get("avisos") or []), "warn")

        def elegir(self):
            d = QFileDialog.getExistingDirectory(self, "Carpeta del servicio EnvioTrama (o una con copias de los logs "
                                                       "y XML)", self.carpeta or BASE_MYSATCOM)
            if d:
                self.carpeta = d
                self.fuente = fuentes(d)
                self.pintar_fuente()

        def buscar(self):
            texto = self.entrada.text().strip()
            if not texto or (self.trabajo and self.trabajo.isRunning()):
                return
            if not self.fuente.get("carpetas") and not self.fuente.get("logs"):
                aviso(self.l_aviso, "No hay dónde buscar: este equipo no tiene EnvioTrama. Usa «Elegir carpeta de "
                                    "EnvioTrama…».", "bad")
                return
            self.dias = None if self.k_todo.isChecked() else self.s_dias.value()
            self.b_buscar.setEnabled(False)
            self.estado.setText("Buscando…")
            self.trabajo = Trabajo(self.fuente, self.dias, texto)
            self.trabajo.listo.connect(self.mostrar)
            self.trabajo.start()

        def mostrar(self, ind, resultados, error):
            self.b_buscar.setEnabled(True)
            if error:
                self.estado.setText("")
                aviso(self.l_aviso, "No pude terminar la búsqueda: %s" % error, "bad")
                return
            self.resultados = resultados
            self.pintar_fuente(ind)
            self.filas = []
            for t, hall in resultados:
                if not hall:
                    self.filas.append(dict(fila(dict(carpeta="No está"), ""), factura=t,
                                           veredicto=no_encontrado(t, self.dias), tono="warn"))
                for r, como in hall:
                    f = fila(r, como)
                    f["_ruta"] = r.get("ruta") or ""
                    self.filas.append(f)
            self.tabla.setRowCount(len(self.filas))
            for i, f in enumerate(self.filas):
                for j, (k, _n) in enumerate(COLUMNAS):
                    it = QTableWidgetItem(str(f.get(k) or ""))
                    if (k == "estado" or (k == "carpeta" and not f.get("estado"))) and f.get("tono") in COLOR_TONO:   # texto de color (el fondo lo pisa el tema)
                        it.setForeground(QBrush(QColor(COLOR_TONO[f["tono"]])))
                        fu = it.font()
                        fu.setBold(True)
                        it.setFont(fu)
                    self.tabla.setItem(i, j, it)
            self.tabla.resizeColumnsToContents()
            n = sum(len(h) for _t, h in resultados)
            self.estado.setText("%d resultado(s) para %d búsqueda(s)." % (n, len(resultados)))
            cola = alerta_cola(resultados)
            aviso(self.l_aviso, cola or " ".join(self.fuente.get("avisos") or []), "warn")
            self.b_todo.setEnabled(bool(resultados))
            if self.filas:
                self.tabla.selectRow(0)

        def actual(self):
            i = self.tabla.currentRow()
            return self.filas[i] if 0 <= i < len(self.filas) else None

        def seleccion(self):
            f = self.actual()
            aviso(self.l_veredicto, (f or {}).get("veredicto") or "", (f or {}).get("tono") or "")
            self.b_id.setEnabled(bool(f and f.get("id_comprobante")))
            self.b_estado.setEnabled(bool(f and (f.get("id_comprobante") or f.get("factura"))))
            self.b_carpeta.setEnabled(bool(f and f.get("_ruta")))

        def copiar_id(self):
            f = self.actual()
            if f and f.get("id_comprobante"):
                QApplication.clipboard().setText(f["id_comprobante"])
                self.estado.setText("IdComprobante %s copiado." % f["id_comprobante"])

        def copiar_todo(self):
            QApplication.clipboard().setText(texto_resultados(self.resultados, self.dias))
            self.estado.setText("Resultados copiados (sin rutas ni datos del config).")

        def abrir_carpeta(self):
            f = self.actual()
            if not f or not f.get("_ruta"):
                return
            import subprocess
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(f["_ruta"])])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(f["_ruta"])])

        def ver_estado(self):
            f = self.actual()
            valor = f and (f.get("id_comprobante") or f.get("factura"))
            if not valor or (self.est and self.est.isRunning()):
                return
            self.estado.setText("Consultando el estado de %s…" % valor)
            self.est = Estado(valor)
            self.est.listo.connect(lambda t, tono: (aviso(self.l_veredicto, t, tono), self.estado.setText("")))
            self.est.start()

        def closeEvent(self, ev):
            if self.trabajo and self.trabajo.isRunning():
                self.trabajo.parar = True
                self.trabajo.wait(3000)
            super().closeEvent(ev)

    app = QApplication.instance() or QApplication(sys.argv)
    if ST:
        try:
            ST.preparar(app)
        except Exception:
            pass
    v = Ventana()
    v.showMaximized() if ejecutar else v.show()
    if ejecutar:
        app.exec()
    return app, v


def main(argv=None):
    ap = argparse.ArgumentParser(description="Buscar en EnvioTrama: IdComprobante por factura, huésped o folio "
                                             "(solo lectura).")
    ap.add_argument("buscar", nargs="*", help="factura, huésped o folio (sin esto abre la ventana)")
    ap.add_argument("--carpeta", help="carpeta del servicio EnvioTrama o una con copias de los logs y XML")
    ap.add_argument("--dias", type=int, default=7)
    ap.add_argument("--todo", action="store_true", help="sin límite de días")
    a = ap.parse_args(argv)
    if a.buscar:
        f = fuentes(a.carpeta)
        dias = None if a.todo else a.dias
        ind = indice(f, dias)
        res = buscar(ind["registros"], " ".join(a.buscar))
        for x in f["avisos"]:
            print("AVISO: " + x)
        print(resumen_fuente(f, ind))
        sys.stdout.write(texto_resultados(res, dias))
        cola = alerta_cola(res)
        if cola:
            print(cola)
        return 0
    try:
        gui(carpeta=a.carpeta)
    except ImportError:
        print("Falta la libreria de la interfaz:  pip install PySide6-Essentials")
        return 1
    return 0


def _modo_texto(argv):
    """True si se pidió una búsqueda por línea de comandos (no abre ventana) o la ayuda."""
    if "-h" in argv or "--help" in argv:
        return True
    resto, saltar = [], False
    for x in argv:
        if saltar:
            saltar = False
        elif x in ("--carpeta", "--dias"):
            saltar = True
        elif not x.startswith("-"):
            resto.append(x)
    return bool(resto)


if __name__ == "__main__":
    if not _modo_texto(sys.argv[1:]):
        try:
            import satcom_theme as _acceso
            _acceso.exigir_clave_o_salir("Buscar en EnvioTrama")
        except ImportError:
            sys.exit("Falta satcom_theme.py junto a este archivo: sin el no se puede validar el acceso.")
    sys.exit(main())
