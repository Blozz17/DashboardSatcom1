# -*- coding: utf-8 -*-
"""estado_documento 1.1 (03/12/2026):
- HRSJ: el id_apiclient se repite entre fechas; el cruce con co_id_externo solo vale cerca de la fecha del envío de FLIP.
- MARINA: TF_ESTADO 0 no es autorizado; si TF_ESTADO_COMPROBANTE dice Rechazado, el buscador lo muestra en rojo."""
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
sys.path.insert(0, os.path.dirname(AQUI))
import estado_documento as ED  # noqa: E402
from test_estado_documento_20261203 import COLS_F, falso, fila_p  # noqa: E402

COLS_S2 = ["TF_NUM", "TF_CHECK_NUM", "TF_NUMERO_DOCUMENTO", "TF_ESTADO", "TF_NUMERO_REPROCESOS", "TF_MENSAJE",
           "TF_ESTADO_COMPROBANTE", "TF_CLAVE_ACCESO"]


def solo_externo(base):
    """El falso común no filtra: aquí la plataforma solo contesta a la búsqueda por co_id_externo."""
    def consultar(sql, p=()):
        if "com_log_comprobante_xml" in sql and "co_id_externo = ?" not in sql:
            return base(sql, p)[0], []
        return base(sql, p)
    return consultar


class FechaIdApiclient(unittest.TestCase):
    def test_cerca(self):
        self.assertTrue(ED.cerca("2026-11-21 11:48:17", "2026-11-21 11:48:30"))
        self.assertFalse(ED.cerca("2026-11-21 11:48:17", "2025-04-11 11:48:20"))
        self.assertTrue(ED.cerca(None, "2025-04-11"))

    def test_no_mezcla_el_de_otra_fecha(self):
        flip = [(2, 81742497, 8, "--", "y", "2026-11-21 11:48:17", 3, "La subconsulta ha devuelto más de un valor")]
        plat = [fila_p("001-00001-01-0000000500", 4, cuando="2025-04-11 11:48:20", ext="81742497")]
        r = ED.consultar_estado(solo_externo(falso(plat=plat, flip=flip)), "81742497")
        self.assertEqual(r["plataforma"], [])                       # el autorizado de 2025 no es este envío
        self.assertIn("llegó a FLIP", r["veredicto"])

    def test_misma_fecha_si_cruza(self):
        flip = [(1, 81742497, 8, "001-00001-01-0000000500", "x", "2025-04-11 11:48:17", None, "")]
        plat = [fila_p("001-00001-01-0000000500", 4, cuando="2025-04-11 11:48:20", ext="81742497")]
        r = ED.consultar_estado(solo_externo(falso(plat=plat, flip=flip)), "81742497")
        self.assertEqual(len(r["plataforma"]), 1)


class SimphonyComprobante(unittest.TestCase):
    def _consultar(self, ec):
        base = falso(bases=(0, 0, 1))
        fila = (10, "811", "001-00002-0000005217", 0, 0, None, ec, "506" + "1" * 47)

        def consultar(sql, p=()):
            if "TRANSACCION_FE" in sql and "TF_ESTADO_COMPROBANTE" in sql:
                return COLS_S2, [fila]
            return base(sql, p)
        return consultar

    def test_rechazado_en_cero_es_rojo(self):
        r = ED.consultar_estado(self._consultar("Rechazado"), "5217")
        self.assertEqual(r["tono"], "bad")
        self.assertIn("Rechazado", r["veredicto"])
        self.assertIn("portal", r["veredicto"])

    def test_autorizado_verde(self):
        self.assertEqual(ED.consultar_estado(self._consultar("Autorizado"), "5217")["tono"], "ok")


if __name__ == "__main__":
    unittest.main()
