# -*- coding: utf-8 -*-
"""Comun a las pruebas: pone la carpeta de las herramientas en el path y da una carpeta temporal."""
import os
import sys
import tempfile

AQUI = os.path.dirname(os.path.abspath(__file__))
HERRAMIENTAS = os.path.dirname(AQUI)
if HERRAMIENTAS not in sys.path:
    sys.path.insert(0, HERRAMIENTAS)


def temporal():
    return tempfile.mkdtemp(prefix="satcom_pruebas_")
