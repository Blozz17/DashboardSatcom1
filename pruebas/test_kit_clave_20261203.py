# -*- coding: utf-8 -*-
"""Kit 0.2.1 (03/12/2026, Julian: «no me deja escribir nada» en la clave): un manejador on<tecla> que devuelve false
cancela la tecla. Ningún onkeydown/onkeypress de la plantilla puede ser «e => cond && accion()»."""
import io
import os
import re
import unittest

import _base

PLANTILLA = os.path.join(_base.HERRAMIENTAS, "kit_web", "plantilla_kit.html")


class KitClave(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = io.open(PLANTILLA, encoding="utf-8").read()

    def test_teclas_no_se_cancelan(self):
        self.assertNotRegex(self.t, r"\.on(keydown|keypress)\s*=\s*\w+\s*=>\s*[^{]")
        self.assertIn('addEventListener("keydown", e => { if (e.key === "Enter") entrar(); })', self.t)

    def test_almacenamiento_opcional(self):
        for m in re.finditer(r"sessionStorage\.\w+\(", self.t):
            antes = self.t[max(0, m.start() - 60):m.start()]
            self.assertIn("try", antes, self.t[m.start() - 60:m.end() + 20])

    def test_plantilla_abierta_directo_avisa(self):
        self.assertIn("Este archivo es la PLANTILLA, no el Kit", self.t)


if __name__ == "__main__":
    unittest.main()
