# -*- coding: utf-8 -*-
"""03/12/2026 (MARINA): el .exe con Qt 6.12 no abre en Windows 10 LTSB 2016 (build 14393), lo que traen los CAPS
de Simphony. Qt 6.6.3 sí abre (probado allá). Construir exe.bat debe dejar PySide6 fijo en 6.6.3.1."""
import io
import os
import re
import unittest

import _base


class QtCompatible(unittest.TestCase):
    def test_pyside6_fijo_en_66(self):
        t = io.open(os.path.join(_base.HERRAMIENTAS, "Construir exe.bat"), encoding="latin-1").read()
        m = re.search(r"PySide6-Essentials(==[\d.]+)?", t)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "==6.6.3.1")


if __name__ == "__main__":
    unittest.main()
