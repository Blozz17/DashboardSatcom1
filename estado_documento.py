#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
estado_documento.py 1.0 (03/12/2026) - ¿En qué estado está este documento? (Centro de herramientas SatcomLa)

Pedido de Julian (03/12): al buscar una factura o pegar una trama en el buscador, decir el estado del comprobante:
si llegó a la plataforma y en qué quedó (autorizado, rechazado, en proceso, error) o si no está.

Solo lectura (SELECT con NOLOCK). Busca en tres lugares, el que exista en el servidor:
  1. Plataforma mySatcom  sat_comprobante.dbo.com_log_comprobante_xml (co_estatus + catálogo sc_vista_estados_documentos)
  2. Opera / FLIP         sat_logging.dbo.log_tramas_flip (id_apiclient = co_id_externo de la plataforma)
  3. Simphony             fiscalDB.dbo.TRANSACCION_FE (TF_ESTADO 0 OK, 1 error, -1 pendiente)
Si una base no existe o no hay permiso, ese lugar se salta sin error. Nada de credenciales en archivos: la conexión
sale del mySatcom.config y vive en memoria.
"""
import json
import re
from datetime import datetime

VERSION = "1.2"                                          # cambio 1.2 (04/12): sin mySatcom.config usa el appsettings del Api Integraciones (CAPS). 1.1 (03/12): id_apiclient se cruza con la fecha (HRSJ); Simphony mira TF_ESTADO_COMPROBANTE (MARINA). 1.0.1: textos de Simphony; 6 = Ingresado

# Catálogo de estados (sat_catalogo.dbo.sc_vista_estados_documentos, lab 6.5.3). Se usa si la vista no se puede leer.
ESTADOS = {0: "EstadoDocumento", 1: "NoExisteDocumento", 2: "RecibidoAut", 3: "Devuelta", 4: "Autorizado", 5: "RecibidoFTP",
           6: "ReprocesoFTP", 7: "Autorizado_Notificado", 9: "Reenvio_Notificado", 10: "Rechazado",
           11: "ErrorConsultaAutorizador", 12: "ErrorEnvioAutorizador", 13: "EnviadoContingencia", 14: "DuplicadoSatcom",
           15: "NoAutorizado", 16: "PendienteValidacionSATCOM", 17: "ErrorEstructuraXml", 18: "NullAutorizador",
           19: "Autorizado_Sin_Notificacion", 20: "EnProcesamientoAut", 21: "ANULADA", 22: "AprobadoPago", 23: "Emision_NC",
           24: "Reprocesado", 25: "ImportadoDuplicado", 26: "Importado", 27: "ImportadoError", 28: "RecibidoBridge",
           29: "RecibidoWEB", 30: "ErrorSecuencialDocumento", 31: "Registrado", 33: "RecibidoAut_Notificado",
           34: "RecibidoAut_Sin_Notificacion", 36: "ErrorEnvioAutorizador_Notificado",
           37: "ErrorEnvioAutorizador_Sin_Notificacion", 38: "EnProcesamientoAut_Notificado",
           39: "EnProcesamientoAut_Sin_Notificacion", 40: "RecibidoEnProceso", 50: "Error", 51: "ErrorConexionAutorizador",
           52: "RecibidoMySatcom", 53: "ConexionOffline", 54: "Devuelto", 55: "ConexionOffline_Sin_Notificacion",
           56: "ConexionOffline_Notificado", 57: "DuplicadoSAT", 60: "Temporal"}
AUTORIZADOS = {4, 7, 19, 21, 23, 26, 31}
RECHAZADOS = {3, 10, 15, 54, 57}                       # el ente fiscal lo devolvió
EN_CAMINO = {2, 5, 6, 13, 20, 24, 28, 29, 33, 34, 38, 39, 40, 52, 53, 55, 56, 60}
# el resto (errores de mySatcom: 0, 1, 11, 12, 16, 17, 18, 30, 50, 51...) -> error

TF = {0: "procesado", 1: "error", -1: "pendiente de envío", 2: "enviado",
      6: "ingresado: el servicio no lo toma solo"}       # 6 = Ingresado (reprocesador_simphony; lab 03/12: no avanza solo)


def tono_de(codigo):
    try:
        c = int(codigo)
    except (TypeError, ValueError):
        return "warn"
    return "ok" if c in AUTORIZADOS else "bad" if c in RECHAZADOS else "warn" if c in EN_CAMINO else "bad"


def que_es(codigo):
    """Frase corta para el estado de la plataforma."""
    try:
        c = int(codigo)
    except (TypeError, ValueError):
        return "estado desconocido"
    if c in AUTORIZADOS:
        return "autorizado"
    if c in RECHAZADOS:
        return "rechazado por el ente fiscal"
    if c in EN_CAMINO:
        return "recibido, todavía sin respuesta del ente (en proceso)"
    return "con error en mySatcom (no llegó al ente)"


# ---------------------------------------------------------------- qué buscar
def _tag(xml, nombre):
    m = re.search(r"<(?:\w+:)?%s>\s*([^<]*?)\s*</" % nombre, xml)
    return m.group(1) if m else ""


def claves_de_texto(texto):
    """De lo que se escribió o pegó: número, folio, trama XML (Requerimiento/DTO) o RX JSON de Opera.
    Devuelve dict(numero, clave, id_req, id_ext, bill, ruc, estab, punto, origen)."""
    t = str(texto or "").strip()
    k = dict(numero="", clave="", id_req="", id_ext="", bill="", ruc="", estab="", punto="", origen="numero")
    if "<" in t and ">" in t:
        k.update(origen="trama XML", numero=_tag(t, "NumeroDocumento"), clave=_tag(t, "ClaveAcceso") or _tag(t, "Cufe"),
                 id_req=_tag(t, "IdRequerimiento"), id_ext=_tag(t, "IdExterno"), ruc=_tag(t, "RucEmisor"),
                 estab=_tag(t, "Establecimiento"), punto=_tag(t, "Punto") or _tag(t, "PuntoEmision"))
        if k["clave"] and set(k["clave"]) <= {"0"}:
            k["clave"] = ""
        if k["numero"] and set(k["numero"]) <= {"0"}:
            k["numero"] = ""
        return k
    if t.startswith("{"):
        try:
            d = json.loads(t)
        except ValueError:
            d = None
        if isinstance(d, dict):
            di = d.get("DocumentInfo") or d.get("document_info") or {}
            fh = d.get("FolioHeaderInfo") or {}
            k.update(origen="RX de Opera", bill=str(di.get("BillNo") or fh.get("BillNo") or d.get("bill_no") or ""))
            return k
    k["numero"] = t
    return k


def _cola_numerica(s):
    g = re.findall(r"\d+", str(s or ""))
    return int(g[-1]) if g else None


def mismo_numero(buscado, guardado):
    """'35763' = '001-001-000035763'; 'FE100006' = '001-FE-01-FE100006'; '100006' = 'FE100006'.
    Compara exacto o el final del texto, y si el buscado termina en dígitos, el último grupo de dígitos como número."""
    b, g = str(buscado or "").strip().upper(), str(guardado or "").strip().upper()
    if not b or not g:
        return False
    if b == g or g.endswith("-" + b):
        return True
    nb, ng = _cola_numerica(b), _cola_numerica(g)
    if nb is None or ng is None or nb != ng:
        return False
    letras_b = re.sub(r"[\d\W_]", "", b)                   # 'FE100006' no es 'NC100006'
    return not letras_b or letras_b in re.sub(r"[\d\W_]", "", g)


# ---------------------------------------------------------------- consultas
def _like(v):
    return "%" + str(v).replace("[", "[[]").replace("%", "[%]").replace("_", "[_]")


def _intentar(consultar, sql, params=()):
    try:
        return consultar(sql, params)
    except Exception:                                    # base que no existe o sin permiso: ese lugar se salta
        return None


def nombres_estados(consultar):
    r = _intentar(consultar, "SELECT Codigo, Descripcion FROM sat_catalogo.dbo.sc_vista_estados_documentos WITH (NOLOCK)")
    d = dict(ESTADOS)
    if r:
        for cod, desc in r[1]:
            try:
                d[int(cod)] = str(desc)
            except (TypeError, ValueError):
                pass
    return d


COLS_PLAT = ("co_id_comprobante, co_id_emisor, co_num_comprobante, co_codigo_tipo_documento, co_estatus, co_fecha_emision, "
             "co_fecha_in, co_fecha_autorizacion, co_id_externo, co_numero_reprocesos, co_establecimiento, "
             "LEFT(CAST(co_detalle AS nvarchar(max)), 400) AS co_detalle")
BASE_PLAT = "FROM sat_comprobante.dbo.com_log_comprobante_xml WITH (NOLOCK) "


def _filas(r):
    if not r:
        return []
    cols = [str(c).lower() for c in r[0]]
    return [dict(zip(cols, f)) for f in r[1]]


def cerca(fecha_flip, fecha_plat):
    """nuevo 1.1: True si el intento de la plataforma puede ser de ese envío de FLIP (de 10 min antes a 2 días después).
    Si alguna fecha no se entiende, no descarta."""
    a, b = _dt(fecha_flip), _dt(fecha_plat)
    if a is None or b is None:
        return True
    return -600 <= (b - a).total_seconds() <= 2 * 86400


def _dt(x):
    if isinstance(x, datetime):
        return x
    t = str(x or "").strip()[:19].replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(t[:len(datetime(2000, 1, 1).strftime(fmt))], fmt)
        except ValueError:
            continue
    return None


def en_plataforma(consultar, k, ids_externos=()):
    """Filas de la plataforma para las claves (las más nuevas primero)."""
    filas, vistos = [], set()

    def sumar(r):
        for f in _filas(r):
            i = str(f.get("co_id_comprobante"))
            if i not in vistos:
                vistos.add(i)
                filas.append(f)

    if k.get("clave"):
        sumar(_intentar(consultar, "SELECT TOP (10) %s %s WHERE co_clave_acceso = ?" % (COLS_PLAT, BASE_PLAT), (k["clave"],)))
    if re.fullmatch(r"\d{6,25}", k.get("id_req") or ""):
        sumar(_intentar(consultar, "SELECT TOP (10) %s %s WHERE co_id_comprobante = ?" % (COLS_PLAT, BASE_PLAT),
                        (k["id_req"],)))
    for ext in [x for x in [k.get("id_ext")] + list(ids_externos) if x]:
        # cambio 1.1 (HRSJ 03/12): el id_apiclient se repite entre fechas; con (id, fecha_in) de FLIP solo valen los
        # intentos de la plataforma de esa fecha (desde 10 min antes hasta 2 días después)
        ext, cuando = ext if isinstance(ext, tuple) else (ext, None)
        r = _intentar(consultar, "SELECT TOP (10) %s %s WHERE co_id_externo = ?" % (COLS_PLAT, BASE_PLAT), (str(ext),))
        if r is not None and cuando is not None:
            cols = [str(c).lower() for c in r[0]]
            r = (r[0], [f for f in r[1] if cerca(cuando, dict(zip(cols, f)).get("co_fecha_in"))])
        sumar(r)
    n = (k.get("numero") or "").strip()
    if len(n) >= 3:
        r = _intentar(consultar, "SELECT TOP (60) %s %s WHERE co_num_comprobante = ? OR co_num_comprobante LIKE ? "
                                 "ORDER BY co_fecha_in DESC" % (COLS_PLAT, BASE_PLAT), (n, _like(n)))
        if r is not None:
            cols = [str(c).lower() for c in r[0]]
            r = (r[0], [f for f in r[1] if mismo_numero(n, dict(zip(cols, f)).get("co_num_comprobante"))])
        sumar(r)
        if re.fullmatch(r"\d{6,25}", n):                 # también puede ser el IdComprobante de la web
            sumar(_intentar(consultar, "SELECT TOP (5) %s %s WHERE co_id_comprobante = ?" % (COLS_PLAT, BASE_PLAT), (n,)))
    if k.get("ruc") or k.get("estab"):                   # con trama: solo las del mismo emisor y serie
        filas = [f for f in filas if not k.get("estab") or not f.get("co_establecimiento")
                 or str(f.get("co_establecimiento")) == k["estab"]]
    filas.sort(key=lambda f: str(f.get("co_fecha_in") or ""), reverse=True)
    return filas


def en_flip(consultar, k):
    v = (k.get("numero") or k.get("bill") or k.get("id_ext") or "").strip()
    if not v:
        return []
    cols = "TOP (10) id, id_apiclient, id_emisor, numero_comprobante, id_externo, fecha_in, estado, " \
           "LEFT(detalle_proceso, 300) AS detalle_proceso"
    base = "FROM sat_logging.dbo.log_tramas_flip WITH (NOLOCK) "
    r = _intentar(consultar, "SELECT %s %s WHERE numero_comprobante = ? OR CAST(id_externo AS varchar(50)) = ? "
                             "OR CAST(id_apiclient AS varchar(50)) = ? ORDER BY fecha_in DESC" % (cols, base), (v, v, v))
    if r is not None and not r[1] and len(v) >= 3 and not k.get("bill"):
        r2 = _intentar(consultar, "SELECT TOP (40) %s %s WHERE numero_comprobante LIKE ? ORDER BY fecha_in DESC"
                       % (cols.replace("TOP (10) ", ""), base), (_like(v),))
        if r2 is not None:
            c2 = [str(c).lower() for c in r2[0]]
            r = (r2[0], [f for f in r2[1] if mismo_numero(v, dict(zip(c2, f)).get("numero_comprobante"))][:10])
    if r is not None and not r[1] and k.get("bill"):     # RX de Opera: el BillNo va dentro del request_opera
        r = _intentar(consultar, "SELECT %s %s WHERE fecha_in >= DATEADD(day, -60, GETDATE()) AND request_opera LIKE ? "
                                 "ORDER BY fecha_in DESC" % (cols, base), ('%"BillNo":' + _like(k["bill"])[1:] + '%',))
    return _filas(r)


def en_simphony(consultar, k):
    v = (k.get("numero") or "").strip()
    if not v:
        return []
    sql = ("SELECT TOP (10) TF_NUM, TF_CHECK_NUM, TF_NUMERO_DOCUMENTO, TF_ESTADO, TF_NUMERO_REPROCESOS, "
           "LEFT(TF_MENSAJE, 300) AS TF_MENSAJE%s FROM fiscalDB.dbo.TRANSACCION_FE WITH (NOLOCK) "
           "WHERE TF_NUMERO_DOCUMENTO = ? OR TF_NUMERO_DOCUMENTO LIKE ? OR CAST(TF_CHECK_NUM AS varchar(30)) = ? "
           "ORDER BY TF_NUM DESC")
    r = _intentar(consultar, sql % ", TF_ESTADO_COMPROBANTE, TF_CLAVE_ACCESO", (v, _like(v), v))   # nuevo 1.1
    if r is None:                                         # instalaciones sin esas columnas
        r = _intentar(consultar, sql % "", (v, _like(v), v))
    filas = [f for f in _filas(r) if mismo_numero(v, f.get("tf_numero_documento")) or str(f.get("tf_check_num")) == v]
    if filas:
        return filas
    return _simphony_serie(consultar, v, sql)


def _simphony_serie(consultar, v, sql):
    """nuevo 1.2 (MARINA): 001-00002-01-0000005217, el consecutivo de 20 o la clave de 50. TF_NUMERO_DOCUMENTO no trae
    el tipo (001-00002-0000005217): se busca por el número y se filtra por serie y tipo; la clave, por TF_CLAVE_ACCESO."""
    try:
        import reprocesador_simphony as RS
        p = RS.partes_numero(v)
    except Exception:
        return []
    if p.get("clave"):
        r = _intentar(consultar, sql.replace("WHERE TF_NUMERO_DOCUMENTO = ? OR TF_NUMERO_DOCUMENTO LIKE ? OR "
                                             "CAST(TF_CHECK_NUM AS varchar(30)) = ?", "WHERE TF_CLAVE_ACCESO = ?")
                      % ", TF_ESTADO_COMPROBANTE, TF_CLAVE_ACCESO", (p["clave"],))
        return _filas(r)
    if not p.get("est"):
        return []
    r = _intentar(consultar, sql % ", TF_ESTADO_COMPROBANTE, TF_CLAVE_ACCESO, TF_TIPO_DOCUMENTO",
                  ("", "%" + p["num"], ""))
    out = []
    for f in _filas(r):
        num = str(f.get("tf_numero_documento") or "")
        partes = num.split("-")
        if RS._ultimo_numero(num) != p["num"] or len(partes) < 3:
            continue
        if partes[0].lstrip("0") != p["est"].lstrip("0") or partes[1].lstrip("0") != p["pto"].lstrip("0"):
            continue
        tipo = str(f.get("tf_tipo_documento") or "").strip()
        if p.get("tipo") and tipo and tipo != p["tipo"]:
            continue
        out.append(f)
    return out


# ---------------------------------------------------------------- veredicto
def _fecha(x):
    return str(x)[:16] if x else ""


def consultar_estado(consultar, texto):
    """consultar(sql, params) -> (columnas, filas). Devuelve dict(claves, plataforma, flip, simphony, veredicto, tono, lineas)."""
    k = claves_de_texto(texto)
    r = consultar("SELECT DB_ID('sat_comprobante'), DB_ID('sat_logging'), DB_ID('fiscalDB')")   # falla = sin conexión
    hay = [bool(x) for x in (r[1][0] if r and r[1] else (None, None, None))]
    if not any(hay):
        return dict(claves=k, plataforma=[], flip=[], simphony=[], lineas=[], tono="warn",
                    veredicto="Este servidor no tiene las bases de mySatcom (sat_comprobante, sat_logging ni fiscalDB): "
                              "no puedo ver el estado aquí")
    flip = en_flip(consultar, k)
    plat = en_plataforma(consultar, k, [(f.get("id_apiclient"), f.get("fecha_in")) for f in flip   # cambio 1.1: con fecha
                                        if f.get("id_apiclient")])
    if not k.get("numero") and flip:                      # del RX: el número que FLIP le dio
        k["numero"] = next((str(f.get("numero_comprobante")) for f in flip
                            if str(f.get("numero_comprobante") or "").strip("- ")), "")
    simp = en_simphony(consultar, k)
    nom = nombres_estados(consultar) if plat else ESTADOS
    lineas = []
    if plat:
        aut = [f for f in plat if _int(f.get("co_estatus")) in AUTORIZADOS]
        f = aut[0] if aut else plat[0]
        cod = _int(f.get("co_estatus"))
        tono = tono_de(cod)
        veredicto = "En la plataforma: %s · %s (%s)%s" % (
            f.get("co_num_comprobante"), que_es(cod), nom.get(cod, cod),
            (" · autorizado " + _fecha(f.get("co_fecha_autorizacion"))) if aut and f.get("co_fecha_autorizacion") else "")
        if len(plat) > 1:
            veredicto += " · %d intentos en mySatcom" % len(plat)
        for p in plat:
            c = _int(p.get("co_estatus"))
            lineas.append(dict(donde="Plataforma mySatcom", numero=str(p.get("co_num_comprobante") or ""),
                               estado="%s (%s)" % (nom.get(c, c), c), cuando=_fecha(p.get("co_fecha_in")),
                               detalle=_corto(p.get("co_detalle")), tono=tono_de(c),
                               id=str(p.get("co_id_comprobante") or "")))
    elif flip:
        f = flip[0]
        tono = "bad" if str(f.get("estado")) not in ("", "None", "0") or "error" in str(f.get("detalle_proceso") or "").lower() \
            else "warn"
        veredicto = "No está en la plataforma: llegó a FLIP (log_tramas_flip) pero no a mySatcom%s" % (
            (" · " + _corto(f.get("detalle_proceso"), 120)) if f.get("detalle_proceso") else "")
    elif simp:
        f = simp[0]
        e = _int(f.get("tf_estado"))
        tono = tono_simphony(f)
        veredicto = "No está en esta plataforma: está en Simphony (TRANSACCION_FE) %s · %s" % (
            f.get("tf_numero_documento"), TF.get(e, e))
        ec = str(f.get("tf_estado_comprobante") or "").strip()
        if ec:                                            # nuevo 1.1: TF_ESTADO 0 no es autorizado
            veredicto += " · comprobante: %s" % ec
            if tono == "bad" and not str(f.get("tf_mensaje") or "").strip():
                veredicto += " (el motivo está en el portal mySatcom%s)" % (
                    ", clave " + str(f.get("tf_clave_acceso")) if f.get("tf_clave_acceso") else "")
    else:
        tono = "warn"
        donde = [n for n, h in zip(("la plataforma", "FLIP", "Simphony"), hay) if h]
        veredicto = "No está en %s de este servidor" % " ni en ".join(donde)
        if not hay[0]:
            veredicto += " (aquí no está la base de la plataforma, sat_comprobante)"
    for f in flip:
        lineas.append(dict(donde="Opera / FLIP", numero=str(f.get("numero_comprobante") or ""),
                           estado="estado %s" % f.get("estado") if f.get("estado") is not None else "",
                           cuando=_fecha(f.get("fecha_in")), detalle=_corto(f.get("detalle_proceso")),
                           tono="bad" if f.get("estado") not in (None, 0) else "warn",
                           id="id_apiclient %s" % (f.get("id_apiclient") or "")))
    for f in simp:
        e = _int(f.get("tf_estado"))
        lineas.append(dict(donde="Simphony", numero=str(f.get("tf_numero_documento") or ""),
                           estado="%s (TF_ESTADO %s)%s" % (TF.get(e, "estado desconocido"), e,
                                                           " · " + str(f["tf_estado_comprobante"]).strip()
                                                           if f.get("tf_estado_comprobante") else ""), cuando="",
                           detalle=_corto(f.get("tf_mensaje")), tono=tono_simphony(f),
                           id="TF_NUM %s · cheque %s" % (f.get("tf_num"), f.get("tf_check_num"))))
    return dict(claves=k, plataforma=plat, flip=flip, simphony=simp, veredicto=veredicto, tono=tono, lineas=lineas)


def tono_simphony(f):
    """nuevo 1.1 (MARINA 03/12): TF_ESTADO 0 solo dice que el Api lo envió; manda TF_ESTADO_COMPROBANTE si viene."""
    e, ec = _int(f.get("tf_estado")), str(f.get("tf_estado_comprobante") or "").strip().lower()
    if re.search(r"rechaz|^error", ec):
        return "bad"
    if "en proceso" in ec:
        return "warn"
    return "ok" if e == 0 else "bad" if e == 1 else "warn"


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return x


def _corto(x, n=160):
    return re.sub(r"\s+", " ", str(x or "")).strip()[:n]


def consultor_de_config(config=None):
    """consultar(sql, params) con la conexión del mySatcom.config (clave solo en memoria). Lanza ValueError si no hay."""
    import flip_rx as FR
    import reprocesador_tramas as RP
    try:
        c = FR.conexion_bd(config or FR.config_por_defecto())
    except ValueError:
        # cambio 1.2 (MARINA 04/12): en el CAPS de Simphony no hay mySatcom.config; la conexión a fiscalDB está en el
        # appsettings.json del Api Integraciones (clave solo en memoria)
        c = None if config else conexion_api_integraciones()
        if not c:
            raise
    return lambda sql, p=(): RP.consultar(c, "master", sql, p)


RUTAS_APPSETTINGS = (r"C:\MySatcom\Satcom.Api.Integracion\appsettings.json",
                     r"C:\MySatcom\Satcom.Api.Integracion\Api\appsettings.json",
                     r"C:\MySatcom\Satcom.POS.API\appsettings.json")


def conexion_api_integraciones(rutas=RUTAS_APPSETTINGS):
    """nuevo 1.2: dict de conexión (servidor, base, usuario, clave, win_auth) del primer appsettings.json que traiga
    CadenaConexionBDD / fiscalDBEntities; None si no hay."""
    import os
    try:
        import reprocesador_simphony as RS
    except Exception:
        return None
    for r in rutas:
        if os.path.isfile(r):
            try:
                conn = RS.leer_appsettings(r).get("conn") or {}
            except Exception:
                continue
            if conn.get("servidor"):
                return conn
    return None


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Estado de un documento en mySatcom (solo lectura)")
    ap.add_argument("valor", help="número de factura, clave, IdComprobante o folio")
    ap.add_argument("--config", help="ruta del mySatcom.config")
    a = ap.parse_args(argv)
    r = consultar_estado(consultor_de_config(a.config), a.valor)
    print(r["veredicto"])
    for l in r["lineas"]:
        print("  %-20s %-22s %-32s %-16s %s" % (l["donde"], l["numero"][:22], l["estado"][:32], l["cuando"], l["detalle"][:80]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
