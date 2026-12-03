# -*- coding: utf-8 -*-
"""Kit web 0.1 (03/12/2026): armar_kit.py arma SatcomKit.html con las reglas sacadas de Python.
(La lógica JS se compara con la brújula en el navegador: botón «Autoprueba» de la página.)"""
import io
import json
import os
import re
import unittest

import _base

import importlib.util

RUTA = os.path.join(_base.HERRAMIENTAS, "kit_web", "armar_kit.py")


def cargar():
    spec = importlib.util.spec_from_file_location("armar_kit", RUTA)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class ArmarKit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.K = cargar()
        cls.d = cls.K.datos()

    def test_regex_python_a_js(self):
        self.assertEqual(self.K.rx("(?s)^(?!.*x).*y"), {"s": "^(?!.*x).*y", "f": "is"})
        with self.assertRaises(ValueError):
            self.K.rx(r"(?P<n>\d+)")

    def test_datos_completos(self):
        d = self.d
        self.assertGreaterEqual(len(d["pruebas"]), 15)
        self.assertIn("EC|timeout|False|True|bd", d["regla"])
        self.assertEqual(d["regla"]["EC|timeout|False|True|bd"][0], "mismo")
        self.assertEqual(d["regla"]["CR|rechazo|True|True|bd"][0], "reemision_cr")
        self.assertTrue(any(m[4] for m in d["mensajes"]) and any(not m[4] for m in d["mensajes"]))
        json.dumps(d, ensure_ascii=False)

    def test_sin_claves_en_los_datos(self):
        t = json.dumps(self.d, ensure_ascii=False)
        self.assertNotRegex(t, r"(?i)password\s*=\s*\w|pwd\s*=\s*\w")
        self.assertEqual(len(self.d["acceso"]["huella"]), 64)      # solo la huella PBKDF2, nunca la clave

    def test_plantilla_sin_marcadores_al_armar(self):
        plantilla = io.open(self.K.PLANTILLA, encoding="utf-8").read()
        for m in ("/*@@DATOS@@*/null", "/*@@DESOFUSCAR@@*/", "@@VERSION@@", "@@ARMADO@@"):
            self.assertIn(m, plantilla)
        self.assertIn("const Inflate", self.K.codigo_desofuscar())
        self.assertIn("async function desofuscar", self.K.codigo_desofuscar())

    def test_consultas_ascii_y_solo_lectura(self):
        plantilla = io.open(self.K.PLANTILLA, encoding="utf-8").read()
        sqls = re.findall(r"sql: (?:v|\(\)) => `(.*?)` \}", plantilla, re.S)
        self.assertGreaterEqual(len(sqls), 6)
        for s in sqls:
            self.assertTrue(all(ord(c) < 128 for c in s), s[:60])
            self.assertNotRegex(s, r"(?i)\b(update|delete|insert|merge|drop|alter|truncate)\b", s[:60])


if __name__ == "__main__":
    unittest.main()
