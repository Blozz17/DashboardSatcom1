#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cargar_logs_bd.py - Carga los folios de logs del OFIS Adapter en sat_logging.dbo.log_tramas_flip del LABORATORIO,
para probar las herramientas (chequeo integral, conciliador, buckets, reprocesador) con datos reales.

Qué guarda por cada folio del log (uno por payload de OPERA):
    trama               el RX tal como lo mandó OFIS, ofuscado como lo guarda API.OFIS.FLIP: Base64(largo 4 bytes + GZip)
    fecha_in            la hora del log
    id_externo          el IdExterno que devolvió el facturador ("Comprobante recibido correctamente"); si no hay, FiscalFolioId
    numero_comprobante  el número fiscal de la respuesta (001-FS-01-62419, o "--" si quedó para después)
    estado              SUCCESS / FAILURE del OFIS
    detalle_proceso     el mensaje del rechazo + la marca [carga_log <archivo>] (con ella se borra después)
    request_opera       el JSON original, si la tabla tiene esa columna
Las demás columnas NOT NULL sin valor por defecto se llenan con un valor neutro (0, '', la fecha), igual que el mock.

Seguridad:
    - Solo escribe en una instancia LOCAL (este equipo). Para otra, --forzar (no se recomienda).
    - Respeta el candado de solo lectura del Centro de herramientas.
    - No repite: si ya hay una fila con el mismo id_externo y fecha_in, la salta.
    - --simular solo cuenta. --borrar quita lo que cargó (por la marca).

Uso:
    python cargar_logs_bd.py LOG [LOG ...] --config C:\\MySatcom\\mySatcom.config [--simular] [--solo-documentos]
    python cargar_logs_bd.py --borrar --config C:\\MySatcom\\mySatcom.config
    (o --servidor JAM\\MSSQLSATCOM --usuario sa --clave ... / --windows en vez de --config)
"""
import base64
import gzip
import os
import re
import socket
import struct
import sys
import uuid
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flip_rx as FR

VERSION = "1.0.1"                                        # cambio 03/12/2026: conexión desde satcom_core
BASE, TABLA = "sat_logging", "dbo.log_tramas_flip"
MARCA = "[carga_log %s]"
DOCUMENTOS = ("INVOICE", "RESEND_INVOICE", "CREDIT_NOTE", "DEBIT_NOTE")


def codificar(texto):
    """Igual que el Reprocesador: Base64(largo en 4 bytes little-endian + GZip(UTF-8))."""
    datos = texto.encode("utf-8")
    return base64.b64encode(struct.pack("<I", len(datos)) + gzip.compress(datos)).decode()


def es_local(servidor):
    host = re.split(r"[\\,]", (servidor or "").replace("tcp:", "").strip())[0].lower()
    return host in ("", ".", "(local)", "localhost", "127.0.0.1", "::1", socket.gethostname().lower())


def filas_de_logs(rutas, solo_documentos=False):
    """[dict] listo para insertar, una por folio con RX. Devuelve (filas, resumen)."""
    out, c = [], Counter()
    for ruta in FR.expandir(rutas):
        marca = MARCA % os.path.basename(ruta)
        for t in FR.leer_logs([ruta]):
            js = t.get("json")
            if not isinstance(js, dict) or not t.get("rx"):
                c["sin RX"] += 1
                continue
            cmd = str(js.get("DocumentInfo", {}).get("Command") or "")
            if solo_documentos and cmd not in DOCUMENTOS:
                c["omitidos (%s)" % cmd] += 1
                continue
            try:
                fecha = datetime.strptime(t["ts"][:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                fecha = datetime.now()
            msg = (t.get("mensaje") or "").strip()
            out.append(dict(trama=codificar(t["rx"]), fecha_in=fecha, id_externo=t.get("idext") or t.get("fiscalid") or "",
                            numero_comprobante=t.get("fiscal") or "", estado=t.get("estado") or "",
                            detalle_proceso=("%s %s" % (msg, marca)).strip(), request_opera=t["rx"],
                            _cmd=cmd, _bill=t.get("bill") or ""))
            c["%s %s" % (cmd or "?", t.get("estado") or "sin estado")] += 1
    return out, c


def _conectar(conn, base):
    import satcom_core as SC                             # cambio 1.0.1: conexión robusta del núcleo común (sin cargar el Reprocesador)
    return SC.conectar_sql(conn, base)


def columnas(cn, tabla=TABLA):
    cur = cn.cursor()
    cur.execute("""SELECT c.name, c.is_nullable, c.is_identity, c.is_computed, c.default_object_id, t.name
                   FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
                   WHERE c.object_id = OBJECT_ID(?) ORDER BY c.column_id""", (tabla,))
    return [dict(nombre=r[0], nula=bool(r[1]), identidad=bool(r[2]), calculada=bool(r[3]), defecto=bool(r[4]),
                 tipo=str(r[5]).lower()) for r in cur.fetchall()]


def _neutro(col, fila):
    t = col["tipo"]
    if "date" in t or "time" in t:
        return fila["fecha_in"]
    if t in ("int", "bigint", "smallint", "tinyint", "decimal", "numeric", "money", "float", "real", "bit"):
        return 0
    if t == "uniqueidentifier":
        return str(uuid.uuid4())
    return ""


NUMERICOS = ("int", "bigint", "smallint", "tinyint", "decimal", "numeric", "money", "float", "real", "bit")


def valor(col, fila):
    """Valor de la columna con el tipo que pide la tabla (un id_externo bigint no acepta '')."""
    n = col["nombre"].lower()
    if n not in fila:
        return _neutro(col, fila)
    v = fila[n]
    if col["tipo"] in NUMERICOS and not isinstance(v, (int, float)):
        txt = str(v or "").strip()
        if re.fullmatch(r"-?\d+", txt):
            return int(txt)
        return None if col["nula"] else 0
    return v


def armar_insert(cols, tabla=TABLA):
    """(sql, [nombres]) con las columnas que se llenan: las conocidas + las NOT NULL sin defecto."""
    conocidas = ("trama", "fecha_in", "id_externo", "numero_comprobante", "estado", "detalle_proceso", "request_opera")
    usar = [c for c in cols if not c["identidad"] and not c["calculada"] and
            (c["nombre"].lower() in conocidas or (not c["nula"] and not c["defecto"]))]
    if not any(c["nombre"].lower() == "trama" for c in usar):
        raise ValueError("La tabla %s no tiene la columna trama" % tabla)
    nombres = [c["nombre"] for c in usar]
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (tabla, ", ".join("[%s]" % n for n in nombres), ", ".join("?" * len(nombres)))
    return sql, usar


def cargar(conn, rutas, simular=False, solo_documentos=False, forzar=False, base=BASE, tabla=TABLA, aviso=print):
    """Devuelve dict(insertadas, saltadas, resumen)."""
    if not forzar and not es_local(conn.get("servidor")):
        raise RuntimeError("%s no es una instancia de este equipo: esto es para el laboratorio. Usa --forzar si de verdad "
                           "quieres escribir ahí." % conn.get("servidor"))
    try:
        import satcom_sesion
        if not simular:
            satcom_sesion.exigir_escritura("cargar logs en %s" % tabla)
    except ImportError:
        pass
    filas, resumen = filas_de_logs(rutas, solo_documentos)
    aviso("%d folio(s) con RX en %d log(s): %s" % (len(filas), len(rutas), ", ".join("%s %d" % kv for kv in resumen.items())))
    if simular or not filas:
        return dict(insertadas=0, saltadas=0, resumen=resumen, filas=len(filas))
    cn = _conectar(conn, base)
    try:
        sql, usar = armar_insert(columnas(cn, tabla), tabla)
        cur = cn.cursor()
        cn.autocommit = False
        hechas = saltadas = 0
        col_ext = next((c for c in usar if c["nombre"].lower() == "id_externo"), None)
        for f in filas:
            ext = valor(col_ext, f) if col_ext else f["id_externo"]
            cur.execute("SELECT COUNT(*) FROM %s WHERE id_externo = ? AND fecha_in = ?" % tabla, (ext, f["fecha_in"]))
            if cur.fetchone()[0]:
                saltadas += 1
                continue
            cur.execute(sql, [valor(c, f) for c in usar])
            hechas += 1
        cn.commit()
        aviso("Insertadas %d · ya estaban %d · columnas: %s" % (hechas, saltadas, ", ".join(c["nombre"] for c in usar)))
        return dict(insertadas=hechas, saltadas=saltadas, resumen=resumen, filas=len(filas))
    except Exception:
        try:
            cn.rollback()
        except Exception:
            pass
        raise
    finally:
        cn.close()


def borrar(conn, forzar=False, base=BASE, tabla=TABLA):
    if not forzar and not es_local(conn.get("servidor")):
        raise RuntimeError("%s no es una instancia de este equipo." % conn.get("servidor"))
    try:
        import satcom_sesion
        satcom_sesion.exigir_escritura("borrar la carga de logs en %s" % tabla)
    except ImportError:
        pass
    cn = _conectar(conn, base)
    try:
        cur = cn.cursor()
        cur.execute("DELETE FROM %s WHERE detalle_proceso LIKE ?" % tabla, ("%[[]carga_log %",))
        n = cur.rowcount
        cn.commit()
        return n
    finally:
        cn.close()


def conexion(a):
    if a.config:
        import reprocesador_tramas as RP
        c = RP.leer_mysatcom_config(a.config)
        if c.get("encriptado") or not c.get("conn"):
            raise SystemExit("La cadena del config está encriptada o no existe: usa --servidor / --usuario / --clave.")
        return c["conn"]
    if not a.servidor:
        raise SystemExit("Falta --config o --servidor.")
    return dict(servidor=a.servidor, usuario=a.usuario or "", clave=a.clave or "", win_auth=a.windows)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Carga logs del OFIS Adapter en log_tramas_flip del laboratorio.")
    ap.add_argument("logs", nargs="*")
    ap.add_argument("--config", help="mySatcom.config de donde sale la conexión")
    ap.add_argument("--servidor")
    ap.add_argument("--usuario")
    ap.add_argument("--clave")
    ap.add_argument("--windows", action="store_true")
    ap.add_argument("--simular", action="store_true", help="solo cuenta, no escribe")
    ap.add_argument("--solo-documentos", action="store_true", help="solo INVOICE / RESEND (sin CHECKOUT ni Z_REPORT)")
    ap.add_argument("--borrar", action="store_true", help="quita lo que cargó esta herramienta")
    ap.add_argument("--forzar", action="store_true", help="permite una instancia que no es de este equipo")
    a = ap.parse_args(argv)
    if a.borrar:
        print("Borradas %d fila(s)." % borrar(conexion(a), a.forzar))
        return 0
    if not a.logs:
        ap.error("indica uno o varios logs")
    cargar(conexion(a) if not a.simular else {"servidor": "localhost"}, a.logs, a.simular, a.solo_documentos, a.forzar)
    return 0


if __name__ == "__main__":
    sys.exit(main())
