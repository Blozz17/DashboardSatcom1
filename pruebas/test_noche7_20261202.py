# -*- coding: utf-8 -*-
"""02/12/2026 (noche, 7.ª tanda): pegar varios folios (de Excel o del correo del hotel) y revisarlos de una vez."""
import unittest

import _base  # noqa: F401
import pendientes as P
import resumen_hoy as RH


class FoliosPegados(unittest.TestCase):
    def test_columna_de_excel(self):
        self.assertEqual(RH.folios_de("4402\r\n4403\r\n4402\r\n\r\n4410\r\n"), ["4402", "4403", "4410"])

    def test_texto_del_correo(self):
        t = "Buenas, no facturaron los folios 4402, 4403 y FE160001 (del 01/12). Gracias."
        self.assertEqual(RH.folios_de(t), ["4402", "4403", "FE160001"])           # «01/12» es fecha corta: no

    def test_numeros_y_guiones(self):
        self.assertEqual(RH.folios_de("001-001-000183188; 002-001-000000005"), ["001-001-000183188", "002-001-000000005"])

    def test_sin_folios(self):
        self.assertEqual(RH.folios_de("hola que tal"), [])
        self.assertEqual(RH.folios_de(None), [])
        self.assertEqual(len(RH.folios_de(" ".join(str(1000 + i) for i in range(500)))), 200)

    def test_lista_corta(self):
        self.assertEqual(P._lista_corta(["1", "2"]), "1, 2")
        self.assertEqual(P._lista_corta([str(i) for i in range(8)]), "0, 1, 2, 3, 4 y 3 más")


if __name__ == "__main__":
    unittest.main()
