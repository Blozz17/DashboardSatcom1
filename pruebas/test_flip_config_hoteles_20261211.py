# -*- coding: utf-8 -*-
"""flip_rx 1.25: dos hoteles con el mismo NIT (BHA = punto BGF, BIH = punto CMF) no se mezclan al crear la config desde trama."""
import json
import os
import unittest

import _base
import flip_rx as F


def trama(punto, prefijo, estab="001", ruc="9007982693", cod="19"):
    return ('<?xml version="1.0"?><Requerimiento><Codigo>01</Codigo><CodigoEmisor>%s</CodigoEmisor>'
            '<RazonSocialEmisor>Hotel %s</RazonSocialEmisor><Establecimiento>%s</Establecimiento><Punto>%s</Punto>'
            '<RucEmisor>%s</RucEmisor><NumeroDocumento>%s1</NumeroDocumento>'
            '<ResolucionFiscal><Resolucion>111</Resolucion><Prefijo>%s</Prefijo></ResolucionFiscal>'
            '</Requerimiento>') % (cod, punto, estab, punto, ruc, prefijo, prefijo)


def tx(hotel, bill):
    return dict(hotel=hotel, bill=bill, folio=bill, fiscalid="", json={"DocumentInfo": {"HotelCode": hotel}})


class DosPuntos(unittest.TestCase):
    def setUp(self):
        self.dir = _base.temporal()
        self.cfg = os.path.join(self.dir, "trama_config.json")
        self.viejo = F.ruta_trama_config
        F.ruta_trama_config = lambda: self.cfg
        self.bha = os.path.join(self.dir, "bha.xml")
        self.bih = os.path.join(self.dir, "bih.xml")
        open(self.bha, "w", encoding="utf-8").write(trama("BGF", "FEB", ruc="900798269", cod="7"))
        open(self.bih, "w", encoding="utf-8").write(trama("CMF", "FEI", cod="8"))

    def tearDown(self):
        F.ruta_trama_config = self.viejo

    def test_cada_trama_su_hotel(self):
        F.crear_config_desde_trama(self.bha, "BHA", [])
        F.crear_config_desde_trama(self.bih, "BIH", [])
        c = json.load(open(self.cfg, encoding="utf-8"))
        self.assertEqual(sorted(c), ["BHA", "BIH"])
        self.assertEqual(c["BHA"]["Punto"], "BGF")
        self.assertEqual(c["BIH"]["Punto"], "CMF")
        self.assertEqual(c["BHA"]["Resoluciones"]["FACTURA"]["Prefijo"], "FEB")
        self.assertEqual(c["BIH"]["Resoluciones"]["FACTURA"]["Prefijo"], "FEI")
        self.assertNotEqual(c["BHA"]["CodigoEmisor"], c["BIH"]["CodigoEmisor"])

    def test_lote_con_hotel_por_trama(self):
        inf = F.validar_tramas([self.bha, self.bih], {self.bha: "BHA", self.bih: "BIH"}, [])
        c = json.load(open(self.cfg, encoding="utf-8"))
        self.assertEqual(sorted(c), ["BHA", "BIH"])

    def test_reconoce_por_punto_despues(self):
        F.crear_config_desde_trama(self.bha, "BHA", [])
        F.crear_config_desde_trama(self.bih, "BIH", [])
        r = F.procesar_trama(self.bih, None, [])                  # sin decir el hotel
        self.assertEqual(r["hotel"], "BIH")
        _, raiz = F.leer_trama(self.bha)
        self.assertEqual(F.hotel_por_punto(raiz), "BHA")

    def test_folio_solo_del_hotel_elegido(self):
        _, raiz = F.leer_trama(self.bih)                           # NumeroDocumento FEI1 -> sin FOLIO: busca por CodigoControl
        raiz.find("NumeroDocumento")
        from xml.etree import ElementTree as ET
        ic = ET.SubElement(raiz, "InformacionAdicional")
        c = ET.SubElement(ic, "Campo"); ET.SubElement(c, "Descripcion").text = "BILLNO"; ET.SubElement(c, "Valor").text = "500"
        txs = [tx("BHA", "500"), tx("BIH", "500")]                # mismo BillNo en los dos hoteles
        self.assertEqual(F.buscar_tx_de_trama(raiz, txs, "BIH")["hotel"], "BIH")
        self.assertEqual(F.buscar_tx_de_trama(raiz, txs, "BHA")["hotel"], "BHA")


if __name__ == "__main__":
    unittest.main()
