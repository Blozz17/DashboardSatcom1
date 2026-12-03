# -*- coding: utf-8 -*-
"""03/12/2026 (Julian): en «2 · Buscar en carpetas» el mismo campo busca por cheque o por número de factura
(completo o dígitos finales); las carpetas sin \\Api van en la lista por defecto."""
import os
import shutil
import tempfile
import unittest

import _base  # noqa: F401
import reprocesador_simphony as R

REQ = ('<Requerimiento><InformacionAdicional><Campo><Descripcion>CHECKNUMBER</Descripcion><Valor>4402</Valor></Campo>'
       '</InformacionAdicional><Codigo>01</Codigo><NumeroDocumento>FE100006</NumeroDocumento>'
       '<FechaEmision>2026-12-02</FechaEmision><ClaveAcceso></ClaveAcceso></Requerimiento>')
REQ2 = ('<Requerimiento><InformacionAdicional><Campo><Descripcion>CheckNumber </Descripcion><Valor>5501</Valor></Campo>'
        '</InformacionAdicional><Codigo>01</Codigo><NumeroDocumento>00100001010000012345</NumeroDocumento>'
        '</Requerimiento>')
PAY = '<OraPayloadEntity><Check CheckNum="7777"><Header/></Check></OraPayloadEntity>'


class BuscarFactura(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.req = os.path.join(self.t, "NoAuthorizedRequerimientosSAT")
        self.pay = os.path.join(self.t, "NoAuthorizedPayloads")
        os.makedirs(self.req)
        os.makedirs(self.pay)
        for carpeta, nombre, txt in ((self.req, "RequerimientoSATSec_FE-FE100006-02-12-2026-09_57_33.xml", REQ),
                                     (self.req, "RequerimientoSATSec_00001-0000012345-01-12-2026-10_00_00.xml", REQ2),
                                     (self.pay, "PayloadSec_SETT-SETT1234-02-12-2026-09_57_33.xml", PAY)):
            with open(os.path.join(carpeta, nombre), "w", encoding="utf-8") as f:
                f.write(txt)
        self.rutas = [("Carpeta", self.req), ("Carpeta", self.pay)]

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def _arch(self, aguja):
        return sorted(d["archivo"] for d in R.escanear(self.rutas, aguja))

    def test_cheque_y_factura_completa(self):
        self.assertEqual(self._arch("4402"), ["RequerimientoSATSec_FE-FE100006-02-12-2026-09_57_33.xml"])
        self.assertEqual(self._arch("FE100006"), ["RequerimientoSATSec_FE-FE100006-02-12-2026-09_57_33.xml"])
        self.assertEqual(self._arch("SETT1234"), ["PayloadSec_SETT-SETT1234-02-12-2026-09_57_33.xml"])
        self.assertEqual(self._arch("001-0000-1010000012345"), ["RequerimientoSATSec_00001-0000012345-01-12-2026-10_00_00.xml"])
        self.assertEqual(self._arch("5501"), ["RequerimientoSATSec_00001-0000012345-01-12-2026-10_00_00.xml"])   # «CheckNumber »
        self.assertEqual(len(self._arch("")), 3)

    def test_digitos_finales(self):
        self.assertEqual(self._arch("12345"), ["RequerimientoSATSec_00001-0000012345-01-12-2026-10_00_00.xml"])
        self.assertEqual(self._arch("100006"), ["RequerimientoSATSec_FE-FE100006-02-12-2026-09_57_33.xml"])
        self.assertEqual(self._arch("1234"), ["PayloadSec_SETT-SETT1234-02-12-2026-09_57_33.xml"])
        self.assertEqual(self._arch("99999"), [])

    def test_columna_factura(self):
        por = {d["archivo"]: d for d in R.escanear(self.rutas)}
        self.assertEqual(por["RequerimientoSATSec_FE-FE100006-02-12-2026-09_57_33.xml"]["factura"], "FE100006")
        self.assertEqual(por["PayloadSec_SETT-SETT1234-02-12-2026-09_57_33.xml"]["factura"], "SETT-SETT1234")
        self.assertEqual(por["RequerimientoSATSec_FE-FE100006-02-12-2026-09_57_33.xml"]["cheque"], "4402")

    def test_carpetas_sin_api_por_defecto(self):
        rutas = [os.path.normcase(r) for _, r in R.rutas_pendientes(None, mysatcom_config="")]
        base = os.path.dirname(R.RUTA_APPSETTINGS)
        for n in ("NoAuthorizedRequerimientosSAT", "NoAuthorizedPayloads", "ErrorRequerimientosSAT"):
            self.assertIn(os.path.normcase(os.path.join(base, n)), rutas)
            self.assertIn(os.path.normcase(os.path.join(base, "Api", n)), rutas)


if __name__ == "__main__":
    unittest.main()
