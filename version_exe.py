# -*- coding: utf-8 -*-
"""version_exe.py - Pone en version_satcom.txt la version del dashboard (VERSION de satcom_dashboard.py),
para que Propiedades > Detalles del .exe muestre la version real. Lo llama "Construir exe.bat" antes de armar.
nuevo v3.3: antes version_satcom.txt se quedaba en 1.1.0.0 aunque el dashboard fuera 3.x.
Uso: python version_exe.py   (en la carpeta de las herramientas)
"""
import os
import re
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))


def version_dashboard(ruta=os.path.join(AQUI, "satcom_dashboard.py")):
    m = re.search(r'^VERSION\s*=\s*"([\d.]+)"', open(ruta, encoding="utf-8").read(), re.M)
    if not m:
        raise SystemExit("No encuentro VERSION en %s" % ruta)
    partes = [int(x) for x in m.group(1).split(".")][:4]
    return tuple(partes + [0] * (4 - len(partes)))


def poner(ruta=os.path.join(AQUI, "version_satcom.txt"), v=None):
    v = v or version_dashboard()
    texto = open(ruta, encoding="utf-8").read()
    tupla, cadena = "(%d, %d, %d, %d)" % v, "%d.%d.%d.%d" % v
    texto = re.sub(r"(filevers|prodvers)=\([\d, ]+\)", lambda m: "%s=%s" % (m.group(1), tupla), texto)
    texto = re.sub(r"(StringStruct\('(?:FileVersion|ProductVersion)', ')[\d.]+('\))", r"\g<1>%s\2" % cadena, texto)
    with open(ruta, "w", encoding="utf-8", newline="") as f:
        f.write(texto)
    return cadena


if __name__ == "__main__":
    print("version_satcom.txt ->", poner())
    sys.exit(0)
