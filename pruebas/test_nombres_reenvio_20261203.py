# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): «Reprocesos» → «Reenviar XML sueltos» y «Reprocesador de tramas» → «Reenviar desde la BD o el
log» (solo el nombre visible; claves y scripts iguales)."""
import unittest

import _base  # noqa: F401
import satcom_dashboard as D


class Nombres(unittest.TestCase):
    def test_nombres_y_claves(self):
        por = {m["clave"]: m for m in D.MODULOS}
        self.assertEqual((por["reprocesos"]["nombre"], por["reprocesos"]["script"]),
                         ("Reenviar XML sueltos", "reproceso_comprobantes.py"))
        self.assertEqual((por["reprocesador"]["nombre"], por["reprocesador"]["script"]),
                         ("Reenviar desde la BD o el log", "reprocesador_tramas.py"))
        self.assertIn("XML", por["reprocesos"]["corta"])
        self.assertIn("BD", por["reprocesador"]["corta"])

    def test_bitacora_vieja_sigue_reconocida(self):
        self.assertEqual(D.NOMBRES_ANTES["Reprocesos"], "reprocesos")
        self.assertEqual(D.NOMBRES_ANTES["Reprocesador de tramas"], "reprocesador")


if __name__ == "__main__":
    unittest.main()
