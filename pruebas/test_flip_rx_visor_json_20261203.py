# -*- coding: utf-8 -*-
"""03/12/2026 (n33): Extractor RX 1.24 con el botón «JSON a pantalla completa» (visor_json) y el registro del
Diagnóstico de SP en el dashboard (tarjeta Servidor y Ctrl+K). Sin BD, sin red."""
import unittest

import _base  # noqa: F401
import flip_rx as FR


class TituloVisor(unittest.TestCase):
    def test_titulo(self):
        self.assertEqual(FR.titulo_visor({"folio": "1660570", "bill": "37325"}), "RX folio 1660570 / bill 37325")
        self.assertEqual(FR.titulo_visor({"folio": "", "bill": "37325"}), "RX bill 37325")
        self.assertEqual(FR.titulo_visor({}), "RX folio")

    def test_version(self):
        self.assertEqual(FR.VERSION, "1.25")
        self.assertIn("JSON a pantalla completa", open(FR.__file__, encoding="utf-8").read())


class Registro(unittest.TestCase):
    def test_dashboard_servidor_y_paleta(self):
        import satcom_dashboard as D
        m = next(x for x in D.MODULOS if x["clave"] == "diagnostico_sp")
        self.assertEqual(m["script"], "diagnostico_sp.py")
        self.assertEqual(m["args"], [])
        self.assertIn("Consumidor Final", m["corta"])
        self.assertFalse(m.get("oculto"))
        self.assertIn("diagnostico_sp", [x["clave"] for x in D.de_sistema(D.MODULOS, "servidor")])

    def test_empaquetado(self):
        import os
        raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for nombre in ("SatcomHerramientas.spec", "satcom_app.py", "Construir exe.bat"):
            with open(os.path.join(raiz, nombre), encoding="utf-8", errors="replace") as f:
                t = f.read()
            for mod in ("diagnostico_sp", "visor_json"):
                self.assertIn(mod, t, nombre)


if __name__ == "__main__":
    unittest.main()
