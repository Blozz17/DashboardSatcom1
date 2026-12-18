# -*- coding: utf-8 -*-
"""Zoho Desk v1.2: lee TODO el ticket (campos, todos los mensajes, comentarios) y el Recomendador acepta texto vago. Simulado."""
import io
import json
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import recomendador as R   # noqa: E402
import zoho_desk as Z      # noqa: E402


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def servidor(comentarios=True, falla_detalle=False):
    pedidos = []

    def f(req, timeout=None):
        u = req.full_url
        pedidos.append(u)
        if "/tickets/search" in u:
            d = {"data": [{"id": "9001", "subject": "Factura con errores"}]}
        elif u.endswith("/tickets/9001"):
            d = {"classification": "Problema", "category": "Facturacion", "subCategory": "Rechazo", "status": "Open"}
        elif "/threads/" not in u and "/threads" in u:
            d = {"data": [{"id": "3", "createdTime": "2026-12-03T10:00:00Z"}, {"id": "1", "createdTime": "2026-12-01T10:00:00Z"},
                          {"id": "2", "createdTime": "2026-12-02T10:00:00Z"}]}
        elif "/threads/1" in u:
            d = {"content": "<p>No sale la factura</p>"}
        elif "/threads/2" in u:
            if falla_detalle:
                import urllib.error
                raise urllib.error.HTTPError(u, 500, "x", {}, io.BytesIO(b"{}"))
            d = {"content": "Error: la regla del SRI dice que el consecutivo ya existe. usuario: pepito contraseña: Zz9"}
        elif "/threads/3" in u:
            d = {"content": "Folio 4455 sigue igual"}
        elif "/comments" in u:
            d = {"data": [{"content": "Revisar timeout del SP"}]} if comentarios else {}
        else:
            d = {}
        return Resp(json.dumps(d).encode())
    f.pedidos = pedidos
    return f


class Todo(unittest.TestCase):
    def test_lee_campos_mensajes_en_orden_y_comentarios(self):
        f = servidor()
        r = Z.leer_ticket(62056, abrir=f, token="t", org_id="1", dominio="desk.zoho.com")
        txt = r["texto_completo"]
        self.assertEqual(r["n_mensajes"], 3)
        self.assertEqual(r["n_comentarios"], 1)
        self.assertIn("Categoria: Facturacion", txt)
        self.assertLess(txt.index("No sale la factura"), txt.index("consecutivo ya existe"))
        self.assertLess(txt.index("consecutivo ya existe"), txt.index("Folio 4455"))
        self.assertIn("timeout del SP", txt)
        self.assertEqual(r["primer_mensaje"], "No sale la factura")

    def test_sin_secretos_ni_html(self):
        txt = Z.leer_ticket(62056, abrir=servidor(), token="t", org_id="1", dominio="desk.zoho.com")["texto_completo"]
        for s in ("pepito", "Zz9", "<p>"):
            self.assertNotIn(s, txt)

    def test_todo_es_get(self):
        f = servidor()
        Z.leer_ticket(62056, abrir=f, token="t", org_id="1", dominio="desk.zoho.com")
        self.assertTrue(all("/api/v1/" in u for u in f.pedidos))

    def test_un_mensaje_que_falla_no_pierde_el_resto(self):
        r = Z.leer_ticket(62056, abrir=servidor(falla_detalle=True), token="t", org_id="1", dominio="desk.zoho.com")
        self.assertEqual(r["n_mensajes"], 2)
        self.assertIn("Folio 4455", r["texto_completo"])

    def test_tope_de_tamano(self):
        r = Z.leer_ticket(62056, abrir=servidor(), token="t", org_id="1", dominio="desk.zoho.com")
        self.assertLessEqual(len(r["texto_completo"]), Z.MAX_TOTAL)

    def test_recomienda_con_el_error_del_segundo_mensaje(self):
        rec = Z.recomendar_ticket(62056, abrir=servidor(), token="t", org_id="1", dominio="desk.zoho.com")
        self.assertTrue(rec.sugerencias or rec.datos.get("en_otra_edicion"))
        self.assertEqual(rec.datos.get("folio"), "4455")


class Vago(unittest.TestCase):
    def test_factura_con_errores_ya_sugiere_con_dudas(self):
        r = R.recomendar("Factura con errores")
        self.assertTrue({s.clave for s in r.sugerencias} & {"brujula", "doctor"})
        self.assertFalse(r.seguro)                                  # confianza baja: «revísala»

    def test_saludo_sin_contenido_no_sugiere(self):
        self.assertEqual(R.recomendar("hola buenos dias gracias").sugerencias, [])


if __name__ == "__main__":
    unittest.main()
