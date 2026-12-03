# -*- coding: utf-8 -*-
"""02/12/2026: FechaFin 01/01/0001 = fecha vacía del sistema, no «resolución VENCIDA» (falsa alarma en el inicio)."""
import unittest
from datetime import date

import _base  # noqa: F401
import pendientes as P
import resumen_hoy as RH


class FechaVacia(unittest.TestCase):
    def test_fecha_0001_no_avisa(self):
        self.assertEqual(P.por_vencer([], [dict(llave=44, SecuenciaFin=0, valor=5, FechaFin="0001-01-01")],
                                      hoy=date(2026, 12, 2)), [])

    def test_vencida_real_si_avisa(self):
        av = P.por_vencer([], [dict(llave=1, FechaFin="2026-11-01")], hoy=date(2026, 12, 2))
        self.assertEqual(len(av), 1)
        self.assertIn("VENCIDA", av[0]["mensaje"])

    def test_urgente_ignora_0001(self):
        self.assertFalse(RH._urgente("resolución VENCIDA el 01/01/0001"))
        self.assertTrue(RH._urgente("resolución VENCIDA el 01/11/2026"))


if __name__ == "__main__":
    unittest.main()
