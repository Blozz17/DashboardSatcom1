# -*- coding: utf-8 -*-
"""Revisión a fondo de los dos reprocesadores (03/12/2026): Opera 2.9.2 y Simphony 1.12.2."""
import os
import unittest
from datetime import datetime

import _base  # noqa: F401

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import reprocesador_tramas as RP
import reprocesador_simphony as RS

COMPLETA = "<Requerimiento>" + "x" * 600 + "<NumeroDocumento>0000000007</NumeroDocumento></Requerimiento>"
CR_USADO = ("La numeración consecutiva # 00100002040000000007 ya existe en nuestras bases de datos desde el día "
            "2026-11-30 en la clave # 506, debe generar documentos nuevos con consecutivos nuevos")
FILAS_SEC = [
    {"llave": 43, "ed_id_emisor": 8585, "ed_tipo_documento": "01", "establecimiento_codigo": "001",
     "punto_codigo": "FE", "emisor_fiscal": "9015185272", "valor": 100003},
    {"llave": 44, "ed_id_emisor": 8585, "ed_tipo_documento": "NombreArch", "emisor_fiscal": "9015185272", "valor": 6},
    {"llave": 45, "ed_id_emisor": 8585, "ed_tipo_documento": "04", "establecimiento_codigo": "001",
     "punto_codigo": "FE", "emisor_fiscal": "9015185272", "valor": 12},
    {"llave": 38, "ed_id_emisor": 32338, "ed_tipo_documento": "01", "establecimiento_codigo": "001",
     "punto_codigo": "001", "emisor_fiscal": "1790011122001", "valor": 145044},
]


class OperaFilaYNumero(unittest.TestCase):
    def test_fila_por_el_numero_de_la_bd(self):
        js = {"DocumentInfo": {"PropertyTaxNumber": "9015185272", "TerminalId": "OPERA9TERMINAL"}}
        it = {"id_emisor": "", "numero_comprobante": "001-FE-01-FE160001"}
        self.assertEqual(RP.sugerir_fila_sec(it, js, FILAS_SEC, {})[0], "43")       # antes salía vacío
        it = {"id_emisor": "", "numero_comprobante": "001-FE-04-FE12"}
        self.assertEqual(RP.sugerir_fila_sec(it, js, FILAS_SEC, {})[0], "45")       # el tipo separa factura y NC

    def test_sin_numero_el_terminal_sigue_mandando(self):
        js = {"DocumentInfo": {"PropertyTaxNumber": "9015185272", "TerminalId": "OPERA9TERMINAL"}}
        self.assertEqual(RP.sugerir_fila_sec({}, js, FILAS_SEC, {})[0], "")         # no se adivina

    def test_nit_distinto_no_se_adivina(self):
        js = {"DocumentInfo": {"PropertyTaxNumber": "901237778", "TerminalId": "FE"}}
        it = {"numero_comprobante": "001-FE-01-FE160001"}
        self.assertEqual(RP.sugerir_fila_sec(it, js, FILAS_SEC, {})[0], "")

    def test_numero_cr_de_20_digitos(self):
        self.assertEqual(RP.numero_de_comprobante("00100002040000000007"), "7")
        self.assertEqual(RP.numero_de_comprobante("001-001-000145090"), "145090")
        self.assertEqual(RP.numero_de_comprobante("001-FE-01-FE160001"), "160001")

    def test_regla_cr(self):
        self.assertEqual(RP.cr_consecutivo_usado(CR_USADO), "")
        self.assertIsNone(RP.cr_consecutivo_usado("Execution Timeout Expired"))


class OperaCredenciales(unittest.TestCase):
    def test_usuario_viejo_en_claro_se_lee(self):
        self.assertEqual(RP.usuario_api_guardado({"usuario_api": "serviciossat2&SCOL"}), "serviciossat2&SCOL")
        self.assertEqual(RP.usuario_api_guardado({}), "")

    @unittest.skipUnless(os.name == "nt", "DPAPI solo en Windows")
    def test_usuario_cifrado_ida_y_vuelta(self):
        v = RP.cifrar_clave("serviciossat2&SCOL")
        self.assertTrue(v.startswith("dpapi:"))
        self.assertNotIn("SCOL", v)
        self.assertEqual(RP.usuario_api_guardado({"usuario_api": v}), "serviciossat2&SCOL")

    def test_sin_dpapi_no_guarda_en_claro(self):
        if os.name != "nt":
            self.skipTest("solo Windows")
        orig = RP._dpapi
        try:
            RP._dpapi = lambda *a: (_ for _ in ()).throw(OSError("x"))
            self.assertEqual(RP.cifrar_clave("secreta"), "")
        finally:
            RP._dpapi = orig


class SimphonyDecidir(unittest.TestCase):
    def fila(self, **k):
        return dict({"estado": "1", "trama": COMPLETA, "numero": "7"}, **k)

    def test_cr_consecutivo_usado_nunca_mismo_numero(self):
        for ruta in ("cr", "col", "ec"):                    # el mensaje manda, sea cual sea la ruta
            d = RS.decidir(self.fila(mensaje=CR_USADO), ruta)
            self.assertEqual((d["camino"], d["mantener"]), (RS.REPROCESAR, False), ruta)
            self.assertIn("Hacienda ya tiene", d["motivo"])

    def test_cr_con_otro_error_corrige_primero(self):
        d = RS.decidir(self.fila(rechazo=CR_USADO + "; El código CABYS 1234 no existe"), "cr")
        self.assertEqual(d["mantener"], False)
        self.assertIn("corregir primero", d["motivo"])

    def test_pais_del_documento_manda(self):
        req = COMPLETA.replace("</Requerimiento>", "<Pais>CostaRica</Pais></Requerimiento>")
        d = RS.decidir({"estado": "1", "trama": req, "numero": "7", "estado_comprobante": "Rechazado"}, "col")
        self.assertEqual((d["camino"], d["mantener"]), (RS.REPROCESAR, False))

    def test_rechazo_dian_numero_nuevo(self):
        d = RS.decidir(self.fila(mensaje="Rechazado StatusCode 99 Regla: FAD06 CUFE mal calculado"), "col")
        self.assertEqual((d["camino"], d["mantener"]), (RS.REPROCESAR, False))
        self.assertIn("DIAN", d["motivo"])

    def test_rechazo_sri_mismo_secuencial(self):
        d = RS.decidir(self.fila(mensaje="52-ERROR:ERROR EN DIFERENCIAS"), "ec")
        self.assertEqual((d["camino"], d["mantener"]), (RS.REPROCESAR, True))      # corregir, no reenviar igual

    def test_ya_en_el_ente_no_se_reenvia(self):
        self.assertEqual(RS.decidir(self.fila(mensaje="Comprobante duplicado"), "bo")["camino"], RS.NADA)

    def test_sin_llegar_al_ente_sigue_reenviando(self):
        for m in ("", "Execution Timeout Expired", "PRUEBA LAB - no enviar"):
            self.assertEqual(RS.decidir(self.fila(mensaje=m), "col")["camino"], RS.REENVIAR, m)

    def test_estado_sin_confirmar_no_se_toca(self):
        d = RS.decidir(self.fila(estado="2"), "col")
        self.assertEqual(d["camino"], RS.NADA)
        self.assertIn("sin significado confirmado", d["motivo"])

    def test_reintentos_en_bucle(self):
        d = RS.decidir(self.fila(reprocesos=3396), "cr")
        self.assertEqual(d["camino"], RS.REENVIAR)
        self.assertIn("3396 veces", d["motivo"])
        self.assertNotIn("veces", RS.decidir(self.fila(reprocesos=2), "cr")["motivo"])

    def test_motivo_de_respuesta(self):
        r = ("<OraPayloadResponseEntity><Header><OraPayloadResponseCode>1</OraPayloadResponseCode>"
             "<OraPayloadResponseRejectReason>  La numeracion\n consecutiva ya existe </OraPayloadResponseRejectReason>")
        self.assertEqual(RS.motivo_de_respuesta(r), "La numeracion consecutiva ya existe")
        self.assertEqual(RS.motivo_de_respuesta("<OraPayloadResponseRejectReason/>"), "")
        self.assertEqual(RS.motivo_de_respuesta(None), "")


class SimphonyHora(unittest.TestCase):
    def test_hora_del_pais(self):
        utc = datetime(2026, 12, 3, 18, 0, 0)
        self.assertEqual(RS.hora_del_pais("CR", utc), datetime(2026, 12, 3, 12, 0, 0))
        self.assertEqual(RS.hora_del_pais("BO", utc), datetime(2026, 12, 3, 14, 0, 0))

    def test_fecha_a_hoy_limpia_estado(self):
        req = ("<Requerimiento><FechaEmision>07/10/2025 15:51:27</FechaEmision><EstadoComprobante>Rechazado"
               "</EstadoComprobante><FechaIN>x</FechaIN><Pais>CostaRica</Pais></Requerimiento>")
        q, vieja, nueva = RS.fecha_a_hoy(req, datetime(2026, 12, 3, 12, 0, 0))
        self.assertNotIn("Rechazado", q)
        self.assertEqual(nueva, "03/12/2026 12:00:00")


if __name__ == "__main__":
    unittest.main()
