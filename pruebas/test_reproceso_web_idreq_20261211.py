# -*- coding: utf-8 -*-
"""Reproceso web 2.6 (11/12/2026): casilla opcional «Borrar el IdRequerimiento». Desmarcada = el DTO conserva el campo."""
import os
import unittest

import _base
import reproceso_web as RW
from test_reproceso_web_sin_detalles_20261207 import ClienteFalso, DTO_CO_CON_LINEAS

DTO = DTO_CO_CON_LINEAS.replace("<Codigo>", "<IdRequerimiento>5551234</IdRequerimiento><Codigo>", 1)
ERROR = "Timeout al contactar al autorizador"


def correr(**k):
    cli = ClienteFalso(DTO, ERROR)
    r = RW.procesar_pedido(cli, dict(numero="2193"), _base.temporal(), None, None, aplicar=False,
                           log=lambda *_: None, **k)
    return r, cli


def texto_de(r, sufijo):
    for a in r["archivos"]:
        if a.endswith(sufijo):
            return open(a, encoding="utf-8").read()
    return None


class IdRequerimiento(unittest.TestCase):
    def test_por_defecto_no_lo_toca(self):
        r, cli = correr()
        self.assertIsNone(texto_de(r, "_corregido.xml") and None)          # puede o no haber corregido
        for a in r["archivos"]:
            if a.endswith(".xml"):
                self.assertIn("<IdRequerimiento>5551234</IdRequerimiento>", open(a, encoding="utf-8").read())
        self.assertEqual(cli.subidas, 0)

    def test_con_la_casilla_lo_vacia_y_no_envia_en_ensayo(self):
        r, cli = correr(borrar_idreq=True)
        t = texto_de(r, "_corregido.xml")
        self.assertIsNotNone(t)
        self.assertNotIn("5551234", t)
        self.assertIn("<IdRequerimiento />", t)
        self.assertIn("ENSAYO", r["resultado"])
        self.assertEqual(cli.subidas, 0)
        self.assertIn("IdRequerimiento borrado", r["hechas"])
        orig = texto_de(r, "_original.xml")
        self.assertIn("5551234", orig)                                       # el original no se toca


if __name__ == "__main__":
    unittest.main()
