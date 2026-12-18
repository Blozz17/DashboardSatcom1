# -*- coding: utf-8 -*-
"""Zoho Desk v1.1: refresh_token, renovacion del token y errores con codigo HTTP. Todo simulado: sin red ni DPAPI."""
import io
import json
import os
import sys
import unittest
import unittest.mock as M
import urllib.error

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import satcom_core as C   # noqa: E402
import zoho_desk as Z     # noqa: E402


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def http(url, codigo):
    return urllib.error.HTTPError(url, codigo, "x", {}, io.BytesIO(b"{}"))


class Almacen:
    """Secretos en un diccionario (en lugar de DPAPI)."""
    def __init__(self, **ini):
        self.d = dict(ini)

    def leer(self, n):
        return self.d.get(n, "")

    def guardar(self, n, v):
        if v:
            self.d[n] = v
        else:
            self.d.pop(n, None)


class Servidor:
    """urlopen simulado: cuentas (token) y Desk."""
    def __init__(self, vence_primero=False, error_cuentas=None, refresh=True):
        self.pedidos, self.vence_primero, self.error_cuentas, self.refresh = [], vence_primero, error_cuentas, refresh
        self.n_tokens = 0

    def __call__(self, req, timeout=None):
        u = req.full_url
        self.pedidos.append(req)
        if "/oauth/v2/token" in u:
            if self.error_cuentas:
                return Resp(json.dumps({"error": self.error_cuentas}).encode())
            self.n_tokens += 1
            d = {"access_token": "acc-%d" % self.n_tokens, "expires_in": 3600}
            if "authorization_code" in req.data.decode() and self.refresh:
                d["refresh_token"] = "ref-largo"
            return Resp(json.dumps(d).encode())
        auth = req.get_header("Authorization")
        if self.vence_primero and auth.endswith("acc-1"):
            raise http(u, 401)
        if "/tickets/search" in u:
            d = {"data": [{"id": "9001", "subject": "Asunto"}]}
        elif "/threads/" not in u and "/threads" in u:
            d = {"data": [{"id": "77", "createdTime": "2026-12-01T10:00:00Z"}]}
        else:
            d = {"content": "Hola folio 4455"}
        return Resp(json.dumps(d).encode())


class Base(unittest.TestCase):
    def setUp(self):
        Z._CACHE.update(valor="", vence=0.0)

    def parchear(self, alm):
        for p in (M.patch.object(C, "leer_secreto", side_effect=alm.leer),
                  M.patch.object(C, "guardar_secreto", side_effect=alm.guardar)):
            p.start()
            self.addCleanup(p.stop)


class Configurar(Base):
    def test_canjea_el_codigo_y_guarda_cifrado(self):
        alm = Almacen(zoho_desk_token="viejo")
        self.parchear(alm)
        s = Servidor()
        Z.configurar(" cid ", "sec", "cod", "800397081", abrir=s)
        self.assertEqual(alm.d["zoho_desk_refresh"], "ref-largo")
        self.assertEqual(alm.d["zoho_desk_client_id"], "cid")
        self.assertEqual(alm.d["zoho_desk_org"], "800397081")
        self.assertNotIn("zoho_desk_token", alm.d)                 # el pegado a mano se borra
        self.assertNotIn("zoho_desk_dominio", alm.d)               # dominio por defecto: no se guarda
        p = s.pedidos[0]
        self.assertEqual(p.get_method(), "POST")
        self.assertTrue(p.full_url.startswith("https://accounts.zoho.com/oauth/v2/token"))

    def test_dominio_otro_va_a_su_servidor_de_cuentas(self):
        alm = Almacen()
        self.parchear(alm)
        s = Servidor()
        Z.configurar("a", "b", "c", "1", dominio="desk.zoho.eu", abrir=s)
        self.assertIn("accounts.zoho.eu", s.pedidos[0].full_url)
        self.assertEqual(alm.d["zoho_desk_dominio"], "desk.zoho.eu")

    def test_codigo_invalido_no_guarda_nada_y_no_filtra(self):
        alm = Almacen()
        self.parchear(alm)
        with self.assertRaises(Z.ErrorZoho) as c:
            Z.configurar("cid", "SECRETO-X", "COD-Y", "1", abrir=Servidor(error_cuentas="invalid_code"))
        self.assertIn("invalid_code", str(c.exception))
        for s in ("SECRETO-X", "COD-Y"):
            self.assertNotIn(s, str(c.exception))
        self.assertEqual(alm.d, {})

    def test_sin_refresh_token_en_la_respuesta(self):
        self.parchear(Almacen())
        with self.assertRaises(Z.ErrorZoho):
            Z.configurar("a", "b", "c", "1", abrir=Servidor(refresh=False))

    def test_datos_faltantes_y_org_no_numerico(self):
        self.parchear(Almacen())
        for args in (("", "b", "c", "1"), ("a", "b", "c", ""), ("a", "b", "c", "abc")):
            with self.assertRaises(Z.ErrorZoho):
                Z.configurar(*args, abrir=Servidor())

    def test_olvidar_borra_todo(self):
        alm = Almacen(zoho_desk_refresh="r", zoho_desk_client_id="i", zoho_desk_client_secret="s", zoho_desk_org="1")
        self.parchear(alm)
        Z._CACHE.update(valor="x", vence=9e12)
        Z.olvidar()
        self.assertEqual(alm.d, {})
        self.assertEqual(Z._CACHE["valor"], "")

    def test_configurado(self):
        self.parchear(Almacen())
        self.assertFalse(Z.configurado())
        self.parchear(Almacen(zoho_desk_refresh="r"))
        self.assertTrue(Z.configurado())


class Leer(Base):
    CONF = dict(zoho_desk_refresh="ref", zoho_desk_client_id="cid", zoho_desk_client_secret="sec", zoho_desk_org="800397081")

    def test_pide_access_token_con_el_refresh_y_lo_reutiliza(self):
        self.parchear(Almacen(**self.CONF))
        s = Servidor()
        Z.leer_ticket(12345, abrir=s)
        Z.leer_ticket(12345, abrir=s)
        self.assertEqual(s.n_tokens, 1)                            # el segundo ticket reutiliza el token en memoria
        desk = [p for p in s.pedidos if "/api/v1/" in p.full_url]
        self.assertTrue(desk and all(p.get_method() == "GET" and p.get_header("Orgid") == "800397081" for p in desk))
        self.assertTrue(all(p.get_header("Authorization") == "Zoho-oauthtoken acc-1" for p in desk))

    def test_401_renueva_una_vez_y_reintenta(self):
        self.parchear(Almacen(**self.CONF))
        s = Servidor(vence_primero=True)
        r = Z.leer_ticket(12345, abrir=s)
        self.assertEqual(r["asunto"], "Asunto")
        self.assertEqual(s.n_tokens, 2)

    def test_token_pegado_a_mano_sigue_funcionando_sin_renovar(self):
        self.parchear(Almacen(zoho_desk_token="manual", zoho_desk_org="1"))
        s = Servidor()
        Z.leer_ticket(12345, abrir=s)
        self.assertEqual(s.n_tokens, 0)
        self.assertTrue(s.pedidos[0].get_header("Authorization").endswith("manual"))

    def test_token_dado_por_quien_llama_no_se_renueva(self):
        self.parchear(Almacen(**self.CONF))
        s = Servidor(vence_primero=True)

        def f(req, timeout=None):
            if "/api/v1/" in req.full_url:
                raise http(req.full_url, 401)
            return s(req, timeout)
        with self.assertRaises(Z.ErrorZoho) as c:
            Z.leer_ticket(12345, abrir=f, token="mio", org_id="1")
        self.assertEqual(c.exception.codigo, 401)

    def test_error_http_muestra_codigo_y_pista(self):
        self.parchear(Almacen())
        for cod, pista in ((401, "invalido"), (403, "permiso"), (404, "no existe"), (429, "espera")):
            def f(req, timeout=None, cod=cod):
                raise http(req.full_url, cod)
            with self.assertRaises(Z.ErrorZoho) as c:
                Z.leer_ticket(12345, abrir=f, token="TOK-SECRETO", org_id="1", dominio="desk.zoho.com")
            m = str(c.exception)
            self.assertIn("HTTP %d" % cod, m)
            self.assertIn(pista, m)
            self.assertNotIn("TOK-SECRETO", m)
            self.assertEqual(c.exception.codigo, cod)

    def test_sin_configurar(self):
        self.parchear(Almacen())
        with self.assertRaises(Z.ErrorZoho):
            Z.leer_ticket(12345, abrir=Servidor())


if __name__ == "__main__":
    unittest.main()
