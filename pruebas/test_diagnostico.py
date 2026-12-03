# -*- coding: utf-8 -*-
"""Diagnostico 1.6: colas de RabbitMQ (Prod_*), Seq y el script de pulso."""
import base64
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import _base  # noqa: F401
import diagnostico_mysatcom as D

COLAS = [dict(name="Prod_DtoDetalleLog", messages=0, consumers=2), dict(name="Prod_DtoComprobante", messages=37, consumers=0),
         dict(name="Prod_sat_mail_comprobantes", messages=450, consumers=1), dict(name="Test_DtoLog", messages=9, consumers=0)]


class _Rabbit(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/api/queues"):
            ok = self.headers.get("Authorization") == "Basic " + base64.b64encode(b"satcom:clave1").decode()
            b, cod = (json.dumps(COLAS).encode(), 200) if ok else (b"{}", 401)
        else:
            b, cod = json.dumps({"Version": "2024.3.1"}).encode(), 200
        self.send_response(cod)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


class Diagnostico(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Rabbit)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.antes = D.RABBIT_ADMIN
        D.RABBIT_ADMIN = cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        D.RABBIT_ADMIN = cls.antes
        cls.srv.shutdown()

    def llaves(self, clave=None):
        ofus = base64.b64encode("".join(c + "0" for c in "clave1").encode()).decode()
        return {"RabbitServer": ("127.0.0.1", False), "RabbitUser": ("satcom", False),
                "RabbitPassword": (clave or ofus, True), "PrefijoAmbiente": ("Prod_", False),
                "ColasTrabajo": ("DtoDetalleLog:10,DtoComprobante:5,sat_mail_comprobantes", False)}

    def test_colas_esperadas(self):
        self.assertEqual(D.colas_esperadas(self.llaves()), ["Prod_DtoFileTransfer", "Prod_DtoDetalleLog",
                                                            "Prod_DtoComprobante", "Prod_sat_mail_comprobantes"])

    def test_revisar_colas(self):
        h = {x.llave: x.nivel for x in D.revisar_colas(self.llaves())}
        self.assertEqual(h["Prod_DtoFileTransfer"], "AVISO")       # no existe
        self.assertEqual(h["Prod_DtoComprobante"], "ERROR")        # mensajes sin consumidor
        self.assertEqual(h["Prod_sat_mail_comprobantes"], "AVISO")  # acumulada
        self.assertEqual(h["Prod_DtoDetalleLog"], "OK")
        self.assertNotIn("Test_DtoLog", h)                         # otro ambiente

    def test_clave_mala(self):
        h = D.revisar_colas(self.llaves("mala"))
        self.assertEqual((h[0].nivel, h[0].llave), ("INFO", "RabbitMQ"))

    def test_seq(self):
        self.assertEqual(D.sondear_seq("http://127.0.0.1:%d" % self.srv.server_port)[0], "OK")
        self.assertEqual(D.sondear_seq("http://127.0.0.1:1")[0], "ERROR")

    def test_pulso_ascii_y_servicios(self):
        ps = D.script_pulso()
        self.assertTrue(all(ord(c) < 128 for c in ps), "el PowerShell debe ser ASCII")
        for s in ("EnvioTramas", "ListenerFTP", "FiscalXMLSender"):
            self.assertIn(s, ps)


if __name__ == "__main__":
    unittest.main()


class ConfigClasico(unittest.TestCase):
    """Config real de produccion (27/11/2026): Version 5, sin Rabbit/Redis/Seq/ApiClientUrl, FLIP en ApiUrl 9010."""
    def test_resume_en_una_linea(self):
        entradas = [("Transaccional", "User ID=sa;Password=x;Initial Catalog=sat_catalogo;Server=SRV\\MYSATCOM", False),
                    ("Version", "5", False), ("ApiUrl", "http://localhost:9010/", False),
                    ("UsuarioAPI", "czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x", False), ("TimeOutSQL", "500", False),
                    ("AmbientePruebas", "false", False)]
        H, ll = D.revisar_config(entradas, False)
        llaves = [h.llave for h in H]
        self.assertIn("esquema clásico", llaves)
        self.assertNotIn("RabbitServer", llaves)
        self.assertTrue(any(h.llave == "ApiUrl" and "9010" in h.mensaje for h in H))
        self.assertEqual(D.desofuscar(ll["UsuarioAPI"][0]), "satcom&ADMIN")
