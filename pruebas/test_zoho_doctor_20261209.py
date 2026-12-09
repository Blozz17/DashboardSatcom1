# -*- coding: utf-8 -*-
"""Doctor 1.18 (tickets de Zoho, 09/12/2026): revisiones por país antes de enviar y catálogo de rechazos nuevo.
CR: cédula jurídica de 9 dígitos (-17/-38), actividad económica del receptor corta (-411), totales -51, negativos.
CO: razón social con puntuación al final. BO: línea en cero. Catálogo: «prevencion», -37, -466, 913/CUIS, SRI 58.
Las tramas son inventadas: sin datos de clientes."""
import os
import re
import tempfile
import unittest

import _base  # noqa: F401
import doctor_tramas as D

CR = """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento>
  <Codigo>01</Codigo><NumeroDocumento>0000000001</NumeroDocumento><FechaEmision>2026-11-20T10:00:00</FechaEmision>
  <TotalConImpuestos>200.00</TotalConImpuestos>
  <ResumenComprobante><TotalServGravados>0.00</TotalServGravados><TotalServExentos>0.00</TotalServExentos>
    <TotalMercanciasGravadas>0.00</TotalMercanciasGravadas><TotalMercanciasExentas>200.00</TotalMercanciasExentas>
    <TotalGravado>0.00</TotalGravado><TotalExento>%(exento)s</TotalExento><TotalExonerado>0.00</TotalExonerado>
    <TotalServExonerado>0.00</TotalServExonerado><TotalMercExonerada>0.00</TotalMercExonerada>
    <TotalVenta>200.00</TotalVenta><TotalComprobante>200.00</TotalComprobante></ResumenComprobante>
  <Pais>Costa Rica</Pais><Procesar>true</Procesar>
  <Cliente><IdCliente>1</IdCliente><RazonSocial>%(nombre)s</RazonSocial><TipoIdentificacion>02</TipoIdentificacion>
    <NumeroIdentificacion>%(ced)s</NumeroIdentificacion><ActividadEconomica>%(act)s</ActividadEconomica></Cliente>
  <Detalles><Detalle id="1"><Cantidad>1</Cantidad><SubTotal>%(monto)s</SubTotal><Total>%(monto)s</Total>
    <Producto id="1"><CodigoAuxiliar>1234567890123</CodigoAuxiliar><ValorUnitario>%(monto)s</ValorUnitario></Producto>
    <Impuestos><Impuesto><Valor>0.00</Valor></Impuesto></Impuestos></Detalle></Detalles>
</Requerimiento>"""

BASE = dict(exento="0.00", nombre="EMPRESA PRUEBA 3-102-479986 SRL", ced="310247998", act="410.0", monto="200.00")


def trama(**kw):
    d = dict(BASE)
    d.update(kw)
    return CR % d


class Base(unittest.TestCase):
    def diag(self, texto):
        carpeta = tempfile.mkdtemp()
        ruta = os.path.join(carpeta, "t.xml")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(texto)
        return D.diagnosticar(ruta)

    def fixes(self, d):
        return [h["fix"] for h in d["hallazgos"] if h["fix"]]

    def titulos(self, d):
        return " | ".join(h["titulo"] for h in d["hallazgos"])


class CostaRica(Base):
    def test_detecta_las_tres_causas_de_los_tickets(self):
        d = self.diag(trama())
        t = self.titulos(d)
        self.assertIn("Cédula jurídica de 9 dígitos", t)
        self.assertIn("ActividadEconomica del receptor con 5 caracteres", t)
        self.assertIn("TotalExento viene 0 y debe ser 200", t)
        for f in ("cr_cedula_juridica", "cr_actividad_receptor", "cr_totales"):
            self.assertIn(f, self.fixes(d))

    def test_trama_correcta_no_da_avisos_nuevos(self):
        d = self.diag(trama(exento="200.00", ced="3102479986", act="4100000"))
        t = self.titulos(d)
        for malo in ("Cédula jurídica", "ActividadEconomica", "no suman sus componentes", "negativo"):
            self.assertNotIn(malo, t)

    def test_corrige_los_tres(self):
        nuevo, hechas = D.corregir_texto(trama(), ["cr_cedula_juridica", "cr_actividad_receptor", "cr_totales"])
        self.assertEqual(len(hechas), 3)
        self.assertIn("<NumeroIdentificacion>3102479986</NumeroIdentificacion>", nuevo)
        self.assertIn("<ActividadEconomica />", nuevo)
        self.assertIn("<TotalExento>200.00</TotalExento>", nuevo)
        self.assertEqual(self.diag(nuevo)["severidad"] in ("OK", "AVISO"), True)

    def test_cedula_sin_de_donde_sacar_el_digito_no_se_inventa(self):
        d = self.diag(trama(nombre="EMPRESA SIN GUIONES SRL"))
        h = [h for h in d["hallazgos"] if "Cédula jurídica" in h["titulo"]][0]
        self.assertIsNone(h["fix"])
        nuevo, hechas = D.corregir_texto(trama(nombre="EMPRESA SIN GUIONES SRL"), ["cr_cedula_juridica"])
        self.assertEqual(hechas, [])
        self.assertIn("<NumeroIdentificacion>310247998<", nuevo)

    def test_guiones_que_no_empiezan_igual_no_se_usan(self):
        self.assertEqual(D.cr_cedula_candidata(__import__("xml.etree.ElementTree", fromlist=["x"]).fromstring(
            trama(nombre="OTRA 9-999-123456 SRL"))), "")

    def test_fisica_de_9_digitos_no_es_error(self):
        t = trama(ced="123456789").replace("<TipoIdentificacion>02<", "<TipoIdentificacion>01<")
        self.assertNotIn("Cédula jurídica", self.titulos(self.diag(t)))

    def test_monto_negativo(self):
        d = self.diag(trama(monto="-2.30"))
        h = [h for h in d["hallazgos"] if "Monto negativo" in h["titulo"]]
        self.assertTrue(h)
        self.assertIsNone(h[0]["fix"])                      # no se corrige solo


class Colombia(Base):
    def test_razon_social_con_punto_final(self):
        t = trama(nombre="EMPRESA S.A. E.S.P.").replace("Costa Rica", "Colombia")
        d = self.diag(t)
        h = [h for h in d["hallazgos"] if "termina en un signo" in h["titulo"]]
        self.assertTrue(h)
        self.assertIsNone(h[0]["fix"])
        self.assertFalse([h for h in self.diag(trama(nombre="EMPRESA SAS").replace("Costa Rica", "Colombia"))["hallazgos"]
                          if "termina en un signo" in h["titulo"]])


class Bolivia(Base):
    def test_linea_en_cero(self):
        t = trama(monto="0.00").replace("Costa Rica", "Bolivia")
        self.assertIn("valor cero", self.titulos(self.diag(t)))


class Catalogo(unittest.TestCase):
    def setUp(self):
        D.cargar_mensajes()

    def tearDown(self):
        D.cargar_mensajes()

    def causas(self, msg):
        return [c for p, c, a, f in D.MENSAJES if re.search(p, msg, re.I)]

    def test_codigos_de_hacienda(self):
        for msg, frag in (("Rechazo [-17] estructura", "-17/-38"), ("codigo -38", "-17/-38"), ("error -411", "-411"),
                          ("Total de venta no coincide con la suma de gravado", "-51"), ("-51", "-51"),
                          ("El monto es negativo en la linea", "negativos"), ("-37 ubicacion", "-37"), ("-466", "-466")):
            self.assertTrue([c for c in self.causas(msg) if frag in c], msg)

    def test_no_confunde_numeros_ni_fechas(self):
        for msg in ("Fecha 2026-11-17 recibida", "saldo -37.50 pendiente", "consecutivo 1-17"):
            self.assertFalse([c for c in self.causas(msg) if "Hacienda CR -" in c], msg)

    def test_cuis_bolivia(self):
        msg = "Error al obtener CUFD, codigo de error 913 ... CODIGO UNICO DE INICIO DE SISTEMA (CUIS) INVALIDO"
        self.assertTrue([c for c in self.causas(msg) if "CUIS" in c])

    def test_sri_58_no_dice_que_es_80(self):
        msg = "58-ERROR EN LA ESTRUCTURA DE LA CLAVE DE ACCESO"
        cs = self.causas(msg)
        self.assertTrue([c for c in cs if "SRI 58" in c and "inicio de transporte" in c])
        self.assertFalse([c for c in cs if "SRI 80" in c])
        self.assertTrue([c for c in self.causas("ERROR 80 ESTRUCTURA DE CLAVE") if "SRI 80" in c])

    def test_sin_datos_de_resumen_ya_no_es_solo_folio_en_cero(self):
        c = " ".join(self.causas("Sin datos de resumen"))
        self.assertIn("timeout", c)
        self.assertIn("folio en cero", c)
        self.assertTrue([c for c in self.causas("Execution Timeout Expired. The timeout period elapsed prior to completion") if "timeout" in c])


class Prevencion(unittest.TestCase):
    def setUp(self):
        D.cargar_mensajes()

    def test_la_accion_preventiva_sale_en_el_hallazgo(self):
        carpeta = tempfile.mkdtemp()
        ruta = os.path.join(carpeta, "t.xml")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(trama(exento="200.00", ced="3102479986", act="").replace(
                "<Procesar>true</Procesar>", "<Procesar>true</Procesar><EstadoComprobante>Rechazado: -411</EstadoComprobante>"))
        d = D.diagnosticar(ruta)
        h = [h for h in d["hallazgos"] if "Mensaje del ente fiscal" in h["titulo"] and "-411" in h["titulo"]]
        self.assertTrue(h)
        self.assertIn("Prevención:", h[0]["detalle"])

    def test_catalogo_v4(self):
        import json
        ruta = os.path.join(_base.HERRAMIENTAS, "reglas_pais.json")
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        self.assertGreaterEqual(datos["version"], 4)
        self.assertTrue([m for m in datos["mensajes"] if m.get("prevencion")])


if __name__ == "__main__":
    unittest.main()
