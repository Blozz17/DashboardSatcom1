# -*- coding: utf-8 -*-
"""Reprocesador 2.6: ubicar el puerto de FLIP (caso lab: 9011 = ApiV5 sin FLIP, 9040 = ApiClient con FLIP)."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import _base  # noqa: F401

try:
    import reprocesador_tramas as RT
except BaseException as ex:                              # sin PySide en este equipo (el modulo hace sys.exit)
    RT = None
    MOTIVO = str(ex)


def servidor(paths):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/swagger/v1/swagger.json"):
                b, c = json.dumps({"info": {"title": "API"}, "paths": {p: {} for p in paths}}).encode(), 200
            else:
                b, c = b"", 404
            self.send_response(c)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


@unittest.skipIf(RT is None, "no se pudo importar reprocesador_tramas")
class Puerto(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nucleo = servidor(["/api/comprobante/consultar"])
        cls.flip = servidor(["/api/flip/integracion/procesar", "/api/flip/integracion/reprocesar"])

    @classmethod
    def tearDownClass(cls):
        cls.nucleo.shutdown()
        cls.flip.shutdown()

    def test_sugiere_el_de_flip(self):
        url = "http://127.0.0.1:%d/api/flip/integracion/procesar" % self.nucleo.server_port
        otra = "http://127.0.0.1:%d/" % self.flip.server_port
        sug, det = RT.ubicar_flip(url, [otra])
        self.assertEqual(sug, "http://127.0.0.1:%d/api/flip/integracion/procesar" % self.flip.server_port)
        self.assertIn("sin rutas de FLIP", det)

    def test_ya_es_flip(self):
        sug, det = RT.ubicar_flip("http://127.0.0.1:%d/api/flip/integracion/procesar" % self.flip.server_port)
        self.assertEqual(sug, "")
        self.assertIn("responde FLIP", det)


if __name__ == "__main__":
    unittest.main()
