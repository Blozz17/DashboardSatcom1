# -*- coding: utf-8 -*-
"""Reemisión CR 1.4: la fila del secuencial se elige por RucEmisor + Establecimiento + Punto + CodigoTipo (sin BD real)."""
import unittest

import _base  # noqa: F401
import reemision_cr as R
from test_reemision_cr import _Conexion, fila_sec

SERIE = ("003102132790", "001", "00010", "01")          # cédula de la clave (12 con ceros), sucursal, terminal, tipo
SIN_CED = ("", "001", "00010", "01")


def plan(serie, desde, hasta):
    return dict(errores=[], faltan=[], avance={serie: (desde, hasta, hasta + 1, hasta - desde + 1)})


class EligeFila(unittest.TestCase):
    def test_dos_emisores_misma_serie(self):
        filas = [fila_sec(1, "3101999999", "00010", 77), fila_sec(2, "3102132790", "00010", 18399)]
        self.assertEqual(R.elegir_fila_sec(filas, SERIE)["Id"], 2)
        cn = _Conexion(filas)
        leidos, err = R.leer_siguientes_sec(cn, [SERIE])
        self.assertEqual(err, [])
        self.assertEqual((leidos[SERIE]["fila"]["Id"], leidos[SERIE]["siguiente"]), (2, 18400))
        self.assertTrue(all(s.startswith("SELECT") for s in cn.sql))          # buscar = solo SELECT
        R.avanzar_secuenciales(cn, plan(SERIE, 18400, 18402), ensayo=False)
        self.assertEqual([f["Secuencia"] for f in cn.filas], [77, 18402])     # la del otro emisor no se toca

    def test_ruc_con_guiones_y_ceros(self):
        for ruc in ("3-102-132790", "003102132790", " 3102132790 ", "3 102 132790"):
            self.assertEqual(R.elegir_fila_sec([fila_sec(9, ruc, "00010", 5)], SERIE)["Id"], 9, ruc)

    def test_una_fila_del_emisor_aunque_haya_una_sola(self):
        # antes, con una sola fila no se miraba el RucEmisor
        self.assertEqual(R.elegir_fila_sec([fila_sec(1, "3102132790", "00010", 5)], SERIE)["Id"], 1)

    def test_dos_filas_mismo_emisor(self):
        filas = [fila_sec(1, "3102132790", "00010", 5), fila_sec(2, "3-102-132790", "00010", 9)]
        with self.assertRaisesRegex(R.ErrorSecuencial, "coinciden 2 filas"):
            R.elegir_fila_sec(filas, SERIE)
        cn = _Conexion(filas)
        with self.assertRaises(R.ErrorSecuencial):
            R.avanzar_secuenciales(cn, plan(SERIE, 6, 7), ensayo=False)
        self.assertEqual(([f["Secuencia"] for f in cn.filas], cn.commits), ([5, 9], 0))
        self.assertFalse(any(s.startswith("UPDATE") for s in cn.sql))

    def test_serie_de_otro_emisor(self):
        filas = [fila_sec(1, "3101999999", "00010", 77)]
        with self.assertRaisesRegex(R.ErrorSecuencial, "no para el emisor 3102132790"):
            R.elegir_fila_sec(filas, SERIE)
        cn = _Conexion(filas)
        leidos, err = R.leer_siguientes_sec(cn, [SERIE])
        self.assertEqual(leidos, {})
        self.assertTrue(err and "no para el emisor" in err[0])
        with self.assertRaises(R.ErrorSecuencial):
            R.avanzar_secuenciales(cn, plan(SERIE, 78, 79), ensayo=False)
        self.assertEqual(([f["Secuencia"] for f in cn.filas], cn.commits), ([77], 0))
        self.assertFalse(any(s.startswith("UPDATE") for s in cn.sql))

    def test_ruc_vacio_en_la_tabla_no_se_usa(self):
        with self.assertRaisesRegex(R.ErrorSecuencial, "no para el emisor"):
            R.elegir_fila_sec([fila_sec(1, "", "00010", 5)], SERIE)

    def test_sin_cedula_comportamiento_anterior(self):
        self.assertEqual(R.elegir_fila_sec([fila_sec(1, "3101999999", "00010", 5)], SIN_CED)["Id"], 1)
        with self.assertRaisesRegex(R.ErrorSecuencial, "exactamente 1"):
            R.elegir_fila_sec([fila_sec(1, "3101999999", "00010", 5), fila_sec(2, "3102132790", "00010", 9)], SIN_CED)
        with self.assertRaisesRegex(R.ErrorSecuencial, "coinciden 0"):
            R.elegir_fila_sec([], SERIE)

    def test_tabla_sin_columna_ruc_comportamiento_anterior(self):
        cfg = R.config_sec({"motor": "dsn", "columnas": {"RucEmisor": ""}})
        cn = _Conexion([fila_sec(1, "3101999999", "10", 18399)])
        leidos, err = R.leer_siguientes_sec(cn, [SERIE], cfg=cfg)
        self.assertEqual((err, leidos[SERIE]["fila"]["Id"]), ([], 1))

    def test_sql_manual_filtra_por_emisor_exacto(self):
        sql = R.sql_avance(dict(plan(SERIE, 18400, 18401), fecha=__import__("datetime").datetime(2026, 12, 2)))
        sql.encode("ascii")
        self.assertIn("TRY_CONVERT(decimal(20, 0), REPLACE(REPLACE(RucEmisor, '-', ''), ' ', '')) = 3102132790", sql)
        self.assertNotIn("LIKE", sql)
        self.assertNotIn("ISNULL(RucEmisor", sql)


if __name__ == "__main__":
    unittest.main()
