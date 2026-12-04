# -*- coding: utf-8 -*-
"""HRSJ (03/12/2026): errores de los SP de FLIP (log_tramas_flip estado 3). No llegan al ente ni toman número.
- «La subconsulta ha devuelto más de un valor» = id_apiclient repetido -> reenviar desde Opera (no era «rechazo»).
- «Sin datos de resumen» = casi siempre folio en cero -> revisar, nunca automático.
- «VAL_ERROR … identificación … inválido» = perfil de Opera."""
import json
import os
import unittest

import _base
import brujula as B
import pendientes as PN

SUB = ("La subconsulta ha devuelto más de un valor, lo que no es correcto cuando la subconsulta va después de =, !=, "
       "<, <=, >, >=, o cuando se utiliza como expresión.")
RESUMEN = "Sin datos de resumen para el comprobante: spflip_cr_info_comprobante_recalculado_44 no retorna informacion"
IDENT = "VAL_ERROR: El número de identificación 000 es inválido"


class FlipSp(unittest.TestCase):
    def test_subconsulta_no_es_rechazo(self):
        self.assertEqual(PN.clasificar(SUB, "3")[0], "id_repetido")
        r = B.analizar_uno(SUB, "CR", "bd", True)
        self.assertEqual(r["accion"], PN.A_OPERA)
        self.assertEqual(r["llego"], "No llegó al ente")
        self.assertIn("no tomó número", r["gasta_numero"])

    def test_sin_datos_de_resumen_a_revisar(self):
        self.assertEqual(PN.clasificar(RESUMEN, "3")[0], "folio_cero")
        p = PN.pendiente("bd", "POR REPROCESAR", RESUMEN, "3", "CR", numero="1")
        self.assertEqual(p["accion"], PN.A_REVISAR)
        self.assertIn("cero", p["explicacion"])
        self.assertEqual(p["riesgos"], [])

    def test_identificacion_val_error(self):
        r = B.analizar_uno(IDENT, "CR", "bd", True)
        self.assertEqual(r["accion"], PN.A_PERFIL)
        self.assertIn("no tomó número", r["gasta_numero"])
        self.assertTrue(r["especificas"])

    def test_reglas_pais_version_3(self):
        with open(os.path.join(_base.HERRAMIENTAS, "reglas_pais.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertGreaterEqual(d["version"], 3)
        self.assertTrue(any("subconsulta" in m["patron"] for m in d["mensajes"]))


if __name__ == "__main__":
    unittest.main()
