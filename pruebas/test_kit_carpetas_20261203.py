# -*- coding: utf-8 -*-
"""Kit web 0.2 (03/12/2026, Julian: en los Marriott no dejan correr PowerShell): pestaña «Carpetas (Simphony)» que lee
en el navegador los XML de NoAuthorized* y cruza la lista del cliente. La lógica JS se probó en el navegador; aquí se
revisa que la plantilla la traiga, que no mande nada fuera y que use las mismas etiquetas que el PowerShell del CAPS."""
import io
import os
import re
import sys
import unittest

import _base

sys.path.insert(0, _base.HERRAMIENTAS)
import reprocesador_simphony as RS  # noqa: E402

PLANTILLA = os.path.join(_base.HERRAMIENTAS, "kit_web", "plantilla_kit.html")


class KitCarpetas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = io.open(PLANTILLA, encoding="utf-8").read()

    def test_pestana_y_funciones(self):
        self.assertIn('data-p="carpetas"', self.t)
        self.assertIn('id="p_carpetas"', self.t)
        self.assertIn("webkitdirectory", self.t)
        for fn in ("function leerDocSimphony", "function unirPares", "function comoCoincide", "function cruzarLista",
                   "async function correrCarpetas", "iniciarCarpetas();"):
            self.assertIn(fn, self.t)

    def test_no_envia_nada(self):
        for peligro in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "<form"):
            self.assertNotIn(peligro, self.t)

    def test_mismas_etiquetas_que_el_powershell(self):
        ps = RS.ps_buscar_no_autorizados("1")
        for etq in ("cheque", "factura", "ultimos digitos", "nombre del archivo", "dentro del XML"):
            self.assertIn("'%s'" % etq, ps)
            self.assertIn('"%s"' % etq, self.t)
        for campo in ("CheckNum=", "CheckTotalDue", "CurrentDateTime", "NumeroDocumento", "TotalComprobante"):
            self.assertIn(campo, ps)
            self.assertIn(campo, self.t)

    def test_version_del_kit(self):
        txt = io.open(os.path.join(_base.HERRAMIENTAS, "kit_web", "armar_kit.py"), encoding="utf-8").read()
        self.assertTrue(re.search(r'VERSION_KIT = "0\.(\d+)"', txt) and int(re.search(r'VERSION_KIT = "0\.(\d+)"', txt).group(1)) >= 2)


if __name__ == "__main__":
    unittest.main()
