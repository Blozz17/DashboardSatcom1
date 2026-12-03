# -*- coding: utf-8 -*-
"""desofuscar.py 1.0 (02/12/2026): trama sola, partida en líneas, filas de SSMS con encabezado, GZip sin prefijo."""
import base64
import gzip
import json
import os
import struct
import tempfile
import unittest

import _base  # noqa: F401
import desofuscar as D


def trama(js, prefijo=True):
    crudo = json.dumps(js, ensure_ascii=False).encode()
    z = gzip.compress(crudo)
    return base64.b64encode((struct.pack("<I", len(crudo)) if prefijo else b"") + z).decode()


JS = {"DocumentInfo": {"HotelCode": "HQ", "BillNo": "5501", "CountryCode": "EC"},
      "FolioInfo": {"FolioHeaderInfo": {"FolioNo": "77"}}, "Nota": "ñandú"}


class Desofuscar(unittest.TestCase):
    def test_trama(self):
        self.assertEqual(json.loads(D.desofuscar(trama(JS)))["Nota"], "ñandú")
        self.assertEqual(json.loads(D.desofuscar(trama(JS, prefijo=False)))["DocumentInfo"]["BillNo"], "5501")
        with self.assertRaises(ValueError):
            D.desofuscar("SG9sYSBtdW5kbyBlc3RvIG5vIGVzIHVuYSB0cmFtYSBkZSB2ZXJkYWQ=")

    def test_partida_en_lineas(self):
        t = trama(JS)
        self.assertEqual(D.filas(t[:50] + "\n" + t[50:]), [(t, {})])

    def test_filas_ssms(self):
        t1, t2 = trama(JS), trama({"a": 1})
        texto = "id\tid_externo\tnumero_comprobante\tfecha_in\testado\ttrama\n1\tF1\t001-001-10\t2026-12-01\t2\t%s\n" \
                "2\tF2\t001-001-11\t2026-12-01\t1\t%s\n" % (t1, t2)
        f = D.filas(texto)
        self.assertEqual([x[0] for x in f], [t1, t2])
        self.assertEqual(f[0][1]["numero_comprobante"], "001-001-10")
        self.assertNotIn("trama", f[0][1])

    def test_una_por_linea(self):
        t1, t2 = trama(JS), trama({"b": 2})
        self.assertEqual(D.filas(t1 + "\n" + t2 + "\n"), [(t1, {}), (t2, {})])

    def test_sin_encabezado(self):
        t1 = trama(JS)
        self.assertEqual(D.filas("10;F1;001;%s\n" % t1), [(t1, {})])

    def test_main_escribe_json_y_resumen(self):
        with tempfile.TemporaryDirectory() as d:
            r = os.path.join(d, "exporte.txt")
            with open(r, "w", encoding="utf-8") as fh:
                fh.write("id\ttrama\n1\t%s\n2\tAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\n" % trama(JS))
            out = os.path.join(d, "salida")
            codigo = D.main([r, "--salida", out])
            self.assertEqual(codigo, 2)                      # una se leyó y otra no
            self.assertTrue(os.path.isfile(os.path.join(out, "trama_5501.json")))
            with open(os.path.join(out, "resumen.txt"), encoding="utf-8") as fh:
                res = fh.read()
            self.assertIn("1 sin leer", res)
            self.assertIn("hotel HQ", res)

    def test_comparar(self):
        a = {"DocumentInfo": {"BillNo": "1"}, "P": [{"x": 1}, {"x": 2}], "C": {}}
        b = {"DocumentInfo": {"BillNo": "2"}, "P": [{"x": 1}], "C": {"m": None}}
        d = D.comparar(a, b)
        self.assertIn(("DocumentInfo.BillNo", "1", "2"), d)
        self.assertIn(("P[1].x", "2", None), d)
        self.assertIn(("C.m", None, "null"), d)
        self.assertEqual(D.comparar(a, a), [])
        self.assertIn("iguales", D.texto_comparacion([]))

    def test_main_comparar(self):
        with tempfile.TemporaryDirectory() as d:
            r = os.path.join(d, "dos.txt")
            with open(r, "w", encoding="utf-8") as fh:
                fh.write(trama(JS) + "\n" + trama(dict(JS, Nota="otra")) + "\n")
            out = os.path.join(d, "salida")
            self.assertEqual(D.main([r, "--salida", out, "--comparar"]), 0)
            with open(os.path.join(out, "diferencias.txt"), encoding="utf-8") as fh:
                t = fh.read()
            self.assertIn("1 diferencia(s)", t)
            self.assertIn("Nota", t)


if __name__ == "__main__":
    unittest.main()
