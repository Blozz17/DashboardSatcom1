# -*- coding: utf-8 -*-
"""03/12/2026: estado_documento 1.0 (estado del comprobante en la plataforma desde el buscador). Sin BD: consultas falsas."""
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import estado_documento as ED  # noqa: E402

COLS_P = ["co_id_comprobante", "co_id_emisor", "co_num_comprobante", "co_codigo_tipo_documento", "co_estatus",
          "co_fecha_emision", "co_fecha_in", "co_fecha_autorizacion", "co_id_externo", "co_numero_reprocesos",
          "co_establecimiento", "co_detalle"]
COLS_F = ["id", "id_apiclient", "id_emisor", "numero_comprobante", "id_externo", "fecha_in", "estado", "detalle_proceso"]
COLS_S = ["TF_NUM", "TF_CHECK_NUM", "TF_NUMERO_DOCUMENTO", "TF_ESTADO", "TF_NUMERO_REPROCESOS", "TF_MENSAJE"]


def falso(plat=(), flip=(), simp=(), bases=(1, 1, 1)):
    """consultar(sql, params) que contesta según la tabla del SQL."""
    vistos = []

    def consultar(sql, p=()):
        vistos.append((sql, p))
        if "DB_ID(" in sql:
            return ["a", "b", "c"], [tuple(bases)]
        if "sc_vista_estados_documentos" in sql:
            return ["Codigo", "Descripcion"], [(4, "Autorizado"), (10, "Rechazado")]
        if "com_log_comprobante_xml" in sql:
            return COLS_P, [tuple(x) for x in plat]
        if "log_tramas_flip" in sql:
            return COLS_F, [tuple(x) for x in flip]
        if "TRANSACCION_FE" in sql:
            return COLS_S, [tuple(x) for x in simp]
        raise RuntimeError("tabla inesperada")
    consultar.vistos = vistos
    return consultar


def fila_p(num, est, cuando="2026-12-03 10:00", ext="777", idc=1):
    return (idc, 8585, num, "01", est, None, cuando, "2026-12-03 10:05" if est == 4 else None, ext, 0, "001", "")


class TestNumero(unittest.TestCase):
    def test_mismo_numero(self):
        self.assertTrue(ED.mismo_numero("35763", "001-001-000035763"))
        self.assertTrue(ED.mismo_numero("FE100006", "001-FE-01-FE100006"))
        self.assertTrue(ED.mismo_numero("100006", "FE100006"))
        self.assertFalse(ED.mismo_numero("NC100006", "001-FE-01-FE100006"))
        self.assertFalse(ED.mismo_numero("1000", "001-FE-01-FE100006"))
        self.assertFalse(ED.mismo_numero("", "x"))

    def test_claves_de_trama_xml(self):
        k = ED.claves_de_texto("<Requerimiento><RucEmisor>9015185272</RucEmisor><Establecimiento>001</Establecimiento>"
                               "<NumeroDocumento>FE100003</NumeroDocumento><ClaveAcceso>0000</ClaveAcceso></Requerimiento>")
        self.assertEqual((k["origen"], k["numero"], k["ruc"], k["clave"]), ("trama XML", "FE100003", "9015185272", ""))

    def test_claves_de_rx(self):
        k = ED.claves_de_texto('{"DocumentInfo": {"BillNo": "4512"}}')
        self.assertEqual((k["origen"], k["bill"]), ("RX de Opera", "4512"))

    def test_tonos(self):
        self.assertEqual([ED.tono_de(x) for x in (4, 10, 20, 50, None)], ["ok", "bad", "warn", "bad", "warn"])


class TestEstado(unittest.TestCase):
    def test_autorizado_manda_sobre_intentos_viejos(self):
        c = falso(plat=[fila_p("001-FE-01-FE100003", 50, "2026-12-03 11:00", idc=2),
                        fila_p("001-FE-01-FE100003", 4, "2026-12-03 10:00", idc=1)])
        r = ED.consultar_estado(c, "FE100003")
        self.assertEqual(r["tono"], "ok")
        self.assertIn("autorizado", r["veredicto"])
        self.assertIn("2 intentos", r["veredicto"])

    def test_rechazado(self):
        r = ED.consultar_estado(falso(plat=[fila_p("001-001-000035763", 10)]), "35763")
        self.assertEqual(r["tono"], "bad")
        self.assertIn("rechazado", r["veredicto"])

    def test_like_que_no_es_el_mismo_numero_no_cuenta(self):
        r = ED.consultar_estado(falso(plat=[fila_p("001-FE-01-FE135763", 4)]), "35763")
        self.assertIn("No está", r["veredicto"])

    def test_solo_en_flip(self):
        r = ED.consultar_estado(falso(flip=[(9, "555", 8585, "001-FE-01-FE7", "1526987", None, 3, "Error al asignar")]),
                                "FE7")
        self.assertIn("llegó a FLIP (log_tramas_flip) pero no a mySatcom", r["veredicto"])
        self.assertEqual(r["tono"], "bad")

    def test_solo_en_simphony(self):
        r = ED.consultar_estado(falso(simp=[(6, 11785, "001-00002-0000000007", 1, 3, "x")]), "11785")
        self.assertIn("Simphony", r["veredicto"])
        self.assertEqual(r["tono"], "bad")

    def test_en_ningun_lado(self):
        r = ED.consultar_estado(falso(), "99999")
        self.assertIn("No está en la plataforma ni en FLIP ni en Simphony", r["veredicto"])

    def test_servidor_sin_bases(self):
        r = ED.consultar_estado(falso(bases=(None, None, None)), "99999")
        self.assertIn("no tiene las bases", r["veredicto"])

    def test_sin_base_simphony_no_se_cae(self):
        def c(sql, p=()):
            if "TRANSACCION_FE" in sql:
                raise RuntimeError("Invalid object name")
            return falso(bases=(1, 1, None))(sql, p)
        r = ED.consultar_estado(c, "99999")
        self.assertIn("No está en la plataforma ni en FLIP de este servidor", r["veredicto"])

    def test_solo_lectura(self):
        c = falso(plat=[fila_p("FE1", 4)])
        ED.consultar_estado(c, "FE1")
        for sql, _ in c.vistos:
            self.assertTrue(sql.lstrip().upper().startswith("SELECT"), sql)
            self.assertNotRegex(sql.upper(), r"\b(UPDATE|INSERT|DELETE|EXEC)\b")

    def test_registrado_para_el_exe(self):
        raiz = os.path.dirname(AQUI)
        for f in ("satcom_app.py", "Construir exe.bat", "SatcomHerramientas.spec"):
            with open(os.path.join(raiz, f), "rb") as h:
                self.assertIn(b"estado_documento", h.read(), f)


if __name__ == "__main__":
    unittest.main()
