# -*- coding: utf-8 -*-
"""03/12/2026: la brújula con el rechazo de Hacienda «la numeración consecutiva ... ya existe» (no se reutiliza)."""
import unittest

import _base  # noqa: F401
import brujula as B
import pendientes as P

USADO = ("La numeración consecutiva 00100001010000012345 del comprobante que se está utilizando para este archivo XML "
         "ya existe en nuestras bases de datos desde el día 2026-11-20 en la clave "
         "50620112600310123456700100001010000012345187654321, debe generar documentos nuevos con consecutivos nuevos")
OTRO = "El campo CodigoActividad no corresponde a una actividad inscrita del emisor"


class BrujulaConsecutivoCR(unittest.TestCase):
    def test_solo_ese_error_reemitir(self):                        # n27 (Julian): reemitir con número nuevo
        p = B.analizar_uno(USADO)
        self.assertEqual((p["color"], p["accion"], p["herramienta"][0], p["pais"]), (B.AMARILLO, P.A_CR, "reemision_cr", "CR"))
        self.assertEqual(p["frase"].upper(), "REEMITIR CON NÚMERO NUEVO")
        self.assertEqual(p["titulo_accion"], "Hacienda ya tiene ese consecutivo: reemitir con consecutivo nuevo")
        self.assertTrue(p["pasos"][0].startswith("Adelantar el secuencial y volver a cargar la factura (Reemisión CR, testing primero)"))
        self.assertTrue(p["pasos"][1].startswith("Nunca reenviar con el mismo número"))
        self.assertTrue(p["gasta_numero"].startswith("Sí"))

    def test_pegado_en_dos_lineas_es_un_mensaje(self):
        for texto in (USADO + "\n" + OTRO, OTRO + "\r\n" + USADO):
            planes = B.analizar(texto)
            self.assertEqual(len(planes), 1)
            self.assertTrue(planes[0]["pasos"][0].startswith("Corregir: «El campo CodigoActividad"))
        self.assertEqual(len(B.analizar("Execution Timeout Expired\nCLAVE DE ACCESO REGISTRADA")), 2)   # lo demás igual
        self.assertEqual(len(B.analizar(USADO + "\n\n" + OTRO)), 2)              # con línea vacía: dos mensajes

    def test_con_otro_error_amarillo_y_reemision(self):
        p = B.analizar_uno(USADO + "; " + OTRO, pais="CR")
        self.assertEqual((p["color"], p["accion"], p["herramienta"][0]), (B.AMARILLO, P.A_CR, "reemision_cr"))
        self.assertTrue(p["pasos"][0].startswith("Corregir: «El campo CodigoActividad"))
        self.assertIn("adelantar el secuencial y reemitir con consecutivo nuevo (Reemisión CR, testing primero)", p["pasos"][1])
        self.assertEqual(p["gasta_numero"], "Sí: consecutivo y clave nuevos")

    def test_otros_rechazos_cr_no_cambian(self):
        p = B.analizar_uno("Rechazado por Hacienda: CABYS inexistente")
        self.assertEqual((p["accion"], p["frase"]), (P.A_CR, "Va con consecutivo nuevo"))


if __name__ == "__main__":
    unittest.main()
