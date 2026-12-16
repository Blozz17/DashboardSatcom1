# -*- coding: utf-8 -*-
"""Lanzadores por edicion para abrir el dashboard desde el codigo con doble clic."""
import os
import re
import subprocess
import sys
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _leer(nombre):
    with open(os.path.join(RAIZ, nombre), encoding="ascii") as f:
        return f.read()


class Lanzadores(unittest.TestCase):
    def test_el_parametro_existe_y_valida(self):
        t = _leer("Abrir dashboard.bat")
        self.assertIn('/edicion', t)
        self.assertIn('set "SATCOM_EDICION=escritorio"', t)
        self.assertIn('set "SATCOM_EDICION=servidor"', t)
        self.assertIn("setlocal", t)                         # la variable no sobrevive al proceso del .bat
        self.assertRegex(t, r"Edicion no valida")
        self.assertLess(t.index("/edicion"), t.index("pythonw"))   # se fija antes de lanzar Python

    def test_sin_opcion_no_fija_nada(self):
        t = _leer("Abrir dashboard.bat")
        fuera = t.split('if /i "%~1"=="/edicion"')[0]
        self.assertNotIn("set SATCOM_EDICION", fuera.replace('"', ""))      # antes de la rama /edicion no se fija nada

    def test_los_dos_atajos_apuntan_a_su_edicion(self):
        for nombre, ed in (("Abrir dashboard Escritorio.bat", "escritorio"), ("Abrir dashboard Servidor.bat", "servidor")):
            t = _leer(nombre)
            self.assertRegex(t, r'call "%~dp0Abrir dashboard\.bat" /edicion ' + ed + r'\s*$')
            otra = "servidor" if ed == "escritorio" else "escritorio"
            self.assertNotRegex(t, "/edicion " + otra)

    def test_los_bat_son_ascii_y_crlf(self):
        for n in ("Abrir dashboard.bat", "Abrir dashboard Escritorio.bat", "Abrir dashboard Servidor.bat"):
            b = open(os.path.join(RAIZ, n), "rb").read()
            b.decode("ascii")
            self.assertEqual(b.count(b"\n"), b.count(b"\r\n"), n)

    @unittest.skipUnless(sys.platform.startswith("win"), "los .bat solo corren en Windows")
    def test_valor_invalido_avisa_y_no_abre(self):
        r = subprocess.run(["cmd", "/c", os.path.join(RAIZ, "Abrir dashboard.bat"), "/edicion", "cualquiera"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, cwd=RAIZ)
        salida = (r.stdout + r.stderr).decode("cp850", "replace")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Edicion no valida", salida)

    @unittest.skipUnless(sys.platform.startswith("win"), "los .bat solo corren en Windows")
    def test_valores_validos_pasan_la_validacion(self):
        # sin Python en el PATH el .bat se detiene DESPUES de validar: asi se prueba el analisis sin abrir la ventana
        env = dict(os.environ, PATH=os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"))
        if any(os.path.isfile(os.path.join(env["PATH"], x)) for x in ("py.exe", "python.exe", "pyw.exe", "pythonw.exe")):
            self.skipTest("hay Python en System32: el .bat abriria la ventana")
        for ed in ("escritorio", "SERVIDOR"):
            r = subprocess.run(["cmd", "/c", os.path.join(RAIZ, "Abrir dashboard.bat"), "/edicion", ed],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=60, cwd=RAIZ, env=env)
            salida = (r.stdout + r.stderr).decode("cp850", "replace")
            self.assertNotIn("Edicion no valida", salida, ed)


if __name__ == "__main__":
    unittest.main()
