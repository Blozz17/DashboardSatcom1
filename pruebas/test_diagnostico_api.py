# -*- coding: utf-8 -*-
"""Diagnostico 1.8.1: login real de FLIP (Basic ofuscado) y validación del usuario de Servicios en la BD.
Reglas sacadas de la prueba en el lab del 27/11 (LogicaUsuarios.ValidarCredencialesBasicAuth, 6.5.3)."""
import base64
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import _base  # noqa: F401
import diagnostico_mysatcom as D

USR = D.ofuscar("serviciossat2&SCOL")
CLV = D.ofuscar("ClaveDePrueba1")


class _Flip(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        esperado = "Basic " + base64.b64encode(("%s:%s" % (USR, CLV)).encode()).decode()
        cod = 400 if self.headers.get("Authorization") == esperado else 401   # 1.8.1: el lab responde 400 si el login pasa
        b = b"[]" if cod == 200 else b""
        self.send_response(cod)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


class Login(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Flip)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_ofuscado_como_config(self):
        self.assertEqual(D.ofuscar("satcom&ADMIN"), "czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x")
        self.assertEqual(D.ofuscar(USR), USR)

    def test_login_ok_con_valores_del_config(self):
        nivel, det, _ = D.probar_login_flip(self.base, USR, CLV)
        self.assertEqual(nivel, "OK")
        self.assertIn("serviciossat2&SCOL", det)

    def test_login_ok_aunque_el_config_venga_en_claro(self):
        self.assertEqual(D.probar_login_flip(self.base, "serviciossat2&SCOL", "ClaveDePrueba1")[0], "OK")

    def test_login_rechazado(self):
        nivel, det, hacer = D.probar_login_flip(self.base, USR, D.ofuscar("otra"))
        self.assertEqual(nivel, "ERROR")
        self.assertIn("us_tipo_usuario = 5", hacer)


def falsa_bd(usuario=("5", "0", 1), emisor=("0", "SATCOM COLOMBIA")):
    def consultar(base, sql, params=()):
        if "TABLE_NAME IN ('se_usuario'" in sql:          # 1.8.1: en 6.5.3 está en sat_seguridad
            return [], ([("dbo.se_usuario",)] if base == "sat_seguridad" else [])
        if "COLUMN_NAME LIKE '%nemonico%'" in sql:
            assert "NOT LIKE '%temp%'" in sql            # 1.8.1: EmisoresTemp (vacía) daba un falso ERROR
            return [], [("dbo", "sc_emisor", "em_nemonico")]
        if "INFORMATION_SCHEMA.COLUMNS" in sql and params == ("dbo", "se_usuario"):
            assert base == "sat_seguridad", base
            return [], [(c,) for c in ("us_id_usuario", "us_login", "us_password", "us_tipo_usuario", "us_estado", "us_fecha_creacion")]
        if "INFORMATION_SCHEMA.COLUMNS" in sql and params == ("dbo", "sc_emisor"):
            return [], [(c,) for c in ("em_id_emisor", "em_nemonico", "em_razon_social", "em_estado")]
        if "FROM [dbo].[se_usuario]" in sql:
            assert base == "sat_seguridad", base
            assert "[us_login] = ?" in sql and "[us_password] = ?" in sql, sql
            assert params[-1] == "serviciossat2", params
            return [], ([usuario] if usuario else [])
        if "FROM [dbo].[sc_emisor]" in sql:
            assert params == ("SCOL",)
            return [], ([emisor] if emisor else [])
        raise AssertionError(sql)
    return consultar


class UsuarioBD(unittest.TestCase):
    def niveles(self, H):
        return {h.llave: h.nivel for h in H}

    def test_todo_bien(self):
        H = D.revisar_usuario_api(falsa_bd(), USR, CLV)
        n = self.niveles(H)
        self.assertEqual(n["serviciossat2 · tipo"], "OK")
        self.assertEqual(n["serviciossat2 · estado"], "OK")
        self.assertEqual(n["serviciossat2 · clave"], "OK")
        self.assertIn("emisor SCOL", n)

    def test_usuario_root_no_sirve(self):
        n = self.niveles(D.revisar_usuario_api(falsa_bd(usuario=("0", "0", 1)), USR, CLV))
        self.assertEqual(n["serviciossat2 · tipo"], "ERROR")

    def test_no_existe(self):
        H = D.revisar_usuario_api(falsa_bd(usuario=None), USR, CLV)
        self.assertEqual(H[-1].nivel, "ERROR")
        self.assertIn("401", H[-1].mensaje)

    def test_clave_distinta_y_bloqueado(self):
        n = self.niveles(D.revisar_usuario_api(falsa_bd(usuario=("5", "2", 0)), USR, CLV))
        self.assertEqual(n["serviciossat2 · estado"], "ERROR")
        self.assertEqual(n["serviciossat2 · clave"], "ERROR")

    def test_sin_nemonico(self):
        H = D.revisar_usuario_api(falsa_bd(), D.ofuscar("satcom"), CLV)
        self.assertEqual(H[0].nivel, "ERROR")

    def test_emisor_inexistente(self):
        n = self.niveles(D.revisar_usuario_api(falsa_bd(emisor=None), USR, CLV))
        self.assertEqual(n["emisor SCOL"], "ERROR")


if __name__ == "__main__":
    unittest.main()
