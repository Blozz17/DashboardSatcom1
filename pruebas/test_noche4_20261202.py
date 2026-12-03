# -*- coding: utf-8 -*-
"""02/12/2026 (noche): Extractor RX 1.23, el consecutivo de Colombia escrito con prefijo se limpia y se avisa."""
import unittest

import _base  # noqa: F401
import flip_rx as F


class ConsecutivoCO(unittest.TestCase):
    def test_limpiar(self):
        self.assertEqual(F.limpiar_consecutivo_co("SETT1234", "SETT")[0], "1234")
        self.assertEqual(F.limpiar_consecutivo_co("sett-001234", "SETT")[0], "001234")
        self.assertEqual(F.limpiar_consecutivo_co("FE 99", "FE")[0], "99")
        self.assertEqual(F.limpiar_consecutivo_co("1234", "SETT"), ("1234", ""))
        self.assertEqual(F.limpiar_consecutivo_co("", "SETT"), ("", ""))
        v, aviso = F.limpiar_consecutivo_co("ABC12", "SETT")
        self.assertEqual(v, "ABC12")
        self.assertIn("no es solo números", aviso)
        self.assertIn("sin prefijo SETT", F.limpiar_consecutivo_co("SETT1234", "SETT")[1])


if __name__ == "__main__":
    unittest.main()
