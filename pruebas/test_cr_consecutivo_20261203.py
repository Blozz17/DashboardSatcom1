# -*- coding: utf-8 -*-
"""Hacienda CR: «La numeración consecutiva ... ya existe en nuestras bases de datos ...» (no se reutiliza).
Solo ese error: nada que hacer. Con otro error más: corregir el otro y reemitir con consecutivo nuevo."""
import unittest
import _base  # noqa: F401
import doctor_tramas as DR
import pendientes as P

USADO = ("La numeración consecutiva 00100001010000012345 del comprobante que se está utilizando para este archivo XML "
         "ya existe en nuestras bases de datos desde el día 2026-11-20 en la clave "
         "50620112600310123456700100001010000012345187654321, debe generar documentos nuevos con consecutivos nuevos")
OTRO = "El campo CodigoActividad no corresponde a una actividad inscrita del emisor"


class ConsecutivoCR(unittest.TestCase):
    def test_solo_consecutivo_reemitir(self):                     # n27 (Julian): no es «nada que hacer»
        self.assertEqual(DR.cr_consecutivo_usado(USADO), "")
        self.assertIsNone(DR.no_reenviar(USADO))
        p = P.pendiente("bd", "RECHAZADO", USADO, "", "CR", numero="00100001010000012345")
        self.assertEqual(p["accion"], P.A_CR)
        self.assertIn("consecutivo nuevo", p["explicacion"])
        self.assertIn("secuencial", p["explicacion"])

    def test_con_otro_error_consecutivo_nuevo(self):
        for msg in (USADO + "; " + OTRO, OTRO + "\n" + USADO):
            self.assertIn("CodigoActividad", DR.cr_consecutivo_usado(msg))
            self.assertIsNone(DR.no_reenviar(msg))
            p = P.pendiente("bd", "RECHAZADO", msg, "", "CR", numero="00100001010000012345")
            self.assertEqual(p["accion"], P.A_CR)
            self.assertIn("CodigoActividad", p["explicacion"])
            self.assertIn("consecutivo nuevo", p["explicacion"])

    def test_otros_mensajes_no_cambian(self):
        self.assertIsNone(DR.cr_consecutivo_usado(OTRO))
        self.assertIsNone(DR.cr_consecutivo_usado(""))


if __name__ == "__main__":
    unittest.main()
