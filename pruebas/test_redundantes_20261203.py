# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): Chequeo del servidor, Conciliador y Auditoría de logs vuelven a ocultarse en la vista de
sistemas (van dentro de Salud del servidor y de Buscar folio); siguen en Ctrl+K y conservan su sistema."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import satcom_dashboard as D

OCULTAS = {"pulso": "servidor", "conciliador": "servidor", "auditoria": "opera"}


class Redundantes(unittest.TestCase):
    def test_fuera_de_la_vista_con_su_sistema(self):
        por = {m["clave"]: m for m in D.MODULOS}
        for clave, sistema in OCULTAS.items():
            self.assertIn(sistema, por[clave]["sistemas"])
            self.assertTrue(por[clave].get("solo_paleta"))
            for k in D.SISTEMAS:
                self.assertNotIn(clave, [m["clave"] for m in D.de_sistema(D.MODULOS, k)])
        self.assertIn("diagnostico", [m["clave"] for m in D.de_sistema(D.MODULOS, "servidor")])
        self.assertIn("rx", [m["clave"] for m in D.de_sistema(D.MODULOS, "opera")])
        for clave in ("reprocesos", "reprocesador"):                   # esos dos no se tocan todavía
            self.assertIn(clave, [m["clave"] for m in D.de_sistema(D.MODULOS, "opera")])

    def test_siguen_en_la_paleta(self):
        try:
            from PySide6.QtWidgets import QApplication  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        copia = open(bit, "rb").read() if os.path.isfile(bit) else None
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS")}
        os.environ["SATCOM_PORTABLE"], os.environ["SATCOM_DATOS"] = "1", _base.temporal()   # ajustes en un .ini temporal
        try:
            _app, v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)
            cmds = [c for c, _ in v.comandos()]
            for texto in ("Chequeo del servidor · va en Salud del servidor", "Conciliador de consecutivos · va en Salud",
                          "Auditoría de logs · va en Buscar folio"):
                self.assertTrue(any(c.startswith("Abrir " + texto) for c in cmds), texto)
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
