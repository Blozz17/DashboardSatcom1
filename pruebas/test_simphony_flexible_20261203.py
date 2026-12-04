# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): la búsqueda en las carpetas de Simphony no debe ser tan rigurosa: el número a veces viene con
prefijo pegado (FE100006) y a veces solo (100006, 0000100006). Reprocesador Simphony 1.12.5, PowerShell y Kit 0.4."""
import io
import os
import unittest

import _base
import reprocesador_simphony as R

REQ7 = {"tipo": "requerimiento", "cheque": "11785", "numero": "0000000007"}
REQ_FE = {"tipo": "requerimiento", "cheque": "99004", "numero": "FE100006"}
REQ_SOLO = {"tipo": "requerimiento", "cheque": "500", "numero": "100009"}


class Flexible(unittest.TestCase):
    def c(self, aguja, info, archivo="x.xml"):
        return R.como_coincide(aguja, info, archivo)

    def test_prefijo_en_la_busqueda_y_no_en_el_archivo(self):
        self.assertEqual(self.c("FE100009", REQ_SOLO), "numero")
        self.assertEqual(self.c("FE-0000000007", REQ7), "numero")
        self.assertEqual(self.c("FE0000000007", REQ7), "numero")

    def test_solo_numero_y_el_archivo_con_prefijo(self):
        self.assertEqual(self.c("100006", REQ_FE), "factura")
        self.assertEqual(self.c("0000100006", REQ_FE), "numero")

    def test_cheque_con_ceros_o_prefijo(self):
        self.assertEqual(self.c("0011785", REQ7), "cheque")
        self.assertEqual(self.c("SETT11785", REQ7), "cheque")

    def test_no_trae_basura(self):
        self.assertEqual(self.c("1006", REQ_FE), "")
        self.assertEqual(self.c("7", REQ7), "")                  # muy corto: solo cheque exacto
        self.assertEqual(self.c("99999", REQ7), "")

    def test_nombre_del_archivo_por_partes(self):
        self.assertEqual(self.c("000123", {"tipo": "payload", "cheque": "1"}, "Cheque_123_x.xml"),
                         "nombre del archivo")

    def test_dentro_del_xml(self):
        self.assertTrue(R.en_el_texto("SETT-778899", "<Valor>pedido sett-778899</Valor>"))
        self.assertTrue(R.en_el_texto("778899", "<Valor>SETT-778899</Valor>"))
        self.assertFalse(R.en_el_texto("7788", "<Valor>778899</Valor>"))      # número suelto, no un pedazo

    def test_powershell_y_kit_con_las_mismas_etiquetas(self):
        ps = R.ps_buscar_no_autorizados("1")
        kit = io.open(os.path.join(_base.HERRAMIENTAS, "kit_web", "plantilla_kit.html"), encoding="utf-8").read()
        self.assertIn("return 'numero'", ps)
        self.assertIn('return "numero"', kit)
        self.assertIn("function enElTexto", kit)


if __name__ == "__main__":
    unittest.main()
