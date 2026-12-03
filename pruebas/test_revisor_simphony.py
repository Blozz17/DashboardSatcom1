# -*- coding: utf-8 -*-
"""Revisor de Simphony 1.0: estados de los cheques, mapeos faltantes y T-SQL."""
import os
import time
import unittest

import _base  # noqa: F401
import revisor_simphony as R


def payload(chq, tender, idx, sc=None):
    cargos = ('<ServiceChargeList><ServiceCharge><OraPayloadField name="ObjectNumber" value="%s"/></ServiceCharge>'
              '</ServiceChargeList>' % sc) if sc else ""
    return ('<?xml version="1.0" encoding="utf-16"?><OraPayloadEntity><Check><Header>'
            '<OraPayloadField name="CheckNumber" value="%s"/><OraPayloadField name="RVC" value="2"/>'
            '<OraPayloadField name="Total" value="22.40"/><OraPayloadField name="BusinessDate" value="2026-11-27T14:00:00"/>'
            '</Header><MenuItemList><MenuItem><OraPayloadField name="Name" value="HAMB"/><TaxList><Tax Index="%s" TaxId="%s"/>'
            '</TaxList></MenuItem></MenuItemList>%s<TenderMediaList><TenderMedia><OraPayloadField name="ObjectNumber" value="%s"/>'
            '<OraPayloadField name="Name" value="PAGO"/><OraPayloadField name="Total" value="22.40"/></TenderMedia>'
            '</TenderMediaList></Check></OraPayloadEntity>') % (chq, idx, idx, cargos, tender)


def resp(cod, motivo=""):
    return ('<Header><OraPayloadResponseCode>%s</OraPayloadResponseCode><OraPayloadResponseRejectReason>%s'
            '</OraPayloadResponseRejectReason></Header>') % (cod, motivo)


class Revisor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        b = _base.temporal()
        cls.doc, cls.res = os.path.join(b, "Documents"), os.path.join(b, "Resources")
        for a, c in R.CARPETAS:
            os.makedirs(os.path.join(cls.doc, a, c))
        os.makedirs(cls.res)
        g = lambda n: "a3f89e1b-4567-4890-a123-bcdef01234%02d" % n
        w = lambda p, t, enc="utf-8": open(os.path.join(cls.doc, p), "w", encoding=enc).write(t)
        w("Requests/CREATED/%s.xml" % g(1), payload(101, 1, 1), "utf-16")
        w("Requests/APPROVED/%s.xml" % g(1), payload(101, 1, 1), "utf-16")
        w("Responses/APPROVED/%s.xml" % g(1), resp(1))
        w("Requests/REJECTED/%s.xml" % g(2), payload(102, 15, 1))
        w("Responses/REJECTED/%s.xml" % g(2), resp(0, "Regla: FAJ26, Rechazo: forma de pago no valida"))
        w("Requests/CREATED/%s.xml" % g(3), payload(103, 1, 9, sc=13))
        viejo = time.time() - 3600
        os.utime(os.path.join(cls.doc, "Requests/CREATED/%s.xml" % g(3)), (viejo, viejo))
        w("Requests/CREATED/%s.xml" % g(4), payload(104, 1, 1))
        w("Requests/REJECTED/%s.xml" % g(5), payload(105, 1, 1))
        w("Responses/REJECTED/%s.xml" % g(5), resp(0, "CLAVE ACCESO EN PROCESAMIENTO"))
        open(os.path.join(cls.res, "TenderMediaMapping.xml"), "w").write(
            '<OraPayloadConfig><TenderMediaList><OraConfigTenderMedia field="EFECTIVO" objectNumber="1" value="01"/>'
            '</TenderMediaList></OraPayloadConfig>')
        open(os.path.join(cls.res, "TaxMappingV2.xml"), "w").write('<TaxList><OraConfigTax field="IVA" Index="1" FiscalCode="01"/></TaxList>')
        open(os.path.join(cls.res, "ServiceChargeMapping.xml"), "w").write(
            '<OraPayloadConfig><ServiceChargeList><OraConfigServiceCharge field="PROP" CodigoPropina="99"/></ServiceChargeList></OraPayloadConfig>')

    def test_estados(self):
        fs = {f["cheque"]: (f["estado"], len(f["faltan"])) for f in R.revisar(self.doc, self.res)["filas"]}
        self.assertEqual(fs, {"101": ("APROBADO", 0), "102": ("RECHAZADO", 1), "103": ("SIN RESPUESTA", 2),
                              "104": ("EN CURSO", 0), "105": ("RECHAZADO", 0)})

    def test_causa_del_doctor(self):
        f = {f["cheque"]: f for f in R.revisar(self.doc, self.res)["filas"]}
        self.assertIn("procesamiento", f["105"]["causa"].lower())
        self.assertIn("FAJ26", f["102"]["causa"])

    def test_filtro_cheque(self):
        self.assertEqual([f["cheque"] for f in R.revisar(self.doc, self.res, "102")["filas"]], ["102"])

    def test_sin_resources(self):
        res = R.revisar(self.doc, "")
        self.assertTrue(all(not f["faltan"] for f in res["filas"]))
        self.assertTrue(any("Sin carpeta Resources" in l for l in R.resumen(res)))

    def test_sql(self):
        self.assertIn("TF_CHECK_NUM IN ('102', '103')", R.sql_fiscaldb(["102", "103"]))
        self.assertIn("TF_ESTADO <> 0", R.sql_fiscaldb([]))


if __name__ == "__main__":
    unittest.main()
