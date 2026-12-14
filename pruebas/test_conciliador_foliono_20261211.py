# -*- coding: utf-8 -*-
"""Conciliador 1.3: agrupa los intentos por FolioNo (hotel|FolioNo|tipo), no por id_externo.
Caso de origen (HRSJ 03/12): id_externo = FiscalFolioId cambia en cada envio de Opera. Datos inventados."""
import base64
import gzip
import json
import struct
import unittest

import _base  # noqa: F401
import conciliador as CO


def trama(folio, hotel="HTLX", tipo="FACTURA", bill="900", relleno=0):
    js = {"DocumentInfo": {"HotelCode": hotel, "FolioType": tipo, "BillNo": bill, "CountryCode": "CR",
                           "Relleno": "x" * relleno},
          "FolioInfo": {"FolioHeaderInfo": {"FolioNo": folio, "BillNo": bill}}}
    datos = gzip.compress(json.dumps(js).encode("utf-8"))
    return base64.b64encode(struct.pack("<i", len(datos)) + datos).decode()


def fila(i, ext, num, estado, fecha, folio="", hotel="HTLX", tipo="FACTURA"):
    return dict(id=i, id_externo=ext, numero_comprobante=num, estado=estado, fecha_in=fecha,
                folio=folio, hotel=hotel, tipo=tipo)


class Cabecera(unittest.TestCase):
    def test_lee_folio(self):
        self.assertEqual(CO.cabecera_trama(trama("12345"))["folio"], "12345")

    def test_folio_al_final_del_json(self):
        self.assertEqual(CO.cabecera_trama(trama("777", relleno=20000))["folio"], "777")

    def test_sin_folio(self):
        self.assertNotIn("folio", CO.cabecera_trama("no es una trama"))


class Agrupa(unittest.TestCase):
    def test_reenvio_con_otro_id_externo_no_es_pendiente(self):
        filas = [fila(1, "EXT-A", "FE100", "3", "2026-12-01 10:00", "555"),
                 fila(2, "EXT-B", "FE100", "1", "2026-12-01 11:00", "555")]
        r = CO.conciliar(filas)
        self.assertEqual(r["folios"], 1)
        self.assertNotIn("POR REPROCESAR", r["resumen"])
        self.assertNotIn("NUMERO REPETIDO", r["resumen"])     # antes: dos id_externo con el mismo número

    def test_error_tras_ok_no_va_al_lote(self):
        filas = [fila(1, "EXT-A", "FE100", "1", "2026-12-01 10:00", "555"),
                 fila(2, "EXT-B", "", "3", "2026-12-01 11:00", "555")]
        r = CO.conciliar(filas)
        self.assertEqual(r["plan"], [])
        self.assertNotIn("SIN NUMERO", r["resumen"])

    def test_folio_doble_con_ids_distintos(self):
        filas = [fila(1, "EXT-A", "FE100", "1", "2026-12-01 10:00", "555"),
                 fila(2, "EXT-B", "FE101", "1", "2026-12-01 11:00", "555")]
        h = [x for x in CO.conciliar(filas)["hallazgos"] if x["tipo"] == "FOLIO DOBLE"]
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["folio"], "555")
        self.assertEqual(h[0]["id_externo"], "EXT-B")            # el del ultimo intento, para la BD

    def test_por_reprocesar_trae_folio_e_id_externo(self):
        filas = [fila(1, "EXT-A", "FE100", "3", "2026-12-01 10:00", "555"),
                 fila(2, "EXT-B", "FE100", "3", "2026-12-01 11:00", "555")]
        r = CO.conciliar(filas)
        h = [x for x in r["hallazgos"] if x["tipo"] == "POR REPROCESAR"]
        self.assertEqual(len(h), 1)
        self.assertEqual((h[0]["folio"], h[0]["id_externo"]), ("555", "EXT-B"))

    def test_factura_y_nc_del_mismo_folio_no_son_folio_doble(self):
        filas = [fila(1, "EXT-A", "FE100", "1", "2026-12-01 10:00", "555"),
                 fila(2, "EXT-B", "NC20", "1", "2026-12-02 10:00", "555", tipo="NCREDITO")]
        self.assertNotIn("FOLIO DOBLE", CO.conciliar(filas)["resumen"])

    def test_mismo_folio_en_otro_hotel_es_otro_folio(self):
        filas = [fila(1, "EXT-A", "FE100", "1", "2026-12-01 10:00", "555", hotel="H1"),
                 fila(2, "EXT-B", "FE100", "1", "2026-12-01 11:00", "555", hotel="H2")]
        r = CO.conciliar(filas)
        self.assertEqual(r["folios"], 2)
        self.assertIn("NUMERO REPETIDO", r["resumen"])

    def test_sin_folio_sigue_por_id_externo(self):
        filas = [dict(id=1, id_externo="EXT-A", numero_comprobante="FE100", estado="3", fecha_in="2026-12-01 10:00"),
                 dict(id=2, id_externo="EXT-B", numero_comprobante="FE101", estado="3", fecha_in="2026-12-01 11:00")]
        r = CO.conciliar(filas)
        self.assertEqual(r["folios"], 2)
        self.assertEqual({x["folio"] for x in r["hallazgos"]}, {"EXT-A", "EXT-B"})

    def test_no_llego_a_flip_reconoce_el_folio(self):
        filas = [fila(1, "EXT-A", "FE100", "1", "2026-12-01 10:00", "555")]
        self.assertNotIn("NO LLEGO A FLIP", CO.conciliar(filas, bills_opera=["555"])["resumen"])

    def test_tsql_agrupa_por_folio(self):
        s = CO.sql_consecutivos(7)
        self.assertIn("FolioNo", s)
        self.assertIn("PARTITION BY folio", s)
        self.assertNotIn("PARTITION BY id_externo", s)


if __name__ == "__main__":
    unittest.main()
