# -*- coding: utf-8 -*-
"""03/12/2026 (Julian, Bolivia, requerimiento 269155333506198357): ErrorEstructuraXml «The element 'cabecera' has
invalid child element 'codigoDocumentoSector'. List of possible elements expected: 'usuario'». El Campo CAJERO de
InformacionAdicional llegó sin <Valor>: el XSLT no arma <usuario>. Catálogo (reglas_pais.json), aviso y corrección
bo_cajero del Doctor, brújula y Pendientes. Sin BD ni envíos."""
import os
import re
import shutil
import tempfile
import unittest

import _base  # noqa: F401
import doctor_tramas as D

MSG = ("ErrorEstructuraXml: The element 'cabecera' has invalid child element 'codigoDocumentoSector'. "
       "List of possible elements expected: 'usuario'.")
GENERICO = "The element 'x' has invalid child element 'b'. List of possible elements expected: 'a'."


def trama(cajero=None, folio="88231", sin_valor=False):
    if sin_valor:
        campo = "<Campo id=\"9\"><Descripcion>CAJERO</Descripcion></Campo>"
    else:
        campo = "<Campo id=\"9\"><Descripcion>CAJERO</Descripcion>%s</Campo>" % (
            "<Valor>%s</Valor>" % cajero if cajero else "<Valor />")
    return ("<Requerimiento><InformacionAdicional><Campo id=\"1\"><Descripcion>FOLIO</Descripcion><Valor>%s</Valor>"
            "</Campo>%s</InformacionAdicional><Codigo>1</Codigo><NumeroDocumento>15</NumeroDocumento>"
            "<RucEmisor>1028</RucEmisor><Pais>Bolivia</Pais><EstadoComprobante>ErrorEstructuraXml</EstadoComprobante>"
            "<Detalles><Detalle><InformacionAdicional><Campo><Descripcion>CodigoProductoSin</Descripcion><Valor>1"
            "</Valor></Campo></InformacionAdicional><Total>10</Total></Detalle></Detalles>"
            "<TotalConImpuestos>10</TotalConImpuestos></Requerimiento>" % (folio, campo))


class Catalogo(unittest.TestCase):
    def setUp(self):
        self.assertGreaterEqual(D.cargar_mensajes(), 2)

    def test_mensaje_de_julian(self):
        p, causa, accion, _fix = next(m for m in D.MENSAJES if re.search(m[0], MSG, re.I))
        self.assertIn("usuario", causa)
        self.assertIn("CAJERO", accion)
        self.assertIsNone(D.no_reenviar(MSG))
        self.assertIsNone(D.requiere_config(MSG))

    def test_generico_xsd(self):
        _p, causa, _a, _f = next(m for m in D.MENSAJES if re.search(m[0], GENERICO, re.I))
        self.assertIn("XSD", causa)


class Doctor(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        D.CAJERO_BO = ""

    def tearDown(self):
        D.CAJERO_BO = ""
        D.CAJEROS.clear()
        shutil.rmtree(self.t, ignore_errors=True)

    def _archivo(self, nombre, texto):
        r = os.path.join(self.t, nombre)
        with open(r, "w", encoding="utf-8") as f:
            f.write(texto)
        return r

    def _aviso(self, d):
        return [h for h in d["hallazgos"] if h["titulo"].startswith("CAJERO vacío")]

    def test_aviso_cajero_vacio(self):
        for t in (trama(), trama(sin_valor=True)):
            d = D.diagnosticar(self._archivo("a.xml", t))
            h = self._aviso(d)
            self.assertEqual(len(h), 1)
            self.assertEqual(h[0]["nivel"], "AVISO")                 # aviso: Reproceso web no lo aplica solo
            self.assertIn("<usuario>", h[0]["titulo"])
            self.assertEqual(h[0]["fix"], "bo_cajero")
        self.assertEqual(self._aviso(D.diagnosticar(self._archivo("b.xml", trama("ANA PEREZ")))), [])

    def test_bo_cajero_no_inventa(self):
        texto = trama()
        nuevo, hechas = D.corregir_texto(texto, ["bo_cajero"])
        self.assertEqual((nuevo, hechas), (texto, []))               # sin nombre: no toca nada

    def test_bo_cajero_con_nombre_escrito(self):
        D.CAJERO_BO = "Ana & Cía"
        for t in (trama(), trama(sin_valor=True)):
            nuevo, hechas = D.corregir_texto(t, ["bo_cajero"])
            self.assertIn("<Descripcion>CAJERO</Descripcion><Valor>Ana &amp; Cía</Valor></Campo>", nuevo)
            self.assertEqual(len(hechas), 1)

    def test_bo_cajero_del_mismo_folio_en_el_lote(self):
        a = self._archivo("vacio.xml", trama())
        b = self._archivo("otro.xml", trama("DANIELA CUELLAR"))
        c = self._archivo("otro_folio.xml", trama("OTRA PERSONA", folio="99"))
        D.aprender_de([a, b, c])
        d = D.diagnosticar(a)
        self.assertIn("DANIELA CUELLAR", self._aviso(d)[0]["detalle"])
        salida, hechas, _diff = D.corregir_archivo(a, ["bo_cajero"])
        with open(salida, encoding="utf-8") as f:
            self.assertIn("<Valor>DANIELA CUELLAR</Valor>", f.read())
        with open(a, encoding="utf-8") as f:
            self.assertIn("<Valor />", f.read())                       # el original no se toca


class BrujulaYPendientes(unittest.TestCase):
    def test_brujula_ambar_mismo_numero_con_la_causa(self):
        import brujula as B
        for origen in ("bd", "opera", "web"):
            p = B.analizar(MSG, "BO", origen, True)[0]
            self.assertEqual(p["color"], B.AMARILLO, origen)
            self.assertIn("usuario", p["titulo_causa"])
            self.assertIn("CAJERO", p["pasos"][0])
            self.assertTrue(p["gasta_numero"].startswith("No: mismo número"), p["gasta_numero"])

    def test_pendientes_clasifica_y_explica(self):
        import pendientes as PN
        self.assertEqual(PN.clasificar(MSG)[0], "validacion")
        for origen in ("bd", "web"):
            q = PN.pendiente(origen, "POR REPROCESAR", MSG, "2", "BO", numero="15")
            self.assertEqual(q["accion"], PN.A_REVISAR, origen)          # el CAJERO se llena a mano
            self.assertIn("usuario", q["titulo_causa"])
            self.assertIn("CAJERO", q["explicacion"])
        otro = PN.pendiente("bd", "POR REPROCESAR", "json validation failed", "2", "BO", numero="16")
        g = PN.agrupar([PN.pendiente("bd", "POR REPROCESAR", MSG, "2", "BO", numero="15"), otro])
        self.assertEqual(len(g), 2)                                     # no se mezcla con otra validación


if __name__ == "__main__":
    unittest.main()
