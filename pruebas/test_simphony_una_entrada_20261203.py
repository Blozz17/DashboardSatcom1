# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): en el sistema Simphony una sola entrada para reenviar; «Reenvío Simphony» queda como
«avanzado» (Ctrl+K y el botón «Reenvío avanzado…» del Reprocesador Simphony)."""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import satcom_dashboard as D
import reprocesador_simphony as RS


class UnaEntrada(unittest.TestCase):
    def test_simphony_sin_dos_reenvios(self):
        claves = [m["clave"] for m in D.de_sistema(D.MODULOS, "simphony")]
        self.assertIn("reprocesador_simphony", claves)
        self.assertNotIn("reenvio_simphony", claves)
        for k in D.SISTEMAS:
            self.assertNotIn("reenvio_simphony", [m["clave"] for m in D.de_sistema(D.MODULOS, k)])

    def test_orden_reenvio_avanzado(self):
        self.assertEqual(RS.orden_reenvio_avanzado_numeros("", [dict(cheque="124"), dict(cheque="125"), dict(cheque="124")]),
                         "124,125")
        self.assertEqual(RS.orden_reenvio_avanzado_numeros("TF:9, 77\n78", []), "TF:9,77,78")
        self.assertEqual(RS.orden_reenvio_avanzado("r.py", "1,2")[-3:], ["r.py", "--ventana-con", "1,2"])
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertEqual(RS.orden_reenvio_avanzado("r.py", "1")[1:3], ["--ejecutar", "r.py"])

    def test_paleta_sigue_encontrando_reenvio(self):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("sin PySide6")
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        copia = open(bit, "rb").read() if os.path.isfile(bit) else None
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS")}
        os.environ["SATCOM_PORTABLE"], os.environ["SATCOM_DATOS"] = "1", _base.temporal()   # ajustes en un .ini temporal
        try:
            _app, v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)   # esta ventana (ajustes .ini)
            cmds = [c for c, _ in v.comandos()]
            self.assertTrue(any(c.startswith("Abrir Reenvío Simphony (avanzado)") for c in cmds))
            v.abrir_sistema("simphony")
            self.assertNotIn("reenvio_simphony", [b.property("clave") for b in v.sis_botones])
            v.close()
        finally:
            for k, x in antes.items():
                if x is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = x
            if copia is not None and open(bit, "rb").read() != copia:
                open(bit, "wb").write(copia)


if __name__ == "__main__":
    unittest.main()
