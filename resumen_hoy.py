#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
resumen_hoy.py 1.1 (02/12/2026) - Lo que el dashboard muestra en el inicio sin abrir nada.

Lee solo archivos que ya están en el PC (no se conecta a nada):
  - la última revisión de Pendientes (datos\\pendientes\\AAAAMMDD_HHMMSS\\informe.html),
  - el seguimiento_<servidor>.json de esa revisión (cuántos hay, cuántos nuevos, cuántos llevan días),
  - los avisos de numeración y firma (POR VENCER) para avisar una vez al día si algo es urgente.
Y reconoce una trama ofuscada pegada en el buscador (Base64 + GZip de log_tramas_flip) para desofuscarla ahí mismo.
Nunca lanza: si algo falta o está dañado devuelve vacío.
"""
import glob
import json
import os
import re
from datetime import datetime

VERSION = "1.1"
DIAS_ATASCADO = 3
RE_CARPETA = re.compile(r"^\d{8}_\d{6}$")
RE_B64 = re.compile(r"[A-Za-z0-9+/]{60,}={0,2}")


def _dt(s):
    for fmt, n in (("%Y-%m-%dT%H:%M:%S", 19), ("%Y%m%d_%H%M%S", 15), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(str(s)[:n].replace(" ", "T") if n == 19 else str(s)[:n], fmt)
        except ValueError:
            pass
    return None


def ultimo_informe(raices):
    """(ruta de informe.html, datetime) de la revisión más nueva entre las carpetas de datos dadas, o ("", None)."""
    mejor = ("", None)
    for raiz in dict.fromkeys(r for r in raices if r):
        base = os.path.join(raiz, "pendientes")
        try:
            nombres = os.listdir(base)
        except OSError:
            continue
        for n in nombres:
            if not RE_CARPETA.match(n):
                continue
            ruta = os.path.join(base, n, "informe.html")
            f = _dt(n)
            if f and os.path.isfile(ruta) and (mejor[1] is None or f > mejor[1]):
                mejor = (ruta, f)
    return mejor


def _seguimiento_de(informe):
    """El seguimiento_*.json cuya última corrida es la carpeta del informe (si no, el más nuevo de la carpeta)."""
    carpeta = os.path.dirname(informe)
    base, nombre = os.path.dirname(carpeta), os.path.basename(carpeta)
    candidatos = []
    for r in glob.glob(os.path.join(base, "seguimiento_*.json")):
        try:
            with open(r, encoding="utf-8") as f:
                d = json.load(f)
            corr = d.get("corridas") if isinstance(d, dict) else None
            if not isinstance(corr, list) or not corr or not isinstance(d.get("vistos"), dict):
                continue
            candidatos.append((corr[-1].get("carpeta") == nombre, os.path.getmtime(r), d))
        except (OSError, ValueError, AttributeError):
            continue
    if not candidatos:
        return None
    candidatos.sort(key=lambda x: (x[0], x[1]))
    return candidatos[-1][2] if candidatos[-1][0] else None


def _urgente(texto):
    """Un aviso que no puede esperar: rango agotado, vencido, o vence / se acaba en 7 días o menos."""
    t = str(texto or "")
    if re.search(r"\(fin 0,|/0001\b", t):              # 1.1.1: sin rango (fin 0) o fecha vacía 01/01/0001
        return False
    if re.search(r"AGOTADO|VENCIDA", t):
        return True
    m = re.search(r"\(en (\d+) días\)", t) or re.search(r"~(\d+) días", t)
    return bool(m and int(m.group(1)) <= 7)


def resumen(raices, ahora=None):
    """dict con lo de la última revisión, o {} si no hay ninguna."""
    try:
        ahora = ahora or datetime.now()
        informe, fecha = ultimo_informe(raices)
        if not informe:
            return {}
        r = {"informe": informe, "fecha": fecha, "hoy": fecha.date() == ahora.date(), "total": None,
             "nuevos": 0, "atascados": 0, "avisos": 0, "urgentes": []}
        d = _seguimiento_de(informe)
        if d:
            corr = d["corridas"]
            llaves = [k for k in corr[-1].get("llaves", []) if isinstance(k, str)]
            antes = set(corr[-2].get("llaves", [])) if len(corr) > 1 else None
            r["total"] = len(llaves)
            r["nuevos"] = len(set(llaves) - antes) if antes is not None else 0
            for k in llaves:
                v = d["vistos"].get(k) or {}
                prim = _dt(v.get("primera"))
                if prim and (fecha - prim).days >= DIAS_ATASCADO:
                    r["atascados"] += 1
                info = v.get("info") or {}
                if info.get("tipo") == "POR VENCER":
                    r["avisos"] += 1
                    texto = info.get("aviso") or info.get("causa", "")
                    for parte in str(texto).split("; "):        # «rango AGOTADO …; resolución vence …»
                        if _urgente(parte):
                            r["urgentes"].append(("%s: %s" % (info.get("serie", ""), parte)).strip(": "))
        return r
    except Exception:
        return {}


def _cuando(f, ahora):
    dias = (ahora.date() - f.date()).days
    return ("hoy " if dias == 0 else "ayer " if dias == 1 else f.strftime("%d/%m ")) + f.strftime("%H:%M")


def linea_tarjeta(r, ahora=None):
    """Texto corto para la tarjeta Pendientes: «7 pendientes · 2 nuevos · hoy 08:30»."""
    if not r:
        return ""
    ahora = ahora or datetime.now()
    if r.get("total") is None:
        partes = ["Última revisión"]
    elif r["total"] == 0:
        partes = ["Nada pendiente"]
    else:
        partes = ["%d pendiente%s" % (r["total"], "" if r["total"] == 1 else "s")]
        if r.get("urgentes"):
            partes.append("%d urgente%s" % (len(r["urgentes"]), "" if len(r["urgentes"]) == 1 else "s"))
        if r.get("nuevos"):
            partes.append("%d nuevo%s" % (r["nuevos"], "" if r["nuevos"] == 1 else "s"))
        if r.get("atascados"):
            partes.append("%d con %d+ días" % (r["atascados"], DIAS_ATASCADO))
    partes.append(_cuando(r["fecha"], ahora))
    return " · ".join(partes)


def aviso_urgente(r):
    """Una línea para el aviso del día, o "" si no hay nada urgente."""
    u = (r or {}).get("urgentes") or []
    if not u:
        return ""
    return "Urgente: " + u[0][:110] + (" (y %d más)" % (len(u) - 1) if len(u) > 1 else "")


def parece_trama(texto):
    """True si lo pegado es una (o varias) tramas ofuscadas de log_tramas_flip y no un número para buscar."""
    t = str(texto or "")
    if len(t.strip()) < 60:
        return False
    import base64
    for m in RE_B64.finditer(t[:200000]):               # basta con la primera que sea Base64 de GZip (con o sin largo)
        b = m.group(0)[:64]
        try:
            raw = base64.b64decode(b[:len(b) - len(b) % 4])
        except (ValueError, TypeError):
            continue
        if raw[:2] == b"\x1f\x8b" or raw[4:6] == b"\x1f\x8b":
            return True
    return False


def folios_de(texto, tope=200):
    """1.1: los folios de una lista pegada (columna de Excel, correo del hotel, «4402, 4403 y 4410»): palabras de 3 a 40
    letras/números/guiones que llevan al menos un dígito, sin repetir y en el orden en que vinieron."""
    vistos, out = set(), []
    for t in re.split(r"[\s,;|/]+", str(texto or "")):
        t = t.strip(".:()[]'\"")
        if re.fullmatch(r"[\w\-]{3,40}", t) and re.search(r"\d", t) and t.lower() not in vistos:
            vistos.add(t.lower())
            out.append(t)
            if len(out) >= tope:
                break
    return out


def desofuscar_pegado(texto, raiz):
    """Desofusca lo pegado y deja los .json en raiz\\desofuscadas\\AAAAMMDD_HHMMSS. Devuelve (carpeta, [rutas json])."""
    import desofuscar
    lista = desofuscar.filas(texto)
    if not lista:
        limpio = re.sub(r"\s+", "", str(texto or ""))
        lista = [(limpio, {})]
    salida = os.path.join(raiz, "desofuscadas", datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(salida, exist_ok=True)
    rutas, usados = [], set()
    for i, (trama, meta) in enumerate(lista, 1):
        try:
            txt = desofuscar.desofuscar(trama)
        except ValueError:
            continue
        cab = {}
        try:
            js = json.loads(txt)
            txt, cab = json.dumps(js, ensure_ascii=False, indent=2), desofuscar.cabecera(js)
        except ValueError:
            pass
        ruta = os.path.join(salida, desofuscar._nombre(i, cab, meta, usados))
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(txt)
        rutas.append(ruta)
    return salida, rutas
