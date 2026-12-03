# -*- coding: utf-8 -*-
"""flip_rx 1.21: cargar tramas ofuscadas (exporte de SSMS de log_tramas_flip o trama pegada), sin BD."""
import base64
import contextlib
import gzip
import io
import json
import os
import struct
import unittest

import _base
import flip_rx as F


def rx(bill, folio="5"):
    return {"DocumentInfo": {"HotelCode": "H1", "BillNo": bill, "FolioType": "FE"},
            "FolioInfo": {"FolioHeaderInfo": {"FolioNo": folio},
                          "PayeeInfo": {"FirstName": "Ana", "LastName": "Pérez"}}}


def trama(bill, folio="5", prefijo=True):
    crudo = json.dumps(rx(bill, folio), ensure_ascii=False).encode("utf-8")
    datos = gzip.compress(crudo)
    return base64.b64encode((struct.pack("<I", len(crudo)) if prefijo else b"") + datos).decode()


CAB = "id\tid_apiclient\tid_comprobante\tid_externo\tnumero_comprobante\tfecha_in\testado\ttrama\tdetalle_proceso\tid_emisor"


def fila(i, bill, sep="\t", estado="1"):
    return sep.join([str(i), "3", "NULL", "EXT%d" % i, "001-FE-01-%d" % i, "2026-11-30 10:00:00.000", estado,
                     trama(bill), "Procesado OK" if estado == "1" else "Error de prueba", "1"])


class Tramas(unittest.TestCase):
    def test_trama_sola(self):
        txs = F.tramas_de_texto(trama("77"))
        self.assertEqual([t["bill"] for t in txs], ["77"])
        self.assertEqual(txs[0]["origen"], "bd")
        self.assertEqual(txs[0]["nombre"], "ANA PEREZ")

    def test_trama_sola_partida_en_lineas_y_sin_prefijo(self):
        tr = trama("78", prefijo=False)
        txs = F.tramas_de_texto("\n".join(tr[i:i + 60] for i in range(0, len(tr), 60)))
        self.assertEqual([t["bill"] for t in txs], ["78"])

    def test_exporte_tab_con_encabezado(self):
        txs = F.tramas_de_texto("\n".join([CAB, fila(1, "10"), fila(2, "11", estado="2")]), "x.txt")
        self.assertEqual([t["bill"] for t in txs], ["10", "11"])
        self.assertEqual([t["estado"] for t in txs], ["SUCCESS", "ERROR"])
        self.assertEqual(txs[0]["fiscal"], "001-FE-01-1")
        self.assertEqual(txs[1]["mensaje"], "Error de prueba")
        self.assertEqual(txs[0]["id_externo_bd"], "EXT1")
        self.assertEqual(txs[0]["linea"], 2)

    def test_exporte_coma_sin_encabezado(self):
        txs = F.tramas_de_texto("\n".join([fila(1, "20", ","), fila(2, "21", ",")]))
        self.assertEqual([t["bill"] for t in txs], ["20", "21"])
        self.assertEqual(txs[1]["fiscal"], "001-FE-01-2")

    def test_columnas_raras_busca_la_celda_base64(self):
        txt = "algo;otra;%s\nx;y;%s" % (trama("30"), trama("31"))
        self.assertEqual([t["bill"] for t in F.tramas_de_texto(txt)], ["30", "31"])

    def test_basura_no_revienta(self):
        self.assertEqual(F.tramas_de_texto(""), [])
        self.assertEqual(F.tramas_de_texto("hola\tmundo\n1\t2"), [])
        self.assertEqual(F.tramas_de_texto("A" * 200), [])

    def test_leer_logs_y_consola(self):
        d = _base.temporal()
        ruta = os.path.join(d, "exporte.csv")
        with open(ruta, "w", encoding="utf-8-sig") as f:
            f.write("\n".join([CAB.replace("\t", ","), fila(1, "40", ","), fila(2, "41", ",")]))
        txs = F.leer_logs(F.expandir([ruta]))
        self.assertEqual([t["bill"] for t in txs], ["40", "41"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(F.expandir([d]), [ruta])
        sal = os.path.join(d, "sal")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cod = F.main([ruta, "-b", "41", "--no-validar", "-o", sal])
        self.assertEqual(cod, 0, out.getvalue())
        self.assertTrue(any("41" in n for n in os.listdir(sal)), os.listdir(sal))


if __name__ == "__main__":
    unittest.main()
