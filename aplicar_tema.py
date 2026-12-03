#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
aplicar_tema.py - Conecta un script de SatcomLa (por defecto flip_rx.py) al tema compartido
satcom_theme.py, sin tocar nada mas del archivo.

Hace 3 cambios, cada uno marcado con el comentario "# nuevo: tema compartido":
  1. Despues del bloque QSS = \"\"\"...\"\"\": importa satcom_theme y toma sus colores y fuentes.
  2. Antes de app.setStyleSheet(hoja): carga las fuentes y arma la hoja con el tema.
  3. Despues de v = Ventana(...): etiquetas en mayusculas y halo del boton principal.

Antes de escribir guarda una copia (flip_rx.py.antes_tema) y revisa que el resultado compile.
Si satcom_theme.py no esta junto al script, el script sigue funcionando con su tema de siempre.

Uso:
    python aplicar_tema.py                 parchea flip_rx.py de esta carpeta
    python aplicar_tema.py otro_script.py
    python aplicar_tema.py --revisar       solo dice que cambiaria, sin escribir
"""
import os
import re
import shutil
import sys

MARCA = "import satcom_theme as ST"

BLOQUE_IMPORT = '''
# Tema compartido Midnight Gold: si satcom_theme.py esta junto a este archivo, manda sobre lo de arriba
try:                                                     # nuevo: tema compartido
    import satcom_theme as ST
    {destino} = {origen}
except ImportError:                                      # sin el tema: queda el negro y dorado de arriba
    ST = None
'''


def parchear(texto):
    """Devuelve (texto_nuevo, [cambios]). ValueError si no encuentra donde poner algo."""
    if MARCA in texto:
        raise ValueError("ya tiene el tema compartido; no hay nada que hacer")
    cambios = []

    # 1. import despues del primer QSS = """ ... """ de nivel de modulo
    m = re.search(r'^QSS = """.*?^"""[ \t]*\n', texto, re.S | re.M)
    if not m:
        raise ValueError('no encontre el bloque QSS = """...""" del tema')
    nombres = [n for n in ("TEMA", "OSCURO", "CLARO", "F_DISPLAY", "F_TEXTO", "F_MONO")
               if re.search(r"^%s\s*=" % n, texto[:m.end()], re.M)]
    if not any(n in nombres for n in ("TEMA", "OSCURO")):
        raise ValueError("no encontre la paleta (TEMA = dict(...)) antes del QSS")
    bloque = BLOQUE_IMPORT.format(destino=", ".join(nombres), origen=", ".join("ST." + n for n in nombres))
    texto = texto[:m.end()] + bloque + texto[m.end():]
    cambios.append("import del tema despues del QSS (%s)" % ", ".join(nombres))

    # 2. antes de app.setStyleSheet(hoja)
    m = re.search(r"^([ \t]*)app\.setStyleSheet\(hoja\)[ \t]*\n", texto, re.M)
    if not m:
        raise ValueError("no encontre app.setStyleSheet(hoja)")
    sang = m.group(1)
    previo = texto[:m.start()]
    tema = "T" if re.search(r"^[ \t]*T = TEMA\b", previo, re.M) else "TEMA"
    ins = ("{s}if ST:                                               # nuevo: tema compartido\n"
           "{s}    ST.preparar(app)\n"
           "{s}    hoja = ST.hoja(QSS, {t})\n").format(s=sang, t=tema)
    texto = texto[:m.start()] + ins + texto[m.start():]
    cambios.append("hoja y fuentes del tema antes de app.setStyleSheet(hoja)")

    # 3. despues de la primera ventana creada despues del setStyleSheet
    m = re.compile(r"^([ \t]*)(\w+) = Ventana\(.*\)[ \t]*\n", re.M).search(texto, m.start())
    if m:
        ins = "{s}if ST:                                               # nuevo: tema compartido\n" \
              "{s}    ST.pulir({v})\n".format(s=m.group(1), v=m.group(2))
        texto = texto[:m.end()] + ins + texto[m.end():]
        cambios.append("ST.pulir(%s) despues de crear la ventana" % m.group(2))
    else:
        cambios.append("AVISO: no encontre '= Ventana(...)': sin mayusculas en etiquetas ni halo (lo demas funciona)")
    return texto, cambios


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    revisar = "--revisar" in args
    args = [a for a in args if a != "--revisar"]
    ruta = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "flip_rx.py")
    if not os.path.isfile(ruta):
        print("No encuentro %s" % ruta)
        return 1
    with open(ruta, "rb") as f:
        crlf = b"\r\n" in f.read(4096)                  # respeta los saltos de linea de Windows
    with open(ruta, encoding="utf-8") as f:
        original = f.read()
    try:
        nuevo, cambios = parchear(original)
        compile(nuevo, ruta, "exec")
    except ValueError as ex:
        print("%s: %s" % (os.path.basename(ruta), ex))
        return 1
    except SyntaxError as ex:
        print("El resultado no compila (%s); no se toco el archivo." % ex)
        return 1
    print("%s:" % os.path.basename(ruta))
    for c in cambios:
        print("  - " + c)
    if revisar:
        print("Modo revisar: no se escribio nada.")
        return 0
    copia = ruta + ".antes_tema"
    shutil.copy2(ruta, copia)
    with open(ruta, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as f:
        f.write(nuevo)
    print("Listo. Copia del original en %s" % os.path.basename(copia))
    if not os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(ruta)), "satcom_theme.py")):
        print("Ojo: satcom_theme.py no esta en esa carpeta; el script seguira con su tema de siempre.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
