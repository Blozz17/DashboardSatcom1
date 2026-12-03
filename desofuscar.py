#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
desofuscar.py 1.1 (02/12/2026) - Desofuscador de tramas de log_tramas_flip, sin dependencias (solo Python).

La columna trama de sat_logging.dbo.log_tramas_flip es Base64 de: 4 bytes con el largo + GZip del JSON del RX de Opera.
Este script lo convierte en JSON legible. Es el mismo formato que lee el Extractor RX («Cargar tramas ofuscadas»)
y que desofuscador.html (la versión para el navegador). No se conecta a nada.

Uso:
    python desofuscar.py                       lee el portapapeles (o lo que llegue por la entrada estándar)
    python desofuscar.py exporte.txt [...]     archivos txt/csv copiados o exportados de SSMS (con o sin encabezado)
    python desofuscar.py --trama H4sIAAAA...   una trama suelta
    Opciones: --salida CARPETA (por defecto: desofuscadas_AAAAMMDD_HHMMSS junto al primer archivo o aquí)
              --pantalla  (además, imprime cada JSON)
              --comparar  (con dos tramas: deja diferencias.txt con solo los campos que cambian; 1.1)

Deja un .json por trama (nombre con BillNo / id) y un resumen.txt. Lo que no se pueda leer se dice y se sigue.
"""
import argparse
import base64
import csv
import gzip
import io
import json
import os
import re
import sys
import zlib
from datetime import datetime

VERSION = "1.1"
RE_B64 = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")


def desofuscar(b64):
    """Texto (JSON normalmente) de una trama. ValueError si no es una trama."""
    limpio = re.sub(r"\s+", "", str(b64 or ""))
    try:
        raw = base64.b64decode(limpio + "=" * (-len(limpio) % 4))
    except (ValueError, TypeError) as ex:
        raise ValueError("no es Base64: %s" % ex)
    for ini in (4, 0):                                   # 4 bytes de largo + GZip; o GZip solo
        sub = raw[ini:]
        if sub[:2] == b"\x1f\x8b":
            try:
                return gzip.decompress(sub).decode("utf-8", "replace")
            except (OSError, EOFError, zlib.error):
                try:                                     # GZip cortado: lo que se pueda
                    return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(sub).decode("utf-8", "replace")
                except zlib.error:
                    pass
    try:
        t = raw.decode("utf-8")
        if t.lstrip()[:1] in "{[<":
            return t
    except UnicodeDecodeError:
        pass
    raise ValueError("no es una trama (Base64 + GZip)")


def cabecera(js):
    di = js.get("DocumentInfo") or {} if isinstance(js, dict) else {}
    fi = (js.get("FolioInfo") or {}) if isinstance(js, dict) else {}
    fh = (fi.get("FolioHeaderInfo") or {}) if isinstance(fi, dict) else {}
    return {k: v for k, v in (("hotel", di.get("HotelCode")), ("bill", di.get("BillNo") or fh.get("BillNo")),
                               ("pais", di.get("CountryCode")), ("folio", fh.get("FolioNo")),
                               ("tipo", fh.get("QueueName") or di.get("FolioType")),
                               ("factura_que_anula", fh.get("AssociatedBillFiscalBillNo"))) if v}


def filas(texto):
    """[(trama, meta)] desde una trama sola, filas de SSMS (tab, ; o ,) con o sin encabezado, o un CSV exportado."""
    texto = (texto or "").lstrip("﻿")
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    if not lineas:
        return []
    if all(re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", l) for l in lineas):     # solo Base64: una por línea o una partida
        if len(lineas) > 1:
            try:
                for l in lineas:
                    desofuscar(l)
                return [(l, {}) for l in lineas]
            except ValueError:
                pass
        return [("".join(lineas), {})]
    prim = lineas[0]
    sep = "\t" if "\t" in prim else (";" if prim.count(";") > prim.count(",") else ",")
    try:
        csv.field_size_limit(1 << 30)
    except OverflowError:
        csv.field_size_limit(2 ** 31 - 1)
    filas_csv = list(csv.reader(io.StringIO("\n".join(lineas)), delimiter=sep))
    enc = None
    if filas_csv and "trama" in [c.strip().lower() for c in filas_csv[0]] and not RE_B64.search(prim):
        enc = [c.strip().lower() for c in filas_csv[0]]
        filas_csv = filas_csv[1:]
    out = []
    for f in filas_csv:
        trama = ""
        if enc:
            i = enc.index("trama")
            trama = f[i].strip() if i < len(f) else ""
        if not re.fullmatch(r"[A-Za-z0-9+/]{16,}={0,2}", trama):
            cands = [m.group(0) for c in f for m in RE_B64.finditer(c)]
            if not cands:
                continue
            trama = max(cands, key=len)
        meta = {}
        if enc:
            meta = {k: (f[i].strip() if i < len(f) else "") for i, k in enumerate(enc) if k not in ("trama", "request_opera")}
        out.append((trama, meta))
    return out


def aplanar(v, ruta="", out=None):
    """{ruta: valor} de un JSON: DocumentInfo.BillNo, Postings[0].Amt..."""
    out = {} if out is None else out
    if isinstance(v, (dict, list)):
        items = list(enumerate(v)) if isinstance(v, list) else list(v.items())
        if not items:
            out[ruta or "(raíz)"] = "[]" if isinstance(v, list) else "{}"
        for k, x in items:
            sub = ("%s[%d]" % (ruta, k)) if isinstance(v, list) else (str(k) if not ruta else "%s.%s" % (ruta, k))
            aplanar(x, sub, out)
    else:
        out[ruta or "(raíz)"] = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return out


def comparar(a, b):
    """[(campo, valor_a, valor_b)] solo de lo que cambia; None = el campo no está en esa trama."""
    A, B = aplanar(a), aplanar(b)
    out = []
    for k in list(A) + [k for k in B if k not in A]:
        if A.get(k) != B.get(k) or (k in A) != (k in B):
            out.append((k, A.get(k), B.get(k)))
    return out


def texto_comparacion(dif, nombre_a="A", nombre_b="B"):
    if not dif:
        return "Las dos tramas son iguales.\n"
    filas = ["%d diferencia(s) entre A (%s) y B (%s)" % (len(dif), nombre_a, nombre_b), ""]
    for k, x, y in dif:
        filas.append("%s\n    A: %s\n    B: %s" % (k, "(no está)" if x is None else x, "(no está)" if y is None else y))
    return "\n".join(filas) + "\n"


def _portapapeles():
    try:
        import tkinter
        r = tkinter.Tk()
        r.withdraw()
        t = r.clipboard_get()
        r.destroy()
        return t
    except Exception:
        return ""


def _nombre(i, cab, meta, usados):
    base = re.sub(r"[^\w\-]+", "_", "trama_%s" % (cab.get("bill") or meta.get("id") or meta.get("id_externo") or i))
    n, k = base, 2
    while n in usados:
        n, k = "%s_%d" % (base, k), k + 1
    usados.add(n)
    return n + ".json"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Desofuscador de tramas de log_tramas_flip (Base64 + GZip).")
    ap.add_argument("archivos", nargs="*")
    ap.add_argument("--trama")
    ap.add_argument("--salida")
    ap.add_argument("--pantalla", action="store_true")
    ap.add_argument("--comparar", action="store_true")
    a = ap.parse_args(argv)
    if a.trama:
        texto, origen = a.trama, "trama"
    elif a.archivos:
        partes = []
        for r in a.archivos:
            with open(r, encoding="utf-8-sig", errors="replace") as fh:
                partes.append(fh.read())
        texto, origen = "\n".join(partes), a.archivos[0]
    else:
        texto = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        texto, origen = (texto or _portapapeles()), "portapapeles"
    lista = filas(texto)
    if not lista:
        print("No encontré ninguna trama (Base64 de más de 40 caracteres). Copia la columna trama de SSMS y vuelve a correrlo.")
        return 1
    raiz = os.path.dirname(os.path.abspath(origen)) if os.path.isfile(origen) else os.getcwd()
    salida = a.salida or os.path.join(raiz, "desofuscadas_%s" % datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(salida, exist_ok=True)
    resumen, usados, malas, leidos = [], set(), 0, []
    for i, (trama, meta) in enumerate(lista, 1):
        try:
            txt = desofuscar(trama)
            try:
                js = json.loads(txt)
                txt, cab = json.dumps(js, ensure_ascii=False, indent=2), cabecera(js)
                leidos.append((js, cab, meta))
            except ValueError:
                cab = {}
            nombre = _nombre(i, cab, meta, usados)
            with open(os.path.join(salida, nombre), "w", encoding="utf-8") as fh:
                fh.write(txt)
            linea = "%-28s %s" % (nombre, " · ".join("%s %s" % kv for kv in list(cab.items()) + [
                (k, meta[k]) for k in ("numero_comprobante", "fecha_in", "estado") if meta.get(k)]))
            if a.pantalla:
                print(txt)
        except ValueError as ex:
            malas += 1
            linea = "fila %d: NO se pudo leer (%s)" % (i, ex)
        resumen.append(linea)
        print(linea)
    with open(os.path.join(salida, "resumen.txt"), "w", encoding="utf-8") as fh:
        fh.write("desofuscar.py %s · %s · %d trama(s), %d sin leer\n\n" % (
            VERSION, datetime.now().strftime("%Y-%m-%d %H:%M"), len(lista), malas) + "\n".join(resumen) + "\n")
    if a.comparar:
        if len(leidos) == 2:
            (ja, ca, ma), (jb, cb, mb) = leidos
            t = texto_comparacion(comparar(ja, jb), "BillNo %s" % (ca.get("bill") or ma.get("id") or 1),
                                  "BillNo %s" % (cb.get("bill") or mb.get("id") or 2))
            with open(os.path.join(salida, "diferencias.txt"), "w", encoding="utf-8") as fh:
                fh.write(t)
            print("\n" + t)
        else:
            print("\n--comparar necesita exactamente dos tramas en JSON (hay %d)." % len(leidos))
    print("\n%d trama(s) en %s%s" % (len(lista) - malas, salida, " (%d sin leer)" % malas if malas else ""))
    return 0 if not malas else 2


if __name__ == "__main__":
    sys.exit(main())
