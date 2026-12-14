# -*- coding: utf-8 -*-
"""Doctor: opción de dejar vacío el IdRequerimiento (11/12/2026). Sin la opción, el campo se conserva."""
import os
import unittest

import _base
import doctor_tramas as DT

XML = ("<Requerimiento><IdRequerimiento>5551234</IdRequerimiento><Codigo>01</Codigo>"
       "<EstadoComprobante>Error</EstadoComprobante><ClaveAcceso>abc</ClaveAcceso></Requerimiento>")


class IdReq(unittest.TestCase):
    def test_vacia_solo_ese_campo(self):
        t, hechas = DT.corregir_texto(XML, ["quitar_idreq"])
        self.assertIn("<IdRequerimiento />", t)
        self.assertNotIn("5551234", t)
        self.assertIn("<ClaveAcceso>abc</ClaveAcceso>", t)
        self.assertEqual(hechas, ["Dejar vacío el IdRequerimiento"])

    def test_sin_la_opcion_se_conserva(self):
        t, _ = DT.corregir_texto(XML, ["reproceso"])
        self.assertIn("<IdRequerimiento>5551234</IdRequerimiento>", t)

    def test_junto_con_reproceso_y_archivo(self):
        d = _base.temporal()
        ruta = os.path.join(d, "Comprobante_1.xml")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(XML)
        salida, hechas, _ = DT.corregir_archivo(ruta, ["reproceso", "quitar_idreq"])
        with open(salida, encoding="utf-8") as f:
            t = f.read()
        self.assertTrue(salida.endswith("_corregido.xml"))
        self.assertIn("<IdRequerimiento />", t)
        self.assertNotIn("ClaveAcceso", t)
        with open(ruta, encoding="utf-8") as f:
            self.assertIn("5551234", f.read())               # el original no se toca

    def test_ya_vacio_no_cambia(self):
        self.assertEqual(DT.corregir_texto("<R><IdRequerimiento /></R>", ["quitar_idreq"]), ("<R><IdRequerimiento /></R>", []))


class Secuencial(unittest.TestCase):
    NC = ("<Requerimiento><Codigo>04</Codigo><NumeroDocumento>0000000123</NumeroDocumento>"
          "<DocumentosAsociados><Documento><NumeroDocumento>0000000099</NumeroDocumento></Documento>"
          "</DocumentosAsociados></Requerimiento>")

    def test_cambia_la_cabecera_y_conserva_ceros(self):
        t, hechas = DT.corregir_texto(self.NC, ["secuencial=244100"])
        self.assertIn("<NumeroDocumento>0000244100</NumeroDocumento><DocumentosAsociados>", t)
        self.assertIn("<NumeroDocumento>0000000099</NumeroDocumento>", t)       # el del documento asociado no cambia
        self.assertEqual(hechas, ["Cambiar el NumeroDocumento (secuencial) a 244100"])

    def test_sin_numero_en_cabecera_no_inventa(self):
        self.assertEqual(DT.cambiar_secuencial("<R><Codigo>01</Codigo></R>", "5"), "<R><Codigo>01</Codigo></R>")

    def test_no_numerico_se_ignora(self):
        self.assertEqual(DT.cambiar_secuencial(self.NC, "abc"), self.NC)


if __name__ == "__main__":
    unittest.main()
