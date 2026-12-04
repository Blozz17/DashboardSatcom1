# -*- coding: utf-8 -*-
"""Reemisión CR 1.5 (MARINA 03/12/2026): SECUENCIALES con RucEmisor NULL en TODAS las filas (un solo emisor).
La fila vacía de la serie vale solo si ninguna fila de la tabla trae cédula; si alguna la trae, sigue el error."""
import unittest

import _base  # noqa: F401
import reemision_cr as R
from test_reemision_cr import _Conexion, fila_sec

SERIE = ("003102332703", "001", "00002", "04")


def marina():
    return [fila_sec(6, None, "00002", 5217, tipo="01"), fila_sec(7, None, "00002", 63977, tipo="04"),
            fila_sec(12, None, "00003", 31111, tipo="04")]


class UnEmisor(unittest.TestCase):
    def test_tabla_sin_ruc_elige_la_fila_vacia(self):
        cn = _Conexion(marina())
        leidos, err = R.leer_siguientes_sec(cn, [SERIE])
        self.assertEqual(err, [])
        self.assertEqual((leidos[SERIE]["fila"]["Id"], leidos[SERIE]["siguiente"]), (7, 63978))
        self.assertTrue(all(s.startswith("SELECT") for s in cn.sql))

    def test_avanza_en_ensayo_sin_tocar(self):
        cn = _Conexion(marina())
        hechos = R.avanzar_secuenciales(cn, dict(errores=[], faltan=[], avance={SERIE: (63978, 63979, 63980, 2)}))
        self.assertEqual((hechos[0]["id"], hechos[0]["despues"]), (7, 63979))
        self.assertEqual([f["Secuencia"] for f in cn.filas], [5217, 63977, 31111])      # ensayo: nada cambia

    def test_si_otra_fila_trae_cedula_no_vale(self):
        filas = marina() + [fila_sec(99, "3101999999", "00009", 1, tipo="04")]
        leidos, err = R.leer_siguientes_sec(_Conexion(filas), [SERIE])
        self.assertEqual(leidos, {})
        self.assertTrue(err and "no para el emisor" in err[0])

    def test_sql_acepta_vacio_solo_si_toda_la_tabla(self):
        import datetime
        sql = R.sql_avance(dict(errores=[], faltan=[], avance={SERIE: (63978, 63979, 63980, 2)},
                                fecha=datetime.datetime(2026, 12, 3)))
        self.assertIn("NULLIF(LTRIM(RTRIM(RucEmisor)), '') IS NULL AND NOT EXISTS", sql)
        self.assertIn("= 3102332703", sql)
        sql.encode("ascii")


if __name__ == "__main__":
    unittest.main()
