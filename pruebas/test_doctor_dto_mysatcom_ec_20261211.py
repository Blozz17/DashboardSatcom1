# -*- coding: utf-8 -*-
"""Doctor: DTO de Ecuador como lo baja mySatcom (Simphony): líneas con <SubTotal> (sin <Total>) y sin <Pais>.
Antes sumaba Detalles 0 y avisaba «No cuadra, diferencia -16»; y mostraba «país ?». Datos inventados."""
import os
import unittest

import _base
import doctor_tramas as DT

CLAVE_EC = "0412202601059171489900120010020002440460024404610"          # 49 dígitos

LINEA = ("<Detalle id=\"%d\"><Cantidad>2.000</Cantidad><Descuento>0.00</Descuento><SubTotal>%s</SubTotal>"
         "<Producto><Codigo>1</Codigo><Descripcion>Item</Descripcion><ValorUnitario>%s</ValorUnitario></Producto>"
         "<Impuestos><Impuesto><CodigoImpuesto>2</CodigoImpuesto><Impuesto /><CodigoPorcentaje>4</CodigoPorcentaje>"
         "<Porcentaje>15</Porcentaje><BaseImponible>%s</BaseImponible><Valor>%s</Valor></Impuesto></Impuestos></Detalle>")


def dto(clave=CLAVE_EC, total="20.00", pais=""):
    return ("<?xml version=\"1.0\" encoding=\"utf-8\"?><Requerimiento>"
            + ("<Pais>%s</Pais>" % pais if pais else "") +
            "<Codigo>01</Codigo><Descripcion>FACTURA</Descripcion><NumeroDocumento>000000001</NumeroDocumento>"
            "<TotalSinImpuestos>16.00</TotalSinImpuestos><TotalConImpuestos>%s</TotalConImpuestos>"
            "<Impuestos><Impuesto><CodigoImpuesto>2</CodigoImpuesto><Impuesto>IVA</Impuesto><CodigoPorcentaje>4</CodigoPorcentaje>"
            "<Porcentaje>15</Porcentaje><BaseImponible>16.00</BaseImponible><Valor>2.40</Valor></Impuesto></Impuestos>"
            "<Pagos><Pago><FormaPagoEcuador>OTROS</FormaPagoEcuador><Total>20.00</Total></Pago></Pagos>"
            "<EstadoComprobante>No Autorizado</EstadoComprobante><ClaveAcceso>%s</ClaveAcceso><Propina>1.60</Propina>"
            "<RucEmisor>1790000000001</RucEmisor><Procesar>true</Procesar>"
            "<Cliente><TipoIdentificacion>07</TipoIdentificacion><NumeroIdentificacion>9999999999999</NumeroIdentificacion>"
            "<RazonSocial>CONSUMIDOR FINAL</RazonSocial></Cliente>"
            "<Detalles>%s%s</Detalles></Requerimiento>") % (
        total, clave, LINEA % (1, "11.20", "5.60", "11.20", "1.68"), LINEA % (2, "4.80", "2.40", "4.80", "0.72"))


def diag(xml):
    d = _base.temporal()
    ruta = os.path.join(d, "DTO_prueba.xml")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(xml)
    return DT.diagnosticar(ruta)


class DtoMySatcom(unittest.TestCase):
    def test_cuadra_con_subtotal_y_no_avisa(self):
        x = diag(dto())
        titulos = " | ".join(h["titulo"] for h in x["hallazgos"])
        self.assertNotIn("No cuadra", titulos)

    def test_si_de_verdad_no_cuadra_avisa(self):
        x = diag(dto(total="25.00"))
        self.assertTrue(any(h["titulo"].startswith("No cuadra") for h in x["hallazgos"]))

    def test_pais_por_la_clave_de_acceso(self):
        x = diag(dto())
        self.assertEqual((x["pais"], x["pais_nombre"]), ("EC", "Ecuador"))

    def test_pais_declarado_manda(self):
        self.assertEqual(diag(dto(pais="Colombia"))["pais"], "CO")

    def test_sin_clave_no_adivina(self):
        self.assertEqual(diag(dto(clave=""))["pais"], "")
        self.assertEqual(DT.pais_por_clave("123"), "")
        self.assertEqual(DT.pais_por_clave("506" + "1" * 47), "Costa Rica")


class FechaEc(unittest.TestCase):
    CAB = ("<Requerimiento><FechaEmision>04/12/2026</FechaEmision><FechaEmisionPais>04/12/2026 00:00:00</FechaEmisionPais>"
           "<FechaEmisionFormatoPais>04/12/2026</FechaEmisionFormatoPais><EstadoComprobante>No Autorizado</EstadoComprobante>"
           "<ClaveAcceso>%s</ClaveAcceso><FechaIN>05/12/2026 11:41:21</FechaIN><IdRequerimiento>77</IdRequerimiento></Requerimiento>")

    def test_pone_la_fecha_de_hoy_en_su_formato_y_quita_la_clave(self):
        from datetime import datetime
        hoy = datetime(2026, 12, 11, 15, 0)
        t = DT.fecha_hoy_texto(self.CAB % CLAVE_EC, hoy)
        self.assertIn("<FechaEmision>11/12/2026</FechaEmision>", t)
        self.assertIn("<FechaEmisionPais>11/12/2026 00:00:00</FechaEmisionPais>", t)
        self.assertIn("<FechaEmisionFormatoPais>11/12/2026</FechaEmisionFormatoPais>", t)
        for campo in ("ClaveAcceso", "EstadoComprobante", "FechaIN"):
            self.assertNotIn(campo, t)
        self.assertIn("<IdRequerimiento>77</IdRequerimiento>", t)

    def test_formato_iso_y_0001_no_se_toca(self):
        from datetime import datetime
        t = DT.fecha_hoy_texto("<R><FechaEmision>2026-12-04T10:11:12</FechaEmision>"
                               "<FechaEmisionPais>0001-01-01T00:00:00</FechaEmisionPais></R>", datetime(2026, 12, 11))
        self.assertIn("<FechaEmision>2026-12-11T10:11:12</FechaEmision>", t)
        self.assertIn("<FechaEmisionPais>0001-01-01T00:00:00</FechaEmisionPais>", t)

    def test_diagnostico_ec_ofrece_el_arreglo_y_la_correccion_lo_aplica(self):
        x = diag(dto().replace("<Codigo>01</Codigo>", "<Codigo>01</Codigo><FechaEmision>04/12/2026</FechaEmision>", 1))
        h = [h for h in x["hallazgos"] if h["fix"] == "ec_fecha_hoy"]
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["nivel"], "ERROR")
        t, hechas = DT.corregir_texto(open(x["archivo"], encoding="utf-8").read(), ["ec_fecha_hoy"])
        self.assertIn(DT.hora_pais("EC").strftime("%d/%m/%Y"), t)
        self.assertNotIn("ClaveAcceso", t)

    def test_texto_real_de_mysatcom_se_reconoce(self):
        import re
        msg = ("Error: La fecha de emisión del comprobante (2026-12-04) es diferente a la fecha de proceso autorizada "
               "(2026-12-05).")
        import json
        with open(os.path.join(_base.HERRAMIENTAS, "reglas_pais.json"), encoding="utf-8") as f:
            m = [x for x in json.load(f)["mensajes"] if x["pais"] == "EC" and re.search(x["patron"], msg, re.I)]
        self.assertTrue(m)
        self.assertEqual(m[0].get("fix"), "ec_fecha_hoy")

    def test_impuesto_vacio_en_dto_de_mysatcom_es_aviso(self):
        x = diag(dto().replace("<Codigo>01</Codigo>", "<Codigo>01</Codigo><IdRequerimiento>77</IdRequerimiento>", 1))
        h = [h for h in x["hallazgos"] if h["titulo"].startswith("Impuestos incompletos")]
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["nivel"], "AVISO")

    def test_hoy_no_marca_nada(self):
        hoy = DT.hora_pais("EC").strftime("%d/%m/%Y")
        x = diag(dto().replace("<Codigo>01</Codigo>", "<Codigo>01</Codigo><FechaEmision>%s</FechaEmision>" % hoy, 1))
        self.assertFalse([h for h in x["hallazgos"] if h["fix"] == "ec_fecha_hoy"])


if __name__ == "__main__":
    unittest.main()
