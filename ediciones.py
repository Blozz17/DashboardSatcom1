# -*- coding: utf-8 -*-
"""Ediciones del Centro de herramientas: Escritorio (la PC de Julian) y Servidor (los servidores de cliente).

El manifiesto ediciones.json dice que herramienta va en cada edicion y que archivos necesita:
  comunes      archivos que van en las dos ediciones
  herramientas {clave: {"edicion": "ambas|escritorio|servidor", "archivos": [...]}}
  apoyo        {edicion: [archivos]} librerias que esa edicion lleva aunque su herramienta sea de la otra
               (ej. brujula.py usa pendientes.py; Escritorio lo lleva como apoyo, sin tarjeta)
La edicion actual: variable SATCOM_EDICION, o el archivo edicion.txt junto al exe; por defecto "escritorio".
"""
import json
import os
import sys

VERSION = "1.0"
EDICIONES = ("escritorio", "servidor")
_AQUI = os.path.dirname(os.path.abspath(__file__))


def _carpeta_exe():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return _AQUI


def cargar_manifiesto(ruta=None):
    """El manifiesto como dict. Si falta o esta danado devuelve uno vacio valido (nunca lanza)."""
    ruta = ruta or os.path.join(_AQUI, "ediciones.json")
    vacio = {"version": 1, "comunes": [], "herramientas": {}, "apoyo": {}}
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            d = json.load(f)
        if not isinstance(d, dict) or not isinstance(d.get("herramientas"), dict):
            return vacio
        d.setdefault("comunes", [])
        d.setdefault("apoyo", {})
        return d
    except (OSError, ValueError):
        return vacio


def _valida(v):
    v = str(v or "").strip().lower()
    return v if v in EDICIONES else ""


def edicion_explicita():
    """La edicion fijada por SATCOM_EDICION o por edicion.txt; '' si nadie la fijo (carpeta de desarrollo)."""
    v = _valida(os.environ.get("SATCOM_EDICION"))
    if v:
        return v
    for carpeta in (_carpeta_exe(), _AQUI):
        try:
            with open(os.path.join(carpeta, "edicion.txt"), encoding="utf-8-sig") as f:
                v = _valida(f.readline())
            if v:
                return v
        except OSError:
            pass
    return ""


def edicion_actual():
    """'escritorio' (por defecto) o 'servidor'."""
    return edicion_explicita() or "escritorio"


def _edicion(e):
    return _valida(e) or edicion_actual()


def claves_de(edicion=None, manifiesto=None):
    """Herramientas de la edicion: las de 'ambas' y las propias."""
    ed = _edicion(edicion)
    m = manifiesto or cargar_manifiesto()
    return [k for k, h in m["herramientas"].items() if h.get("edicion") in ("ambas", ed)]


def _sin_repetir(lista):
    visto, sal = set(), []
    for x in lista:
        if x not in visto:
            visto.add(x)
            sal.append(x)
    return sal


def archivos_de(edicion=None, manifiesto=None):
    """Todo lo que lleva esa edicion: comunes + archivos de sus herramientas + apoyo. Sin repetir, orden estable."""
    ed = _edicion(edicion)
    m = manifiesto or cargar_manifiesto()
    sal = list(m["comunes"])
    for k in claves_de(ed, m):
        sal += m["herramientas"][k].get("archivos", [])
    sal += (m.get("apoyo") or {}).get(ed, [])
    return _sin_repetir(sal)


def propios_de(edicion=None, manifiesto=None):
    """Nombres .py que el .exe deja ejecutar con --ejecutar: comunes y de sus herramientas (no el apoyo)."""
    ed = _edicion(edicion)
    m = manifiesto or cargar_manifiesto()
    ap = set((m.get("apoyo") or {}).get(ed, []))
    return {a for a in archivos_de(ed, m) if a.endswith(".py") and a not in ap}
