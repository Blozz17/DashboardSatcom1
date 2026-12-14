# -*- coding: utf-8 -*-
"""Reproceso web 2.7 (11/12/2026): rangos al pegar números y «Solo descargar los DTO XML» (no corrige ni sube)."""
import os
import unittest

import _base
import reproceso_web as RW
from test_reproceso_web_sin_detalles_20261207 import ClienteFalso, DTO_CO_CON_LINEAS


class Rangos(unittest.TestCase):
    def nums(self, t):
        return [p["numero"] for p in RW.pedidos_de_texto(t)]

    def test_rango_corto(self):
        n = self.nums("244046..78")
        self.assertEqual(len(n), 33)
        self.assertEqual((n[0], n[-1]), ("244046", "244078"))

    def test_rango_con_prefijo_y_sueltos(self):
        p = RW.pedidos_de_texto("500, 001-002-000244046..48, 900")
        self.assertEqual([x["numero"] for x in p], ["500", "244046", "244047", "244048", "900"])
        self.assertEqual(p[1]["completo"], "001-002-000244046")

    def test_sin_rango_igual_que_antes(self):
        self.assertEqual(self.nums("2193\n27349 1234"), ["2193", "27349", "1234"])

    def test_rango_al_reves_da_error(self):
        with self.assertRaises(ValueError):
            RW.pedidos_de_texto("244078..244046")


class Cliente(ClienteFalso):
    def __init__(self, estado):
        super().__init__(DTO_CO_CON_LINEAS, "Timeout")
        self.estado = estado
        self.consultas_eventos = 0

    def buscar(self, numero, desde, hasta, completo="", fresco=False):
        return [dict(numero="009-ACTG-01-ACTG2193", estado=self.estado, id="263225338152995951", total="0",
                     cliente_id="", fecha="")]

    def eventos(self, id_comp):
        self.consultas_eventos += 1
        return []


class Descarga(unittest.TestCase):
    def correr(self, estado):
        cli = Cliente(estado)
        r = RW.procesar_pedido(cli, dict(numero="2193"), _base.temporal(), None, None, aplicar=True,
                               log=lambda *_: None, solo_descargar=True)
        return r, cli

    def test_baja_aunque_este_autorizado_y_no_sube(self):
        for estado in ("Error", "Autorizado"):
            r, cli = self.correr(estado)
            self.assertEqual(r["accion"], "descargado", estado)
            self.assertEqual(cli.subidas, 0)
            self.assertEqual(len(r["archivos"]), 1)
            self.assertTrue(r["archivos"][0].endswith(".xml"))
            with open(r["archivos"][0], encoding="utf-8") as f:
                self.assertIn("<Requerimiento>", f.read())
            self.assertEqual(cli.consultas_eventos, 0)

    def test_misma_carpeta_y_el_doctor_ignora_el_resumen(self):
        import doctor_tramas as DT
        carpeta = _base.temporal()
        for n, i in (("2193", "111"), ("2194", "222")):
            cli = Cliente("Error")
            cli.buscar = lambda *a, i=i, n=n, **k: [dict(numero="009-ACTG-01-ACTG" + n, estado="Error", id=i, total="0",
                                                         cliente_id="", fecha="")]
            RW.procesar_pedido(cli, dict(numero=n), carpeta, None, None, log=lambda *_: None, solo_descargar=True)
        with open(os.path.join(carpeta, "_resumen_descarga.txt"), "w", encoding="utf-8") as f:
            f.write("resumen")
        with open(os.path.join(carpeta, "resumen.txt"), "w", encoding="utf-8") as f:
            f.write("resumen")
        xmls = [f for f in os.listdir(carpeta) if f.endswith(".xml")]
        self.assertEqual(len(xmls), 2)
        self.assertEqual(sorted(os.path.basename(a) for a in DT.archivos_de([carpeta])), sorted(xmls))

    def test_no_aparece(self):
        cli = Cliente("Error")
        cli.buscar = lambda *a, **k: []
        cli.ultima = {}
        r = RW.procesar_pedido(cli, dict(numero="2193"), _base.temporal(), None, None, log=lambda *_: None,
                               solo_descargar=True)
        self.assertEqual(r["accion"], "omitido")


if __name__ == "__main__":
    unittest.main()
