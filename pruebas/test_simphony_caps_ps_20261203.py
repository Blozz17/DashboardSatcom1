# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): rescate manual en el CAPS de lo que quedó en NoAuthorizedPayloads. Reprocesador Simphony 1.12.4
arma un PowerShell de solo lectura que busca dentro de los XML la lista del cliente (cheque o factura)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reprocesador_simphony as RS  # noqa: E402


class PsCaps(unittest.TestCase):
    def test_ascii_y_lista(self):
        ps = RS.ps_buscar_no_autorizados("11785, FE100006  0000000007;ñandú")
        ps.encode("ascii")
        self.assertIn("$Buscar = @('11785', 'FE100006', '0000000007', 'and')", ps)
        self.assertIn("NoAuthorizedPayloads", ps)
        self.assertIn("$Copiar = $false", ps)

    def test_solo_lectura(self):
        ps = RS.ps_buscar_no_autorizados("1")
        for peligro in ("Remove-Item", "Move-Item", "Set-Content", "Invoke-RestMethod", "Invoke-WebRequest", "Out-File"):
            self.assertNotIn(peligro, ps)
        self.assertNotIn("__", ps.replace("__' + $x.Name", ""))          # no quedan marcadores sin reemplazar

    def test_comillas_y_fechas(self):
        ps = RS.ps_buscar_no_autorizados("A'B", desde="01/12/2026", copiar=True, extra=[r"\\CAPS\C$\Originales"])
        self.assertIn("$Desde  = '01/12/2026'", ps)
        self.assertIn("$Copiar = $true", ps)
        self.assertIn(r"'\\CAPS\C$\Originales'", ps)
        self.assertIn("'AB'", ps)                                          # la comilla no rompe el script
        with self.assertRaises(ValueError):
            RS.ps_buscar_no_autorizados("1", desde="2026-12-01")

    def test_sin_lista(self):
        self.assertIn("$Buscar = @()", RS.ps_buscar_no_autorizados(""))


if __name__ == "__main__":
    unittest.main()
