# -*- coding: utf-8 -*-
"""Zoho Desk con respuestas simuladas: nunca se usa un token real ni la red."""
import io
import json
import os
import sys
import tempfile
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import satcom_core as C   # noqa: E402
import zoho_desk as Z     # noqa: E402

TOKEN_FALSO = "tok-de-prueba-123"


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Falso:
    """urlopen simulado: guarda lo pedido y contesta según la ruta."""
    def __init__(self, asunto="Facturas no viajan", cuerpo="<div>Hola, usuario: pepito contraseña: Sec123x folio 4455</div>", hay=True):
        self.pedidos, self.asunto, self.cuerpo, self.hay = [], asunto, cuerpo, hay

    def __call__(self, req, timeout=None):
        self.pedidos.append(req)
        u = req.full_url
        if "/tickets/search" in u:
            d = {"data": [{"id": "9001", "subject": self.asunto, "ticketNumber": "12345"}]} if self.hay else {}
        elif u.endswith("/threads"):
            d = {"data": [{"id": "77", "createdTime": "2026-12-01T10:00:00Z"}, {"id": "78", "createdTime": "2026-12-02T10:00:00Z"}]}
        elif "/threads/77" in u:
            d = {"content": self.cuerpo}
        else:
            d = {}
        return Resp(json.dumps(d).encode())


class Limpiar(unittest.TestCase):
    def test_usa_el_mismo_ocultador_del_recomendador(self):
        t = Z.limpiar_texto("usuario: pepito password=Zz9 token: abcdefghijklmnopqrstuvwxyz123456 folio 4455")
        for s in ("pepito", "Zz9", "abcdefghijklmnopqrstuvwxyz123456"):
            self.assertNotIn(s, t)
        self.assertIn("4455", t)

    def test_quita_html(self):
        self.assertEqual(Z.limpiar_texto("<p>Hola<br>mundo</p>").split(), ["Hola", "mundo"])


class Leer(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ant = os.environ.get("SATCOM_DATOS")
        os.environ["SATCOM_DATOS"] = self.d

    def tearDown(self):
        if self.ant is None:
            os.environ.pop("SATCOM_DATOS", None)
        else:
            os.environ["SATCOM_DATOS"] = self.ant

    def test_devuelve_solo_asunto_y_primer_mensaje_limpios(self):
        f = Falso()
        r = Z.leer_ticket(12345, abrir=f, token=TOKEN_FALSO, org_id="1")
        self.assertEqual(sorted(r), ["asunto", "primer_mensaje"])
        self.assertEqual(r["asunto"], "Facturas no viajan")
        for s in ("pepito", "Sec123x", "<div>"):
            self.assertNotIn(s, r["primer_mensaje"])
        self.assertIn("4455", r["primer_mensaje"])

    def test_solo_get_y_el_token_va_en_el_encabezado(self):
        f = Falso()
        Z.leer_ticket(12345, abrir=f, token=TOKEN_FALSO, org_id="1")
        self.assertGreaterEqual(len(f.pedidos), 3)
        for p in f.pedidos:
            self.assertEqual(p.get_method(), "GET")
            self.assertIsNone(p.data)
            self.assertIn(TOKEN_FALSO, p.get_header("Authorization"))
            self.assertNotIn(TOKEN_FALSO, p.full_url)

    def test_no_escribe_archivos(self):
        Z.leer_ticket(12345, abrir=Falso(), token=TOKEN_FALSO, org_id="1")
        self.assertEqual(os.listdir(self.d), [])

    def test_ticket_inexistente(self):
        with self.assertRaises(Z.ErrorZoho):
            Z.leer_ticket(12345, abrir=Falso(hay=False), token=TOKEN_FALSO, org_id="1")

    def test_sin_token(self):
        with self.assertRaises(Z.ErrorZoho):
            Z.leer_ticket(12345, abrir=Falso(), token="", org_id="1")

    def test_numero_invalido(self):
        for n in (0, -1, "abc", None):
            with self.assertRaises(Z.ErrorZoho):
                Z.leer_ticket(n, abrir=Falso(), token=TOKEN_FALSO, org_id="1")

    def test_error_de_red_no_filtra_el_token(self):
        def malo(req, timeout=None):
            raise OSError("fallo " + req.get_header("Authorization"))
        try:
            Z.leer_ticket(12345, abrir=malo, token=TOKEN_FALSO, org_id="1")
        except Z.ErrorZoho as e:
            self.assertNotIn(TOKEN_FALSO, str(e))
        else:
            self.fail("debía fallar")

    def test_numero_de_ticket_en_el_buscador(self):
        for t, ok in (("12345", True), (" 4321 ", True), ("#4321", True), ("123", False), ("1234567", False), ("12a45", False), ("ticket 12345", False)):
            self.assertEqual(Z.numero_de_ticket(t) is not None, ok, t)

    def test_recomendar_desde_ticket(self):
        r = Z.recomendar_ticket(12345, abrir=Falso(asunto="Facturas rechazadas", cuerpo="regla del SRI"), token=TOKEN_FALSO, org_id="1")
        self.assertTrue(r.sugerencias or r.datos.get("en_otra_edicion"))


@unittest.skipUnless(sys.platform.startswith("win"), "DPAPI solo en Windows")
class Secretos(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ant = os.environ.get("SATCOM_DATOS")
        os.environ["SATCOM_DATOS"] = self.d

    def tearDown(self):
        if self.ant is None:
            os.environ.pop("SATCOM_DATOS", None)
        else:
            os.environ["SATCOM_DATOS"] = self.ant

    def test_ida_y_vuelta_cifrada(self):
        C.guardar_secreto("zoho_prueba", TOKEN_FALSO)
        self.assertEqual(C.leer_secreto("zoho_prueba"), TOKEN_FALSO)
        for raiz, _d, archivos in os.walk(self.d):
            for a in archivos:
                with open(os.path.join(raiz, a), "rb") as f:
                    self.assertNotIn(TOKEN_FALSO.encode(), f.read())

    def test_no_existe_y_borrar(self):
        self.assertEqual(C.leer_secreto("no_existe"), "")
        C.guardar_secreto("zoho_prueba", "x")
        C.guardar_secreto("zoho_prueba", "")
        self.assertEqual(C.leer_secreto("zoho_prueba"), "")

    def test_nombre_malo(self):
        with self.assertRaises(ValueError):
            C.guardar_secreto("../x", "a")


class FueraDeWindows(unittest.TestCase):
    def test_not_implemented(self):
        import unittest.mock as M
        with M.patch.object(sys, "platform", "linux"):
            with self.assertRaises(NotImplementedError):
                C.guardar_secreto("zoho_prueba", "x")
            with self.assertRaises(NotImplementedError):
                C.leer_secreto("zoho_prueba")


class Ventana(unittest.TestCase):
    def test_numero_con_almohadilla_trae_el_ticket_simulado(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        import unittest.mock as M
        sys.path.insert(0, AQUI)
        import _base
        import satcom_dashboard as D
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        copia = open(bit, "rb").read() if os.path.isfile(bit) else None
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS", "SATCOM_EDICION")}
        os.environ.update(SATCOM_PORTABLE="1", SATCOM_DATOS=_base.temporal(), SATCOM_EDICION="escritorio")
        try:
            _app, v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)
            pedidos = []
            ticket = {"asunto": "Facturas rechazadas", "primer_mensaje": "regla del SRI folio 4455"}
            with M.patch.object(C, "leer_secreto", return_value="x"), \
                    M.patch.object(Z, "leer_ticket", side_effect=lambda n, **k: (pedidos.append(n), ticket)[1]):
                v.buscar_global("#12345")
            self.assertEqual(pedidos, [12345])
            self.assertIn("Sugerencia", v.res_titulo.text())
            with open(bit, encoding="utf-8") as f:
                log = f.read()
            self.assertNotIn("regla del SRI", log)
            v.close()
        finally:
            for k, x in antes.items():
                if x is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = x
            if copia is not None:
                with open(bit, "wb") as f:
                    f.write(copia)


if __name__ == "__main__":
    unittest.main()
