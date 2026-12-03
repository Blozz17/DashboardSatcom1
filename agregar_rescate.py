#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
agregar_rescate.py - Agrega el módulo Rescate FTP (rescate_ftp.py) como módulo de fábrica
del dashboard: tarjeta con tecla 7 e icono propio (carpeta con lupa).

Ponlo en la misma carpeta que satcom_dashboard.py y córrelo una vez:
    python agregar_rescate.py

- Respalda satcom_dashboard.py como satcom_dashboard.py.bak_fecha_hora antes de tocarlo.
- Si ya está agregado, no hace nada.
- Si modulos.json tiene la entrada "rescate" (de la prueba anterior), la quita para que no
  reemplace la de fábrica; si era la única, renombra modulos.json a .bak.
"""
import json
import os
import re
import shutil
import sys
from datetime import datetime

CARPETA = os.path.dirname(os.path.abspath(sys.argv[0] or __file__))
DASH = os.path.join(CARPETA, "satcom_dashboard.py")

MODULO = '''    dict(clave="rescate", nombre="Rescate FTP", icono="rescate", tecla="7",                  # v2.8: nuevo módulo
         script="rescate_ftp.py", args=[],
         descripcion="Arma el script PowerShell que ubica archivos en el FTP de mySatcom por fechas o documentos "
                     "y los junta en una carpeta de Descargas."),
'''

ICONO = '''            elif tipo == "rescate":                      # v2.8: carpeta con lupa (Rescate FTP)
                car = QPainterPath()
                car.moveTo(-15, 12)
                car.lineTo(-15, -11)
                car.lineTo(-6, -11)
                car.lineTo(-3, -7)
                car.lineTo(15, -7)
                car.lineTo(15, 12)
                car.closeSubpath()
                p.drawPath(car)
                p.setPen(QPen(C("accent_hover"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawEllipse(QPointF(1, 2), 5.5, 5.5)
                p.drawLine(QPointF(5, 6), QPointF(9.5, 10.5))
'''


def parchar(texto):
    """Devuelve (texto_nuevo, cambios). Lanza ValueError si no encuentra dónde poner algo."""
    if 'clave="rescate"' in texto:
        return texto, []
    cambios = []
    # 1. tarjeta: justo antes del cierre de MODULOS
    m = re.search(r"^MODULOS = \[\n.*?^\]\n", texto, re.S | re.M)
    if not m:
        raise ValueError("no encuentro la lista MODULOS")
    fin = m.end() - 2                                    # posición del "]" final
    texto = texto[:fin] + MODULO + texto[fin:]
    cambios.append("tarjeta Rescate FTP (tecla 7)")
    # 2. icono: antes del icono genérico (el "else:" que pinta los puntos)
    m = re.search(r"^            else:\n                p\.setBrush\(C\(\"accent\"\)\)\n                p\.setPen\(Qt\.PenStyle\.NoPen\)\n"
                  r"                for x in \(-9, 0, 9\):", texto, re.M)
    if not m:
        raise ValueError("no encuentro el icono genérico en Tarjeta._icono")
    texto = texto[:m.start()] + ICONO + texto[m.start():]
    cambios.append("icono carpeta con lupa")
    # 3. versión
    texto, n = re.subn(r'^VERSION = "[^"]*".*$', 'VERSION = "2.8"                                          '
                                                  '# cambio: módulo Rescate FTP', texto, count=1, flags=re.M)
    if n:
        cambios.append("VERSION 2.8")
    # 4. lista del docstring (si está)
    texto, n = re.subn(r"^(    Auditoria de logs  flip_rx\.py --modo auditoria\n)",
                       r"\1    Rescate FTP        rescate_ftp.py\n", texto, count=1, flags=re.M)
    if n:
        cambios.append("docstring")
    return texto, cambios


def limpiar_modulos_json():
    ruta = os.path.join(CARPETA, "modulos.json")
    if not os.path.isfile(ruta):
        return ""
    try:
        datos = json.load(open(ruta, encoding="utf-8-sig"))
    except (ValueError, OSError) as ex:
        return "modulos.json no se pudo leer (%s): revísalo a mano" % ex
    if not isinstance(datos, list):
        return ""
    resto = [e for e in datos if not (isinstance(e, dict) and e.get("clave") == "rescate")]
    if len(resto) == len(datos):
        return ""
    if not resto:
        os.replace(ruta, ruta + ".bak")
        return "modulos.json solo tenía Rescate FTP: quedó como modulos.json.bak"
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(resto, f, ensure_ascii=False, indent=2)
    return "quité la entrada rescate de modulos.json"


def main():
    if not os.path.isfile(DASH):
        print("No encuentro satcom_dashboard.py en %s" % CARPETA)
        return 1
    texto = open(DASH, encoding="utf-8").read()
    try:
        nuevo, cambios = parchar(texto)
        compile(nuevo, DASH, "exec")                     # que siga siendo Python válido antes de guardar
    except (ValueError, SyntaxError) as ex:
        print("No se aplicó nada: %s" % ex)
        return 1
    if not cambios:
        print("Rescate FTP ya estaba en el dashboard.")
    else:
        respaldo = DASH + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M")
        shutil.copy2(DASH, respaldo)
        with open(DASH, "w", encoding="utf-8", newline="") as f:
            f.write(nuevo)
        print("Listo: " + ", ".join(cambios))
        print("Respaldo: " + respaldo)
    nota = limpiar_modulos_json()
    if nota:
        print(nota)
    if not os.path.isfile(os.path.join(CARPETA, "rescate_ftp.py")):
        print("Ojo: falta rescate_ftp.py en esta carpeta; la tarjeta saldrá como 'Falta el archivo'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
