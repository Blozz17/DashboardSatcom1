# -*- coding: utf-8 -*-
"""03/12/2026 (pruebas en el lab de Julian): Reprocesador Simphony 1.12.3 y estado_documento con el estado 6."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reprocesador_simphony as RS  # noqa: E402
import estado_documento as ED  # noqa: E402


class TestSimphonyLab(unittest.TestCase):
    def test_codigo_emisor_cero_no_bloquea(self):
        c = RS.choques_documento({"pais": "Colombia", "emisor": "0"}, {"emisor": "SCOL"}, RS.codigo_pais("col"))
        self.assertFalse([x for x in c if x["bloquea"]])

    def test_otro_emisor_sigue_bloqueando(self):
        c = RS.choques_documento({"pais": "Colombia", "emisor": "HORA"}, {"emisor": "SCOL"}, RS.codigo_pais("col"))
        self.assertTrue([x for x in c if x["bloquea"]])

    def test_respuesta_vacia(self):
        self.assertTrue(RS.respuesta_vacia('{"requerimiento":"","payloadResponse":""}'))
        self.assertFalse(RS.respuesta_vacia('{"requerimiento":"","payloadResponse":"<OraPayloadResponseEntity/>x"}'))
        self.assertFalse(RS.respuesta_vacia("<OraPayloadResponseEntity/>"))
        self.assertFalse(RS.respuesta_vacia(""))

    def test_estado_6_es_ingresado_no_error(self):
        def c(sql, p=()):
            if "DB_ID(" in sql:
                return ["a", "b", "c"], [(1, 1, 1)]
            if "TRANSACCION_FE" in sql:
                return (["TF_NUM", "TF_CHECK_NUM", "TF_NUMERO_DOCUMENTO", "TF_ESTADO", "TF_NUMERO_REPROCESOS", "TF_MENSAJE"],
                        [(12, 99012, "0", 6, None, None)])
            return ["x"], []
        r = ED.consultar_estado(c, "99012")
        self.assertIn("ingresado", r["veredicto"])
        self.assertEqual(r["tono"], "warn")


if __name__ == "__main__":
    unittest.main()
