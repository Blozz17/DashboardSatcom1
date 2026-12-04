# -*- coding: utf-8 -*-
"""MARINA (Simphony CR, 03/12/2026): TF_ESTADO 0 no es autorizado (manda TF_ESTADO_COMPROBANTE) y el numero se busca
de cualquier forma: 5217, 0000005217, 001-00002-0000005217, 001-00002-01-0000005217, consecutivo de 20 o clave de 50."""
import unittest

import _base  # noqa: F401
import reprocesador_simphony as R
import reenvio_simphony as RV
import revisor_simphony as RE

CLAVE = "506" + "031226" + "003102332703" + "00100002010000005217" + "1" + "12345678"   # 50 digitos


def fila(tf, numero, tipo="01", est_comp="Autorizado", clave=CLAVE, estado=0):
    return (tf, "811", estado, numero, est_comp, None, "", "", "", clave, None, "001", "00002", tipo, 0, "")


class _Cur:
    def __init__(self, filas):
        self.filas, self.sql = filas, []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        if "TF_CHECK_NUM = ? OR" in sql:
            self.res = [f for f in self.filas if params[0] in (f[1], f[3])]
        elif "TF_CLAVE_ACCESO = ?" in sql:
            self.res = [f for f in self.filas if f[9] == params[0]]
        elif "LIKE ?" in sql:
            self.res = [f for f in self.filas if str(f[3]).endswith(params[0].lstrip("%"))]
        else:
            self.res = []

    def fetchall(self):
        return self.res


class _Cn:
    def __init__(self, filas):
        self.c = _Cur(filas)

    def cursor(self):
        return self.c

    def rollback(self):
        pass


FILAS = [fila(10, "001-00002-0000005217"), fila(11, "001-00002-0000005217", tipo="04", clave="9" * 50)]


class NumeroFlexible(unittest.TestCase):
    def test_partes(self):
        self.assertEqual(R.partes_numero("001-00002-01-0000005217"), {"est": "001", "pto": "00002", "tipo": "01", "num": "5217"})
        self.assertEqual(R.partes_numero("00100002010000005217")["tipo"], "01")
        self.assertEqual(R.partes_numero("0000005217"), {"num": "5217"})
        self.assertEqual(R.partes_numero(CLAVE), {"clave": CLAVE})

    def test_exacto_sigue_igual(self):
        f = R.leer_filas(_Cn(FILAS), "001-00002-0000005217")
        self.assertEqual((f["tf_num"], f["como"]), (10, ""))

    def test_con_tipo_elige_el_tipo(self):
        for v in ("001-00002-01-0000005217", "00100002010000005217"):
            self.assertEqual(R.leer_filas(_Cn(FILAS), v)["tf_num"], 10, v)
        self.assertEqual(R.leer_filas(_Cn(FILAS), "001-00002-04-0000005217")["tf_num"], 11)

    def test_otro_tipo_no_es_el_mismo(self):
        self.assertIsNone(R.leer_filas(_Cn(FILAS), "001-00002-03-0000005217"))

    def test_solo_numero_avisa_los_dos(self):
        for v in ("5217", "0000005217"):
            f = R.leer_filas(_Cn(FILAS), v)
            self.assertTrue(f["como"])
            self.assertEqual(len(f["otras"]), 1)

    def test_clave(self):
        f = R.leer_filas(_Cn(FILAS), CLAVE)
        self.assertEqual(f["tf_num"], 10)
        self.assertIn("clave", f["como"])

    def test_numero_corto_no_busca(self):
        self.assertIsNone(R.leer_filas(_Cn(FILAS), "17"))

    def test_solo_lectura(self):
        cn = _Cn(FILAS)
        R.leer_filas(cn, "5217")
        self.assertTrue(all(s.startswith("SELECT") for s in cn.c.sql))


TRAMA_CR = "<Requerimiento><Pais>506</Pais><NumeroDocumento>0000005217</NumeroDocumento>" + " " * 600 + "</Requerimiento>"


class EstadoComprobante(unittest.TestCase):
    def d(self, ec, trama=TRAMA_CR):
        return R.decidir({"estado": "0", "trama": trama, "numero": "5217", "estado_comprobante": ec, "clave": CLAVE}, "cr")

    def test_autorizado_nada(self):
        self.assertEqual(self.d("Autorizado")["camino"], R.NADA)

    def test_rechazado_cr_consecutivo_nuevo(self):
        d = self.d("Rechazado")
        self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, False))
        self.assertIn("consecutivo nuevo", d["motivo"])
        self.assertIn(CLAVE, d["motivo"])

    def test_error_y_en_proceso_no_se_tocan(self):
        for ec in ("Error Envio Autorizador", "Error al procesar comprobante", "En proceso del Autorizador"):
            d = self.d(ec)
            self.assertEqual(d["camino"], R.NADA, ec)
            self.assertIn("portal", d["motivo"])

    def test_diagnosticar_dice_ver_portal(self):
        cn = _Cn([fila(10, "001-00002-0000005217", est_comp="Rechazado")])
        d = R.diagnosticar(cn, "001-00002-0000005217")[0]
        self.assertIn("portal", d["motivo"])


class Sql(unittest.TestCase):
    def test_revisor_ve_rechazados_en_cero(self):
        s = RE.sql_fiscaldb([])
        self.assertIn("TF_ESTADO_COMPROBANTE LIKE '%rechaz%'", s)
        self.assertIn("TF_ESTADO <> 0 OR", s)

    def test_reenvio_lista_rechazados_sin_enviarlos(self):
        k = RV.armar_kit(dict(servidor="X\\SQLEXPRESS", numeros="", estados="1,-1", url="http://localhost:9040/"))
        self.assertIn("TF_ESTADO = 0 AND (TF_ESTADO_COMPROBANTE LIKE '%rechaz%'", k["sql_antes"])
        self.assertNotIn("TF_ESTADO_COMPROBANTE", k["powershell"])


if __name__ == "__main__":
    unittest.main()
