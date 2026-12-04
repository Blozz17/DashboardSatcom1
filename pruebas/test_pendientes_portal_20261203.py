# -*- coding: utf-8 -*-
"""03/12/2026: Pendientes también lee el portal mySatcom (com_log_comprobante_xml). Funciones puras, sin BD."""
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pendientes as PN  # noqa: E402

AHORA = datetime(2026, 12, 3, 20, 0, 0)


def f(num, est, hora, idc, ext="", pais=57, emisor=8585, det=""):
    return dict(co_id_comprobante=idc, co_id_emisor=emisor, co_num_comprobante=num, co_estatus=est, co_pais=pais,
                co_hora_in=hora, co_fecha_in=hora[:10], co_id_externo=ext, co_detalle=det)


class TestPortal(unittest.TestCase):
    def test_error_del_portal_sale_para_revisar(self):
        out = PN.de_portal([f("001-FE-01-FE160001", 50, "2026-12-03 10:00:00", 1, det="| No fue posible generar |")],
                           ahora=AHORA)
        self.assertEqual(len(out), 1)
        p = out[0]
        self.assertEqual((p["origen"], p["pais"], p["accion"]), ("portal", "CO", PN.A_REVISAR))
        self.assertIn("No fue posible generar", p["mensaje"])
        self.assertEqual(p["riesgos"], [])

    def test_un_intento_autorizado_lo_saca(self):
        out = PN.de_portal([f("FE7", 50, "2026-12-03 10:00:00", 1), f("FE7", 4, "2026-12-03 09:00:00", 2)], ahora=AHORA)
        self.assertEqual(out, [])

    def test_manda_el_ultimo_intento(self):
        out = PN.de_portal([f("FE7", 10, "2026-12-03 08:00:00", 1, det="rechazado"),
                            f("FE7", 50, "2026-12-03 11:00:00", 2, det="otro")], ahora=AHORA)
        self.assertEqual(out[0]["id"], "2")

    def test_en_proceso_reciente_no_sale_y_viejo_si(self):
        self.assertEqual(PN.de_portal([f("FE8", 20, "2026-12-03 18:00:00", 1)], ahora=AHORA), [])
        out = PN.de_portal([f("FE8", 20, "2026-12-02 10:00:00", 1)], ahora=AHORA)
        self.assertEqual(out[0]["causa"], "sin_respuesta_ente")
        self.assertIn("duplicarlo", out[0]["explicacion"])

    def test_no_repite_lo_que_ya_salio_de_flip(self):
        out = PN.de_portal([f("001-FE-01-FE100003", 50, "2026-12-03 10:00:00", 1)], ya=["001-FE-01-FE100003"], ahora=AHORA)
        self.assertEqual(out, [])

    def test_folio_que_opera_volvio_a_mandar_no_sale(self):
        flip = ({"555": ("1526987", "2026-12-01 10:00:00")}, {"1526987": "2026-12-03 19:00:00"})
        out = PN.de_portal([f("FE160001", 50, "2026-12-01 10:00:05", 1, ext="555")], ahora=AHORA, flip=flip)
        self.assertEqual(out, [])

    def test_rechazo_cr_va_a_reemision(self):
        out = PN.de_portal([f("00100002010000000007", 10, "2026-12-03 10:00:00", 1, pais=506,
                              det="Rechazado: La numeracion consecutiva ya existe")], ahora=AHORA)
        self.assertEqual(out[0]["pais"], "CR")
        self.assertIn(out[0]["accion"], (PN.A_CR, PN.A_REVISAR))
        self.assertNotIn(out[0]["accion"], (PN.A_MISMO, PN.A_NUEVO, PN.A_WEB))

    def test_nunca_envia_solo(self):
        for est in (0, 1, 10, 12, 15, 16, 17, 50, 51, 57):
            for p in PN.de_portal([f("FE9", est, "2026-12-02 10:00:00", 1, det="x")], ahora=AHORA):
                self.assertNotIn(p["accion"], (PN.A_MISMO, PN.A_NUEVO, PN.A_WEB), est)


if __name__ == "__main__":
    unittest.main()
