# -*- coding: utf-8 -*-
"""Ecuador SRI 52 (Giardini, factura 000035763): el pago 325.50 y TotalImpuesto 39.06 están bien, pero los Detalles
solo traen 214.80 de base: falta un cargo de 45.60 + IVA 6.84 = 52.44. El Doctor lo detecta, no propone bajar el
total (ec_total) y lo corrige sumándolo al único detalle."""
import os
import tempfile
import unittest
import _base  # noqa: F401
import doctor_tramas as D

XML = """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <InformacionAdicional><Campo id="1"><Descripcion>BILL NO</Descripcion><Valor>1</Valor></Campo>
  <Campo id="1"><Descripcion>FOLIO</Descripcion><Valor>2</Valor></Campo></InformacionAdicional>
  <ConceptoEmision>EVENTOS:$325.5</ConceptoEmision>
  <Codigo>01</Codigo><NumeroDocumento>000035763</NumeroDocumento>
  <TotalSinImpuestos>214.80</TotalSinImpuestos>
  <TotalConImpuestos>273.06</TotalConImpuestos>
  <ResumenComprobante><TotalImpuesto>39.06</TotalImpuesto><TotalComprobante>325.5</TotalComprobante></ResumenComprobante>
  <Impuestos><Impuesto><CodigoImpuesto>2</CodigoImpuesto><CodigoPorcentaje>4</CodigoPorcentaje><Porcentaje>15.00</Porcentaje>
    <BaseImponible>214.80</BaseImponible><Valor>32.22</Valor></Impuesto></Impuestos>
  <Pagos><Pago><CodigoFormaPago>20</CodigoFormaPago><Total>325.50</Total></Pago></Pagos>
  <Propina>26.04</Propina><Pais>Ecuador</Pais><Procesar>true</Procesar>
  <Detalles><Detalle id="1"><Cantidad>1</Cantidad><SubTotal>214.80</SubTotal><Total>214.80</Total>
    <Producto id="2"><Descripcion>EVENTOS</Descripcion><ValorUnitario>214.80</ValorUnitario></Producto>
    <Impuestos><Impuesto><CodigoImpuesto>2</CodigoImpuesto><Porcentaje>15.00</Porcentaje>
      <BaseImponible>214.80</BaseImponible><Valor>32.22</Valor></Impuesto></Impuestos></Detalle></Detalles>
</Requerimiento>"""


class FaltaDetalle(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ruta = os.path.join(self.d, "ec.xml")
        with open(self.ruta, "w", encoding="utf-8") as f:
            f.write(XML)

    def test_detecta_y_no_propone_bajar_total(self):
        r = D.diagnosticar(self.ruta)
        fixes = [h["fix"] for h in r["hallazgos"]]
        self.assertIn("ec_falta_detalle", fixes)
        self.assertNotIn("ec_total", fixes)
        h = [h for h in r["hallazgos"] if h["fix"] == "ec_falta_detalle"][0]
        self.assertIn("45.60", h["titulo"])
        self.assertIn("52.44", h["titulo"])

    def test_corrige_y_cuadra(self):
        nuevo, hechas = D.corregir_texto(XML, ["ec_total", "ec_falta_detalle"])   # aunque venga ec_total, no baja el total
        self.assertTrue(hechas)
        for t in ("<TotalSinImpuestos>260.40<", "<TotalConImpuestos>325.50<", "<SubTotal>260.40<", "<Valor>39.06<"):
            self.assertIn(t, nuevo)
        self.assertNotIn("<TotalComprobante>273.06", nuevo)
        with open(self.ruta, "w", encoding="utf-8") as f:
            f.write(nuevo)
        r = D.diagnosticar(self.ruta)
        self.assertFalse([h for h in r["hallazgos"] if h["nivel"] == "ERROR"])

    def test_total_mal_sigue_siendo_ec_total(self):
        malo = XML.replace("<TotalComprobante>325.5<", "<TotalComprobante>0<")
        import xml.etree.ElementTree as ET
        self.assertIsNone(D.falta_detalle_ec(ET.fromstring(malo.split("?>", 1)[1])))
        self.assertIsNotNone(D.falta_detalle_ec(ET.fromstring(XML.split("?>", 1)[1])))


if __name__ == "__main__":
    unittest.main()
