# -*- coding: utf-8 -*-
"""Armado por edicion: de ediciones.json saca lo que PyInstaller debe llevar. NO compila nada.

    python armar_edicion.py escritorio --linea     las opciones de PyInstaller en una linea (lo usa Construir exe.bat)
    python armar_edicion.py servidor --faltan      archivos del manifiesto que no estan en esta carpeta
    python armar_edicion.py servidor --nombre      SatcomHerramientas_Servidor
"""
import os
import sys

import ediciones

VERSION = "1.0"
ENTRADA = "satcom_app.py"                    # script de entrada: no va como dato ni como hidden-import
EXTRAS_OCULTOS = ("pyodbc", "winreg")        # librerias que PyInstaller no ve por si solo
NOMBRES = {"escritorio": "SatcomHerramientas_Escritorio", "servidor": "SatcomHerramientas_Servidor"}
_AQUI = os.path.dirname(os.path.abspath(__file__))


def _valida(edicion):
    e = str(edicion or "escritorio").strip().lower()
    if e not in NOMBRES:
        raise ValueError("Edicion desconocida: %s (usa escritorio o servidor)" % edicion)
    return e


def nombre_exe(edicion):
    return NOMBRES[_valida(edicion)]


def archivos(edicion):
    """Los archivos de la edicion, sin el script de entrada."""
    return [a for a in ediciones.archivos_de(_valida(edicion)) if a != ENTRADA]


def escribir_edicion_empaquetada(edicion, carpeta=None):
    """Escribe edicion.txt (una linea: la edicion) en build_ediciones/<edicion>/ y devuelve su ruta.
    Va DENTRO del .exe (app/edicion.txt): asi la edicion no depende de un archivo suelto junto al .exe."""
    ed = _valida(edicion)
    d = os.path.join(carpeta or os.path.join(_AQUI, "build_ediciones"), ed)
    os.makedirs(d, exist_ok=True)
    ruta = os.path.join(d, "edicion.txt")
    with open(ruta, "w", encoding="utf-8", newline="") as f:
        f.write(ed + "\r\n")
    return ruta


def argumentos_pyinstaller(edicion, sep=";"):
    """--hidden-import de cada .py y --add-data de cada archivo o carpeta de la edicion
    (mas el edicion.txt empaquetado, que se escribe aqui)."""
    args = []
    for a in archivos(edicion):
        if a.endswith(".py"):
            args += ["--hidden-import", a[:-3]]
    for x in EXTRAS_OCULTOS:
        args += ["--hidden-import", x]
    for a in archivos(edicion):
        destino = "app/" + a if os.path.isdir(os.path.join(_AQUI, a)) else "app"
        args += ["--add-data", "%s%s%s" % (a, sep, destino)]
    args += ["--add-data", "%s%sapp" % (os.path.relpath(escribir_edicion_empaquetada(edicion), _AQUI), sep)]
    return args


def para_spec(edicion):
    """(datas, hiddenimports) en la forma que pide un .spec de PyInstaller."""
    a = argumentos_pyinstaller(edicion, ";")
    datas = [tuple(x.split(";", 1)) for x in pares_de(a, "--add-data")]
    return datas, pares_de(a, "--hidden-import")


def pares_de(args, opcion):
    return [args[i + 1] for i, x in enumerate(args) if x == opcion and i + 1 < len(args)]


def faltan(edicion):
    return [a for a in archivos(edicion) + [ENTRADA] if not os.path.exists(os.path.join(_AQUI, a))]


def linea(edicion, sep=";"):
    """Las opciones en una sola linea de texto, con comillas donde hace falta (para el .bat)."""
    sal = []
    for x in argumentos_pyinstaller(edicion, sep):
        sal.append('"%s"' % x if (sep in x or " " in x) else x)
    return " ".join(sal)


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if not a:
        print(__doc__)
        return 2
    try:
        ed = _valida(a[0])
    except ValueError as ex:
        print(ex)
        return 2
    modo = a[1] if len(a) > 1 else "--linea"
    if modo == "--nombre":
        print(nombre_exe(ed))
    elif modo == "--faltan":
        for f in faltan(ed):
            print(f)
        return 1 if faltan(ed) else 0
    else:
        print(linea(ed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
