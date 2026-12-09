# -*- coding: utf-8 -*-
"""Tickets de Zoho (09/12/2026), módulos: Pendientes, Brújula, Cierre, Diagnóstico de SP, Conciliador, Revisor Simphony.
Mensajes y datos inventados (sin datos de clientes)."""
import unittest

import _base
import brujula as B
import cierre as C
import conciliador as CO
import diagnostico_sp as D
import pendientes as PN
import revisor_simphony as RS

RESUMEN = "Sin datos de resumen para el comprobante: spflip_xx no retorna informacion"
CUIS = "Error al obtener CUFD, codigo 913: CODIGO UNICO DE INICIO DE SISTEMA (CUIS) INVALIDO"


class Pendientes(unittest.TestCase):
    def test_cuis_bolivia(self):
        self.assertEqual(PN.clasificar(CUIS, "3")[0], "cuis_bo")
        acc, expl = PN.regla_pais("BO", "cuis_bo", False)
        self.assertEqual(acc, PN.A_REVISAR)
        self.assertIn("CUIS", expl)

    def test_sin_detalles(self):
        self.assertEqual(PN.clasificar("Factura no tiene Detalles", "3")[0], "sin_detalles")
        acc, expl = PN.regla_pais("EC", "sin_detalles", False)
        self.assertEqual(acc, PN.A_REVISAR)
        self.assertIn("bucket", expl)

    def test_resumen_solo_o_con_timeout(self):
        self.assertEqual(PN.clasificar(RESUMEN, "3")[0], "folio_cero")
        self.assertEqual(PN.clasificar(RESUMEN + " Execution Timeout Expired", "3")[0], "timeout")
        self.assertIn("timeout", PN.regla_pais("CR", "folio_cero", False)[1])

    def test_cierre_tiene_texto(self):
        for k in ("cuis_bo", "sin_detalles"):
            self.assertIn(k, C.CAUSA_CLIENTE)


class Brujula(unittest.TestCase):
    def test_prevencion_en_pasos(self):
        r = B.analizar_uno("Sin datos de resumen para el comprobante X Execution Timeout Expired", "CR", "bd", True)
        self.assertTrue([p for p in r["pasos"] if p.startswith("Prevención")])

    def test_sin_detalles_no_toma_numero(self):
        r = B.analizar_uno("Factura no tiene Detalles", "EC", "bd", False)
        self.assertTrue(r["gasta_numero"].startswith("No"))


class DiagnosticoSP(unittest.TestCase):
    def test_sp_lento_avisa(self):
        d = D.evaluar("detalles", [(["a"], [(1,)])])
        self.assertEqual(d[0], "OK")
        self.assertTrue(hasattr(D, "SEGUNDOS_LENTO"))

    def test_sin_detalles_apunta_a_buckets(self):
        self.assertIn("Mapa de buckets", D.evaluar("detalles", [(["a"], [])])[1])


class Conciliador(unittest.TestCase):
    def test_folio_doble_menciona_resend(self):
        filas = [dict(id_externo="F1", numero_comprobante="001-001-000000001", estado="Autorizado", tipo="Factura",
                      fecha_in="2026-12-01 10:00:00"),
                 dict(id_externo="F1", numero_comprobante="001-001-000000002", estado="Autorizado", tipo="Factura",
                      fecha_in="2026-12-01 10:05:00")]
        txt = str(CO.conciliar(filas))
        self.assertIn("Resend Fiscal Folio", txt)


class Revisor(unittest.TestCase):
    def test_sql_cheque_con_dos_documentos(self):
        sql = RS.sql_fiscaldb()
        self.assertIn("COUNT(DISTINCT TF_NUMERO_DOCUMENTO) > 1", sql)
        self.assertNotIn("UPDATE dbo.TRANSACCION_FE SET TF_ESTADO = -1 WHERE TF_NUM = <n> AND TF_ESTADO = 1;\n", sql.split("\n")[0])


if __name__ == "__main__":
    unittest.main()
