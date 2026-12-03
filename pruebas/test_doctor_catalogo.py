# -*- coding: utf-8 -*-
"""Doctor 1.13: catalogo de rechazos (codigo + reglas_pais.json) y 'no reenviar'."""
import json
import os
import re
import unittest

import _base  # noqa: F401
import doctor_tramas as D


def causa(msg):
    return next(((c, f) for p, c, _, f in D.MENSAJES if re.search(p, msg, re.I)), (None, None))


class Catalogo(unittest.TestCase):
    def setUp(self):
        D.cargar_mensajes()

    def tearDown(self):                                  # deja el catalogo del paquete para las otras pruebas
        D.cargar_mensajes()

    def test_genericos_al_final(self):
        self.assertIn("punto de emisi", D.MENSAJES[-1][0])   # 27/11: el patrón excluye «secuencial no configurado»
        self.assertIn("esquema", causa("cvc-complex-type.2.4.a")[0])

    def test_errores_de_configuracion(self):                # 27/11: FLIP-SAT y FE160001 del lab
        self.assertIn("secuencial", causa("Error al asignar secuencia:Secuencial no configurado para el documento '01' "
                                           "en el establecimiento/punto : '001-FE'")[0])
        self.assertNotIn("Punto de emisión no autorizado", " ".join(
            c for p, c, a, f in D.MENSAJES if __import__("re").search(p, "Secuencial no configurado en el establecimiento", 2)))
        self.assertTrue(D.requiere_config("Error 2): [No es posible leer la firma electronica.] - [x.p12]"))
        self.assertTrue(D.requiere_config("[El emisor no tiene licencia ACTIVA. SCOL]"))
        self.assertIsNone(D.requiere_config("Regla: FAD06, CUFE"))

    def test_codigos_por_pais(self):
        casos = {"Regla: FAD05c, Rechazo: numero mayor al rango": "FAD05", "FAD09a fecha fuera de vigencia": "FAD09",
                 "ERROR 80 ESTRUCTURA DE CLAVE": "SRI 80", "La clave ya fue recibida previamente": "clave o consecutivo",
                 "El campo PlazoCredito es requerido": "PlazoCredito", "Falta DireccionSAT del receptor": "Ubicacion",
                 "Regla: CAX07 impuesto": "CAX07", "Regla: FAJ26, Rechazo: forma de pago": "FAJ26",
                 "1013 MONTO TOTAL ES ERRONEO": "1013", "904 OBSERVADA": "904"}
        for msg, esperado in casos.items():
            with self.subTest(msg=msg):
                c, _ = causa(msg)
                self.assertIsNotNone(c, msg)
                self.assertIn(esperado.lower(), c.lower())

    def test_fixes(self):
        self.assertEqual(causa("Regla: FAD06, CUFE no valido")[1], "cufe")
        self.assertEqual(causa("ERROR 80 ESTRUCTURA DE CLAVE")[1], "reproceso")

    def test_no_reenviar(self):
        for msg in ("CLAVE ACCESO EN PROCESAMIENTO", "Regla: 90, Documento procesado anteriormente",
                    "Comprobante duplicado", "La clave ya fue recibida previamente"):
            self.assertIsNotNone(D.no_reenviar(msg), msg)
        self.assertIsNone(D.no_reenviar("1013 MONTO TOTAL ES ERRONEO"))

    def test_json_danado_no_rompe(self):
        r = os.path.join(_base.temporal(), "reglas_pais.json")
        open(r, "w").write("{no es json")
        n = len(D._BASE[0])
        self.assertEqual(D.cargar_mensajes(r), 0)
        self.assertEqual(len(D.MENSAJES), n + len(D._GENERICOS))

    def test_patron_invalido_se_ignora(self):
        r = os.path.join(_base.temporal(), "reglas_pais.json")
        json.dump({"mensajes": [{"patron": "(", "causa": "x"}, {"patron": "ZZZ99", "causa": "prueba", "fix": "no_existe"}]},
                  open(r, "w"))
        self.assertEqual(D.cargar_mensajes(r), 1)
        self.assertEqual(causa("ZZZ99")[1], None)        # un fix que no existe no se usa

    def test_json_del_paquete_es_valido(self):
        datos = json.load(open(os.path.join(_base.HERRAMIENTAS, "reglas_pais.json"), encoding="utf-8"))
        for m in datos["mensajes"]:
            re.compile(m["patron"])
            self.assertTrue(m.get("causa"))
            self.assertIn(m.get("fix") or "reproceso", D.FIXES)


if __name__ == "__main__":
    unittest.main()
