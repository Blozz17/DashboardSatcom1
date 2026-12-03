# -*- coding: utf-8 -*-
"""02/12/2026 (noche): seguimiento 1.1, la tendencia de las últimas revisiones en el Informe del día."""
import unittest
from datetime import datetime, timedelta

import _base  # noqa: F401
import seguimiento as S
import informe_dia as ID


def _p(n):
    return dict(origen="bd", id=str(n), numero="001-001-%09d" % n, tipo="ERROR", fecha="2026-12-01 10:00:00",
                accion="mismo")


class Tendencia(unittest.TestCase):
    def test_tendencia(self):
        d = S.cargar("/no/existe.json")
        ahora = datetime.now()
        S.registrar(d, [_p(i) for i in range(5)], "a", ahora - timedelta(days=2))
        S.registrar(d, [_p(i) for i in range(3)], "b", ahora - timedelta(days=1))
        seg = S.registrar(d, [_p(0)], "c", ahora)
        t = S.tendencia(seg)
        self.assertTrue(t.startswith("Últimas revisiones: 5 ("))
        self.assertTrue(t.endswith("→ 1 (hoy)"))
        self.assertIn("Últimas revisiones", ID.armar([_p(0)], [], {}, {}, seg=seg))

    def test_sin_historial(self):
        self.assertEqual(S.tendencia(None), "")
        d = S.cargar("/no/existe.json")
        self.assertEqual(S.tendencia(S.registrar(d, [], "a")), "")


if __name__ == "__main__":
    unittest.main()
