# -*- coding: utf-8 -*-
import csv
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import recomendador as R   # noqa: E402
import ediciones           # noqa: E402


class Nunca(unittest.TestCase):
    def test_vacio(self):
        r = R.recomendar("")
        self.assertEqual(r.sugerencias, [])
        self.assertFalse(r.seguro)

    def test_none_y_basura(self):
        for t in (None, 123, "   \n\t", "\x00\x01"):
            self.assertFalse(R.recomendar(t).seguro)

    def test_ingles_sin_seguro(self):
        r = R.recomendar("Hello, the weather is great and we like cats")
        self.assertFalse(r.seguro)

    def test_enorme_no_lanza(self):
        r = R.recomendar("factura no llego " * 20000)
        self.assertFalse(r.seguro)

    def test_regla_rota_no_lanza(self):
        orig = R._cargar_reglas
        R._cargar_reglas = lambda ruta=None: [{"clave": "x", "palabras": ["("]}]
        try:
            self.assertEqual(R.recomendar("hola").sugerencias, [])
        finally:
            R._cargar_reglas = orig


class Secretos(unittest.TestCase):
    TXT = ("usuario: jperez contraseña: Abc123! password=Zz9 token: abcdefghijklmnopqrstuvwxyz123456 "
           "id anydesk 123 456 789 folio 4455")

    def test_se_ocultan(self):
        o = R.ocultar_secretos(self.TXT)
        for s in ("jperez", "Abc123!", "Zz9", "abcdefghijklmnopqrstuvwxyz123456", "123 456 789"):
            self.assertNotIn(s, o)
        self.assertIn("4455", o)

    def test_no_salen_en_datos_ni_motivos(self):
        r = R.recomendar(self.TXT + " la factura no llego")
        blob = repr(r.datos) + repr([s.motivo for s in r.sugerencias])
        for s in ("jperez", "Abc123!", "Zz9", "123 456 789"):
            self.assertNotIn(s, blob)
        self.assertEqual(r.datos.get("folio"), "4455")


class Semillas(unittest.TestCase):
    def claves(self, t, ed="escritorio"):
        return [s.clave for s in R.recomendar(t, edicion=ed).sugerencias]

    def test_semillas(self):
        for t in ("Factura no reflejada en Satcom", "FACTURAS NO VIAJAN DE OPERA A SATCOM"):
            r = R.recomendar(t, edicion="servidor")
            self.assertEqual(r.sugerencias[0].clave, "pendientes")
        c = self.claves("Facturas rechazadas")
        self.assertTrue({"brujula", "doctor"} & set(c[:2]))
        self.assertIn("doctor", self.claves("NC no migra por consecutivo duplicado"))

    def test_solo_herramientas_de_la_edicion(self):
        esc = set(ediciones.claves_de("escritorio"))
        for t in ("Factura no reflejada en Satcom", "Facturas rechazadas", "Servicio EnvioTrama detenido"):
            for k in self.claves(t):
                self.assertIn(k, esc)

    def test_servidor_no_sugiere_escritorio(self):
        r = R.recomendar("Reprocesar desde la web de mySatcom", edicion="servidor")
        self.assertNotIn("reproceso_web", [s.clave for s in r.sugerencias])
        self.assertIn("reproceso_web", r.datos.get("en_otra_edicion", []))
        r = R.recomendar("Factura no reflejada en Satcom", edicion="escritorio")
        self.assertEqual(r.sugerencias, [])
        self.assertEqual(r.datos["en_otra_edicion"][0], "pendientes")

    def test_precision_en_titulos(self):
        ruta = os.path.join(AQUI, "datos", "titulos_tickets.csv")
        with open(ruta, encoding="utf-8-sig", newline="") as f:
            filas = list(csv.DictReader(f))
        self.assertGreaterEqual(len(filas), 40)
        mal = []
        for f in filas:
            esp = set(f["esperadas"].split("|"))
            r = R.recomendar(f["asunto"], edicion=f["edicion"])
            top = ([s.clave for s in r.sugerencias] + r.datos.get("en_otra_edicion", []))[:3]
            if not esp & set(top):
                mal.append((f["asunto"], sorted(esp), top))
        acierto = 1 - len(mal) / len(filas)
        self.assertGreaterEqual(acierto, 0.8, "acierto %.0f%%: %s" % (acierto * 100, mal))


class Abrir(unittest.TestCase):
    def test_extraer_datos(self):
        d = R.extraer_datos("Folio 12345 cheque 99 de Ecuador en Opera, comprobante 001-001-01-000000123")
        self.assertEqual(d["folio"], "12345")
        self.assertEqual(d["cheque"], "99")
        self.assertEqual(d["pais"], "EC")
        self.assertEqual(d["sistema"], "opera")
        self.assertEqual(d["comprobante"], "001-001-01-000000123")

    def test_abrir_con_datos(self):
        self.assertEqual(R.abrir_con_datos("pendientes", {"folio": "123"}), ["123"])
        self.assertEqual(R.abrir_con_datos("brujula", {"folio": "123"}), [])
        self.assertEqual(R.para_portapapeles("brujula", {"folio": "123"}), "123")
        self.assertEqual(R.para_portapapeles("pendientes", {"folio": "123"}), "")

    def test_herramienta_en_manifiesto_solo_escritorio(self):
        self.assertIn("recomendador", ediciones.claves_de("escritorio"))
        self.assertNotIn("recomendador", ediciones.claves_de("servidor"))
        self.assertIn("recomendador.py", ediciones.archivos_de("escritorio"))
        self.assertNotIn("recomendador.py", ediciones.archivos_de("servidor"))


class Ventana(unittest.TestCase):
    def test_panel_sugerencia_sin_guardar_el_texto(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("sin PySide6")
        sys.path.insert(0, AQUI)
        import _base
        import satcom_dashboard as D
        bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        copia = open(bit, "rb").read() if os.path.isfile(bit) else None
        antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS", "SATCOM_EDICION")}
        os.environ.update(SATCOM_PORTABLE="1", SATCOM_DATOS=_base.temporal(), SATCOM_EDICION="escritorio")
        try:
            _app, v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)
            lanzados = []
            v.abrir = lambda m, con=False, extra=None: lanzados.append((m["clave"], extra))
            v.pegado_buscador("Hola, rechazan las facturas con regla del SRI\nusuario: pepito contraseña: Sec123x\nfolio 4455")
            self.assertGreaterEqual(v.res_acciones.count(), 1)
            self.assertIn("Sugerencia", v.res_titulo.text())
            self.assertEqual(v.buscar.text(), "")
            b = v.res_acciones.itemAt(0).widget()
            b.click()
            self.assertEqual(len(lanzados), 1)
            with open(bit, encoding="utf-8") as f:
                log = f.read()
            self.assertNotIn("Sec123x", log)
            self.assertNotIn("pepito", log)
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
