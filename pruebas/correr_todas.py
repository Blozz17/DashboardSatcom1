# -*- coding: utf-8 -*-
"""Corre todas las pruebas de esta carpeta. Devuelve 0 si pasan. Uso: python pruebas\\correr_todas.py"""
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
r = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover(AQUI, pattern="test_*.py"))
sys.exit(0 if r.wasSuccessful() else 1)
