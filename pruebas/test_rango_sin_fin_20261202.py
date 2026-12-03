# -*- coding: utf-8 -*-
"""02/12/2026: SecuenciaFin 0 o vacío = punto sin rango (CR, PA, EC), no «rango AGOTADO» (falsa alarma en el inicio)."""
import unittest
from datetime import date

import _base  # noqa: F401
import pendientes as P
import resumen_hoy as RH


class RangoSinFin(unittest.TestCase):
    def test_fin_cero_no_avisa(self):
        secs = [dict(llave="44", valor="5", SecuenciaFin="0", Prefijo="", Resolucion=""),
                dict(llave="45", valor="5", SecuenciaFin="", Prefijo="")]
        self.assertEqual(P.por_vencer([], secs, dias=7, hoy=date(2026, 12, 2)), [])

    def test_agotado_real_si_avisa(self):
        av = P.por_vencer([], [dict(llave="1", valor="11", SecuenciaFin="10", Prefijo="FE")], dias=7, hoy=date(2026, 12, 2))
        self.assertEqual(len(av), 1)
        self.assertIn("AGOTADO", av[0]["mensaje"])

    def test_urgente_ignora_fin_cero(self):
        self.assertFalse(RH._urgente("rango AGOTADO (fin 0, siguiente 5)"))
        self.assertTrue(RH._urgente("rango AGOTADO (fin 100, siguiente 101)"))


if __name__ == "__main__":
    unittest.main()
