#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
seguimiento.py 1.2 (02/12/2026) - Qué cambió desde la última revisión de Pendientes.

Cada vez que Pendientes guarda su informe, se anota aquí qué pendientes había (solo la llave y unos datos cortos:
serie, número, folio, causa; nunca el mensaje ni datos de huéspedes;
1.2: de los avisos POR VENCER sí guarda su texto, que lo escribe Pendientes). Con eso el «Informe del día» puede decir:
  - cuáles son NUEVOS desde la revisión anterior,
  - cuáles SIGUEN y desde cuándo (lo que lleva días sin resolverse sube de prioridad),
  - cuáles YA NO APARECEN (resueltos), separando los que solo salieron del rango de días.
El archivo es seguimiento_<cliente>.json en la carpeta «pendientes» de los datos (junto a las carpetas de cada corrida).
No se conecta a nada. Si el archivo falta o está dañado, se empieza de cero sin avisar al cliente de nada.
"""
import json
import os
import re
from datetime import datetime, timedelta

VERSION = "1.2"
MAX_CORRIDAS = 40
DIAS_OLVIDO = 45                     # una llave que no se ve en 45 días se borra del archivo
DIAS_ATASCADO = 3                    # desde aquí, «lleva N días» se marca en rojo en el informe
CAMPOS = ("tipo", "serie", "numero", "bill", "id_externo", "hotel", "fecha", "causa", "titulo_causa", "accion", "pais")


def llave(p):
    """La misma llave que usan pendientes._llave y el informe del día."""
    return "|".join(str(p.get(k, "") or "") for k in ("origen", "id", "id_externo", "numero", "bill", "tipo"))


def ruta(carpeta_corrida, cliente=""):
    slug = re.sub(r"[^\w\-]+", "_", (cliente or "general").strip().lower())[:40] or "general"
    return os.path.join(os.path.dirname(os.path.abspath(carpeta_corrida)), "seguimiento_%s.json" % slug)


def cargar(r):
    try:
        with open(r, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("corridas"), list) and isinstance(d.get("vistos"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {"version": VERSION, "corridas": [], "vistos": {}}


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _dt(s):
    try:
        return datetime.strptime(str(s)[:19].replace(" ", "T"), "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        try:
            return datetime.strptime(str(s)[:10], "%Y-%m-%d")
        except ValueError:
            return None


def registrar(datos, pendientes, carpeta, ahora=None, dias=7):
    """Anota la corrida y devuelve el seguimiento para el informe (ver comparar). No escribe al disco."""
    ahora = ahora or datetime.now()
    nombre = os.path.basename(os.path.normpath(carpeta or "")) or _iso(ahora)
    corridas = datos.setdefault("corridas", [])
    if corridas and corridas[-1].get("carpeta") == nombre:   # la misma corrida guardada otra vez (después de enviar,
        corridas.pop()                                       # o el botón «Informe del día»): la base sigue siendo la anterior
    previa = corridas[-1] if corridas else None
    llaves = []
    vistos = datos.setdefault("vistos", {})
    for p in pendientes:
        k = llave(p)
        llaves.append(k)
        v = vistos.get(k)
        info = {c: str(p.get(c, "") or "")[:60] for c in CAMPOS if p.get(c)}
        if p.get("tipo") == "POR VENCER" and p.get("mensaje"):   # 1.2: el aviso lo arma Pendientes (no trae datos de huéspedes)
            info["aviso"] = str(p["mensaje"])[:160]             # y lo usa el inicio del dashboard para avisar lo urgente
        if v:
            v.update(ultima=_iso(ahora), info=info)
        else:
            vistos[k] = {"primera": _iso(ahora), "ultima": _iso(ahora), "info": info}
    corridas.append({"carpeta": nombre, "fecha": _iso(ahora), "dias": dias, "llaves": llaves})
    del corridas[:-MAX_CORRIDAS]
    limite = ahora - timedelta(days=DIAS_OLVIDO)
    for k in [k for k, v in vistos.items() if (_dt(v.get("ultima")) or ahora) < limite]:
        del vistos[k]
    return comparar(datos, previa, llaves, ahora, dias)


def comparar(datos, previa, llaves, ahora=None, dias=7):
    ahora = ahora or datetime.now()
    vistos = datos.get("vistos", {})
    actuales = set(llaves)
    antes = set(previa.get("llaves", [])) if previa else set()
    desde = {}
    for k in actuales:
        prim = _dt((vistos.get(k) or {}).get("primera"))
        desde[k] = (ahora - prim).days if prim else 0
    resueltos, fuera = [], []
    corte = ahora - timedelta(days=dias)
    for k in sorted(antes - actuales):
        info = dict((vistos.get(k) or {}).get("info") or {})
        if not info:
            continue
        f = _dt(info.get("fecha"))
        if f and f < corte and info.get("tipo") != "POR VENCER":
            fuera.append(info)                               # no se resolvió: solo quedó fuera de los días revisados
        else:
            resueltos.append(info)
    return {
        "previa": previa.get("fecha") if previa else "",
        "nuevos": sorted(actuales - antes) if previa else [],
        "desde": desde,
        "resueltos": resueltos,
        "fuera_de_rango": fuera,
        "primera_vez": previa is None,
        "historial": [(c.get("fecha", ""), len(c.get("llaves", []))) for c in datos.get("corridas", [])[-7:]],   # 1.1
    }


def guardar(r, datos):
    tmp = r + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=0)
    os.replace(tmp, r)


def seguir(pendientes, carpeta, cliente="", dias=7, ahora=None):
    """Lo que llama Pendientes: carga, registra, guarda y devuelve el seguimiento. Nunca lanza."""
    try:
        r = ruta(carpeta, cliente)
        datos = cargar(r)
        seg = registrar(datos, pendientes, carpeta, ahora, dias)
        guardar(r, datos)
        return seg
    except Exception:
        return None


def _bonita(iso):
    d = _dt(iso)
    return d.strftime("%d/%m/%Y %H:%M") if d else str(iso or "")


def tendencia(seg):
    """1.1: «Últimas revisiones: 12 (28/11) → 9 (29/11) → 7 (hoy)». Vacío si hay menos de dos."""
    h = (seg or {}).get("historial") or []
    if len(h) < 2:
        return ""
    hoy = datetime.now().strftime("%Y-%m-%d")
    partes = ["%d (%s)" % (n, "hoy" if str(f)[:10] == hoy else (_bonita(f)[:5] or "?")) for f, n in h]
    return "Últimas revisiones: " + " → ".join(partes)


def texto(seg):
    """Una línea para el informe en texto."""
    if not seg or seg.get("primera_vez"):
        return "Seguimiento: primera revisión guardada; desde la próxima se marcan los nuevos y los resueltos."
    viejos = sum(1 for d in seg["desde"].values() if d >= DIAS_ATASCADO)
    return "Desde la revisión del %s: %d nuevo(s), %d resuelto(s)%s%s." % (
        _bonita(seg["previa"]), len(seg["nuevos"]), len(seg["resueltos"]),
        ", %d salieron del rango de días" % len(seg["fuera_de_rango"]) if seg["fuera_de_rango"] else "",
        "; %d llevan %d días o más" % (viejos, DIAS_ATASCADO) if viejos else "")
