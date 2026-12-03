# -*- coding: utf-8 -*-
"""02/12/2026 (Julian): el inicio del dashboard por sistema («¿De qué quieres trabajar hoy?») y sin «Más»."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import satcom_dashboard as D


class Sistemas(unittest.TestCase):
    def test_toda_herramienta_tiene_sistema(self):
        for m in D.MODULOS:
            self.assertTrue(m.get("sistemas"), m["clave"])
            self.assertTrue(all(s in D.SISTEMAS for s in m["sistemas"]), m["clave"])

    def test_pendientes_y_brujula_en_todos_y_primero(self):
        for k in D.SISTEMAS:
            lista = D.de_sistema(D.MODULOS, k)
            self.assertEqual([m["clave"] for m in lista[:2]], ["pendientes", "brujula"], k)

    def test_ningun_sistema_vacio(self):
        for k in D.SISTEMAS:
            propias = [m for m in D.de_sistema(D.MODULOS, k) if m["clave"] not in D.PARA_TODOS]
            self.assertTrue(propias, k)

    def test_modulos_json_sin_sistema_va_a_servidor(self):
        import json
        d = _base.temporal()
        with open(os.path.join(d, "modulos.json"), "w", encoding="utf-8") as f:
            json.dump([{"clave": "extra", "script": "extra.py", "nombre": "Extra"},
                       {"clave": "extra2", "script": "x.py", "sistemas": ["simphony", "nada"]}], f)
        D.cargar_modulos(d)
        por = {m["clave"]: m for m in D.cargar_modulos.todos}
        self.assertEqual(por["extra"]["sistemas"], ("servidor",))
        self.assertEqual(por["extra2"]["sistemas"], ("simphony",))

    def test_inicio_sin_mas_y_con_sistemas(self):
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
            self.assertNotIn("mas", v.tarjetas)
            self.assertEqual([m["sistema"] for m in v.sis_mods], list(D.SISTEMAS))
            self.assertIn("pendientes", v.tarjetas)
            v.abrir_sistema("micros")
            self.assertTrue(v.vista_sis.isVisibleTo(v))
            self.assertIn("micros_carga", [b.property("clave") for b in v.sis_botones])
            v._escape()
            self.assertIsNone(v.sistema_abierto)
            v.abrir(next(m for m in v.modulos if m.get("especial") == "mas"))     # lo que abría «Más» va al inicio
            self.assertFalse(v.vista_sis.isVisibleTo(v))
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
