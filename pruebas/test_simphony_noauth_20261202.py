# -*- coding: utf-8 -*-
"""Buscar en las carpetas de no autorizados de Simphony (NoAuthorizedRequerimientosSAT / NoAuthorizedPayloads)."""
import os, sys, shutil, tempfile, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import satcom_dashboard as D


class NoAutorizados(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.req = os.path.join(self.t, "NoAuthorizedRequerimientosSAT")
        self.pay = os.path.join(self.t, "NoAuthorizedPayloads")
        os.makedirs(os.path.join(self.req, "2026-12-02"))
        os.makedirs(self.pay)
        with open(os.path.join(self.req, "2026-12-02", "r1.json"), "w") as f:
            f.write('{"checkNum": "4402", "error": "x"}')
        with open(os.path.join(self.pay, "p1.txt"), "w") as f:
            f.write("CHECK 9999")
        self.c = (self.req, self.pay, os.path.join(self.t, "no_existe"))

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def test_lista_y_busca(self):
        arch = D.archivos_simphony(self.c)
        self.assertEqual(len(arch), 2)
        self.assertTrue(all(D._es_simphony(a, self.c) for a in arch))
        h = D._hallado_simphony(arch[0] if "r1" in arch[0] else arch[1], "4402")
        self.assertIn("Requerimiento SAT", h["donde"])
        self.assertIsNone(D._hallado_simphony(os.path.join(self.pay, "p1.txt"), "4402"))

    def test_sin_carpetas(self):
        self.assertEqual(D.archivos_simphony((os.path.join(self.t, "nada"),)), [])
        self.assertFalse(D._es_simphony(os.path.join(self.t, "otro.json"), self.c))

    def test_buscar_numero_usa_rama_simphony(self):
        old = D.CARPETAS_SIMPHONY
        try:
            D.CARPETAS_SIMPHONY = self.c
            D._es_simphony.__defaults__ = (self.c,)
            res = D.buscar_numero("4402", D.archivos_simphony(self.c))
            self.assertEqual(len(res), 1)
            self.assertEqual(res[0]["tono"], "bad")
        finally:
            D.CARPETAS_SIMPHONY = old
            D._es_simphony.__defaults__ = (old,)


if __name__ == "__main__":
    unittest.main()
