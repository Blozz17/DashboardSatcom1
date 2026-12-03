# -*- coding: utf-8 -*-
"""03/12/2026 (Julian, Giardini, Ecuador SRI 52 «ERROR EN DIFERENCIAS»): Reproceso web aplica ec_falta_detalle y no
ec_total (o queda manual con varios detalles); segundo caso (factura 000035742: falta 48.00 + IVA 7.20); brújula y
Pendientes en ámbar con las dos causas y la diferencia; bloqueo antes de subir y franja BLOQUEA en la aduana.
Sin BD, sin web, sin envíos."""
import os
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET

import _base  # noqa: F401
import doctor_tramas as D
import test_ec_falta_detalle_20261203 as T1

MSG = ("La diferencia entre el total de la factura ($273.06) y el total de formas de pago ($325.50) es de $52.44, "
       "excediendo la tolerancia máxima permitida ($5.00). [Mensaje SRI:] 52-ERROR:ERROR EN DIFERENCIAS")

# factura 000035742: base 1094.04 + IVA 164.11 + propina 114.20 = 1372.35; pago 1427.55; TotalImpuesto 171.31
XML2 = (T1.XML.replace("214.80", "1094.04").replace("32.22", "164.11").replace("273.06", "1372.35")
        .replace("39.06", "171.31").replace("325.50", "1427.55").replace("325.5", "1427.55").replace("26.04", "114.20")
        .replace("000035763", "000035742"))
DOS_DETALLES = T1.XML.replace("</Detalle></Detalles>", (
    "</Detalle><Detalle id=\"2\"><Cantidad>1</Cantidad><SubTotal>0</SubTotal><Total>0</Total><Impuestos><Impuesto>"
    "<Porcentaje>15.00</Porcentaje><BaseImponible>0</BaseImponible><Valor>0</Valor></Impuesto></Impuestos></Detalle>"
    "</Detalles>"))


def raiz(x):
    return ET.fromstring(x.split("?>", 1)[1])


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def diag(self, texto):
        r = os.path.join(self.t, "dto.xml")
        with open(r, "w", encoding="utf-8") as f:
            f.write(texto)
        return D.diagnosticar(r)


class SegundoCaso(Base):
    def test_falta_48_mas_iva_7_20(self):
        f = D.falta_detalle_ec(raiz(XML2))
        self.assertIsNotNone(f)
        self.assertAlmostEqual(f["base"], 48.00, places=2)
        self.assertAlmostEqual(f["iva"], 7.20, places=2)
        self.assertAlmostEqual(f["dif"], 55.20, places=2)
        self.assertTrue(f["un_detalle"])

    def test_corrige_y_cuadra(self):
        nuevo, hechas = D.corregir_texto(XML2, ["ec_total", "ec_falta_detalle"])
        self.assertTrue(hechas)
        for t in ("<TotalSinImpuestos>1142.04<", "<TotalConImpuestos>1427.55<", "<SubTotal>1142.04<", "<Valor>171.31<"):
            self.assertIn(t, nuevo)
        self.assertFalse([h for h in self.diag(nuevo)["hallazgos"] if h["nivel"] == "ERROR"])

    def test_primer_caso_sigue(self):
        f = D.falta_detalle_ec(raiz(T1.XML))
        self.assertAlmostEqual(f["base"], 45.60, places=2)
        self.assertAlmostEqual(f["iva"], 6.84, places=2)


class ReprocesoWeb(Base):
    def test_un_detalle_ec_falta_detalle_y_no_ec_total(self):
        import reproceso_web as W
        accion, fixes, _m = W.decidir([dict(mensaje=MSG)], self.diag(T1.XML))
        self.assertEqual(accion, "corregir")
        self.assertIn("ec_falta_detalle", fixes)
        self.assertNotIn("ec_total", fixes)

    def test_varios_detalles_manual(self):
        import reproceso_web as W
        accion, fixes, _m = W.decidir([dict(mensaje=MSG)], self.diag(DOS_DETALLES))
        self.assertEqual(accion, "manual")
        self.assertNotIn("ec_total", fixes)

    def test_bloqueo_antes_de_subir(self):
        import reproceso_web as W
        alto = W.bloqueo_pagos_ec(T1.XML)
        self.assertTrue(alto.startswith(W.BLOQUEO_PAGOS))
        self.assertIn("52.44", alto)
        nuevo, _h = D.corregir_texto(T1.XML, ["ec_falta_detalle"])
        self.assertEqual(W.bloqueo_pagos_ec(nuevo), "")                       # corregido: se puede subir
        self.assertEqual(W.bloqueo_pagos_ec(T1.XML.replace("Ecuador", "Colombia")), "")


class Aduana(unittest.TestCase):
    def test_aduana_da_error_con_la_diferencia_y_franja(self):
        import reproceso_comprobantes as RC
        import avisos_ui as AV
        errores, _avisos = RC.aduana(T1.XML)
        self.assertTrue(any("52.44" in e for e in errores), errores)
        h = AV.html("Revisar: x", AV.BLOQUEA)
        self.assertIn(AV.NIVELES[AV.BLOQUEA]["fondo"], h)
        self.assertIn(AV.NIVELES[AV.BLOQUEA]["icono"], h)


class BrujulaYPendientes(unittest.TestCase):
    def test_brujula_ambar_dos_causas_diferencia_mismo_secuencial(self):
        import brujula as B
        for origen in ("bd", "opera", "web"):
            p = B.analizar(MSG, "EC", origen, True)[0]
            self.assertEqual(p["color"], B.AMARILLO, origen)
            self.assertEqual(p["frase"], "Corregir primero")
            self.assertIn("falta un cargo en Detalles", p["titulo_causa"])
            self.assertIn("TotalComprobante", p["titulo_causa"])
            self.assertIn("$52.44", p["pasos"][0])
            self.assertIn("Mapa de buckets", p["pasos"][0])
            self.assertIn("mismo secuencial", p["gasta_numero"])
            self.assertEqual(p["herramienta"][0], "doctor")
            self.assertTrue(any("Abrir la trama en el Doctor" in x for x in p["pasos"]))
            self.assertFalse(any(x.strip().startswith("TotalComprobante = TotalConImpuestos") for x in p["pasos"]))

    def test_pendientes(self):
        import pendientes as PN
        self.assertEqual(PN.diferencia_pago(MSG), (273.06, 325.5, 52.44))
        self.assertEqual(PN.clasificar(MSG)[0], "diferencias_pago")
        for origen in ("bd", "web"):
            q = PN.pendiente(origen, "POR REPROCESAR", MSG, "2", "EC", numero="000035763")
            self.assertEqual(q["accion"], PN.A_REVISAR, origen)             # nunca automático
            self.assertIn("$52.44", q["explicacion"])
            self.assertIn("MISMO secuencial", q["explicacion"])


if __name__ == "__main__":
    unittest.main()
