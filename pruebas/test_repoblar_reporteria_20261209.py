# -*- coding: utf-8 -*-
"""Repoblar reportería (diagnostico_sp 1.4). Sin BD: conexión y consultas falsas."""
import datetime
import os
import unittest

import _base  # noqa: F401
import diagnostico_sp as D
import satcom_sesion as SES


class Cursor:
    def __init__(self, conjuntos):
        self.conjuntos, self.i, self.llamadas = conjuntos, 0, []

    def execute(self, sql, params=()):
        self.llamadas.append((sql, params))

    @property
    def description(self):
        c = self.conjuntos[self.i]
        return [(n,) for n in c] if c else None

    def fetchall(self):
        return []

    def nextset(self):
        self.i += 1
        return self.i < len(self.conjuntos)


class Cn:
    def __init__(self, conjuntos):
        self.cur, self.cerrada, self.timeout = Cursor(conjuntos), False, 120

    def cursor(self):
        return self.cur

    def close(self):
        self.cerrada = True


class Reporteria(unittest.TestCase):
    def setUp(self):
        os.chdir(_base.temporal())
        self.antes = SES.solo_lectura
        SES.solo_lectura = lambda: False

    def tearDown(self):
        SES.solo_lectura = self.antes

    def test_rango(self):
        self.assertEqual(D.rango_reporteria("2026-10-31", "2026-10-31")[0], datetime.date(2026, 10, 31))
        self.assertRaises(ValueError, D.rango_reporteria, "2026-10-31", "2026-10-30")
        self.assertRaises(ValueError, D.rango_reporteria, "2026-01-01", "2026-10-30")

    def test_sql_por_pais(self):
        self.assertIn("com_aux_resumen_CR", D.sql_diagnostico(506))
        self.assertNotIn("com_informacion_impuestos", D.sql_diagnostico(506))
        self.assertIn("com_informacion_impuestos", D.sql_diagnostico(57))
        self.assertIn("NOT IN (14)", D.sql_diagnostico(504))
        for pais in D.RESUMEN_PAIS:
            self.assertEqual(D.sql_diagnostico(pais).count("?"), 2)

    def test_repoblar_sin_borrar_y_orden_de_fechas(self):
        self.assertIn("@borrar = 0", D.sql_repoblar())
        cn = Cn([["a"], None])
        ok = D.repoblar_reporteria({}, 506, "2026-10-30", "2026-10-31", "REPOBLAR", conectar=lambda c, b: cn)
        self.assertTrue(ok)
        self.assertTrue(cn.cerrada)
        self.assertEqual(cn.timeout, 0)
        self.assertEqual(cn.cur.llamadas[0][1], (506, datetime.date(2026, 10, 31), datetime.date(2026, 10, 30)))

    def test_ya_hay_otra_ejecucion(self):
        cn = Cn([["Procedimiento", "FechaInicio"]])
        self.assertFalse(D.repoblar_reporteria({}, 506, "2026-10-31", "2026-10-31", "REPOBLAR",
                                               conectar=lambda c, b: cn))

    def test_sin_palabra_o_con_candado_no_conecta(self):
        def no(c, b):
            raise AssertionError("no debía conectar")
        self.assertRaises(ValueError, D.repoblar_reporteria, {}, 506, "2026-10-31", "2026-10-31", "si", conectar=no)
        SES.solo_lectura = lambda: True
        self.assertRaises(SES.SoloLectura, D.repoblar_reporteria, {}, 506, "2026-10-31", "2026-10-31", "REPOBLAR",
                          conectar=no)

    def test_sp_invalido(self):
        self.assertRaises(ValueError, D.sql_repoblar, "x]; DROP TABLE y;--")

    def test_script_ssms(self):
        t = D.script_ssms_reporteria(506, "2026-10-31", "2026-10-31")
        t.encode("ascii")
        self.assertNotIn("?", t)
        self.assertIn("-- EXEC sat_comprobante.dbo.[spct_reproceso_resumen_by_pais] @pais = 506, @borrar = 0, "
                      "@fechaFin = '20261031', @fechaInicio = '20261031';", t)
        self.assertIn(">= '20261031' AND a.co_fecha_in < '20261101'", t)

    def test_diagnosticar(self):
        def consultar(sql, p=()):
            if "OBJECT_ID" in sql:
                return [], [(1,)]
            if "co_estatus, COUNT" in sql:
                return [], [(10, 16), (20, 1)]
            return [], [("2026-10-31", 180, 3)]
        r = D.diagnosticar_reporteria({}, 506, "2026-10-31", "2026-10-31", consultar)
        self.assertEqual((r["docs"], r["faltan"]), (180, 3))
        self.assertIn("estado 10 (rechazado): 16", D.texto_reporteria(r))


if __name__ == "__main__":
    unittest.main()
