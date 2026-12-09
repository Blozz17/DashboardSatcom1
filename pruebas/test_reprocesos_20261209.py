# -*- coding: utf-8 -*-
"""Doctor 1.19 y Pendientes (tickets de reprocesos de otros agentes, 09/12/2026). Tramas inventadas: sin datos de clientes."""
import os
import tempfile
import unittest

import _base  # noqa: F401
import doctor_tramas as D
import pendientes as P

EC = """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento>
  <Codigo>%(cod)s</Codigo><NumeroDocumento>001-001-000000001</NumeroDocumento><FechaEmision>2026-12-08T10:00:00</FechaEmision>
  <TotalConImpuestos>%(tci)s</TotalConImpuestos><Propina>%(prop)s</Propina>
  <ResumenComprobante><TotalSinImpuestos>100.00</TotalSinImpuestos><TotalImpuesto>15.00</TotalImpuesto><TotalComprobante>%(tci)s</TotalComprobante></ResumenComprobante>
  <Pais>Ecuador</Pais><Procesar>true</Procesar>
  <Cliente><IdCliente>1</IdCliente><RazonSocial>CLIENTE PRUEBA</RazonSocial><TipoIdentificacion>%(tipo)s</TipoIdentificacion>
    <NumeroIdentificacion>%(num)s</NumeroIdentificacion></Cliente>
  <Detalles><Detalle id="1"><Cantidad>1</Cantidad><SubTotal>%(monto)s</SubTotal><Total>%(monto)s</Total>
    <Producto id="1"><ValorUnitario>%(monto)s</ValorUnitario></Producto>
    <Impuestos><Impuesto><Impuesto>IVA 15%%</Impuesto><BaseImponible>100.00</BaseImponible><Valor>15.00</Valor></Impuesto></Impuestos></Detalle></Detalles>
</Requerimiento>"""
BASE = dict(cod="01", tci="115.00", prop="0.00", tipo="05", num="1700000001", monto="100.00")


def trama(**kw):
    d = dict(BASE); d.update(kw)
    return EC % d


class Base(unittest.TestCase):
    def diag(self, texto):
        ruta = os.path.join(tempfile.mkdtemp(), "t.xml")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(texto)
        return D.diagnosticar(ruta)

    def titulos(self, d):
        return " | ".join(h["titulo"] for h in d["hallazgos"])

    def fixes(self, d):
        return [h["fix"] for h in d["hallazgos"] if h["fix"]]


class DoctorEC(Base):
    def test_cedula_correcta_no_avisa(self):
        self.assertNotIn("TipoIdentificacion", self.titulos(self.diag(trama())))

    def test_ruc_con_largo_de_cedula(self):
        d = self.diag(trama(tipo="04", num="1700000001"))
        self.assertIn("TipoIdentificacion 04 pero la identificación trae 10", self.titulos(d))
        self.assertIn("ec_tipo_id", self.fixes(d))

    def test_cedula_con_largo_de_ruc(self):
        d = self.diag(trama(tipo="05", num="1790000000001"))
        self.assertIn("ec_tipo_id", self.fixes(d))

    def test_fix_cambia_el_tipo(self):
        t, hechas = D.corregir_texto(trama(tipo="05", num="1790000000001"), ["ec_tipo_id"])
        self.assertIn("<TipoIdentificacion>04</TipoIdentificacion>", t)
        self.assertTrue(hechas)

    def test_fix_no_toca_otros_tipos(self):
        t, _ = D.corregir_texto(trama(tipo="06", num="AB123"), ["ec_tipo_id"])
        self.assertIn("<TipoIdentificacion>06</TipoIdentificacion>", t)

    def test_espacio_en_la_identificacion(self):
        d = self.diag(trama(num="1700000001 "))
        self.assertIn("espacios", self.titulos(d))
        t, _ = D.corregir_texto(trama(num=" 17000 00001\n"), ["id_espacios"])
        self.assertIn("<NumeroIdentificacion>1700000001</NumeroIdentificacion>", t)

    def test_negativos(self):
        d = self.diag(trama(monto="-100.00"))
        self.assertIn("Valores negativos", self.titulos(d))

    def test_sin_negativos_no_avisa(self):
        self.assertNotIn("Valores negativos", self.titulos(self.diag(trama())))

    def test_propina_mayor_al_diez_por_ciento(self):
        d = self.diag(trama(prop="25.00", tci="140.00"))
        self.assertIn("mayor al 10%", self.titulos(d))

    def test_propina_legal_no_avisa(self):
        self.assertNotIn("mayor al 10%", self.titulos(self.diag(trama(prop="10.00", tci="125.00"))))

    def test_nota_de_credito_avisa_el_secuencial(self):
        self.assertIn("Nota de crédito (Ecuador)", self.titulos(self.diag(trama(cod="04"))))
        self.assertNotIn("Nota de crédito (Ecuador)", self.titulos(self.diag(trama())))


class Catalogo(unittest.TestCase):
    def test_tls_del_sri(self):
        r = D.MENSAJES
        txt = "[Post Envio] - [Intento:1] - [Could not establish trust relationship for the SSL/TLS secure channel with authority 'x']"
        self.assertTrue(any(__import__("re").search(m[0], txt, 2) and "Caída" in m[1] for m in r))

    def test_fecha_ec(self):
        self.assertTrue(any("EmisoresNoValidaFechaProcesoEC" in m[0] for m in D.MENSAJES))

    def test_direccion_cr(self):
        c = P.clasificar("La dirección del receptor es inválida")
        self.assertEqual(c[0], "direccion_cr")

    def test_version(self):
        self.assertEqual(D.VERSION, "1.21")


class Pendientes(unittest.TestCase):
    def test_tls_es_sin_conexion(self):
        c = P.clasificar("Could not establish trust relationship for the SSL/TLS secure channel")
        self.assertEqual(c[0], "conexion")

    def test_ventana_fecha(self):
        c = P.clasificar("Error: la fecha de emisión no está permitida para reprocesar (EmisoresNoValidaFechaProcesoEC)")
        self.assertEqual(c[0], "ventana_fecha")
        acc, _ = P.regla_pais("EC", "ventana_fecha", False)
        self.assertEqual(acc, P.A_REVISAR)

    def test_direccion_cr_va_a_reemision(self):
        acc, _ = P.regla_pais("CR", "direccion_cr", True)
        self.assertEqual(acc, P.A_CR)
        acc, _ = P.regla_pais("EC", "direccion_cr", True)
        self.assertEqual(acc, P.A_REVISAR)



class RazonSocialVacia(Base):
    def test_ec_sin_razon_social(self):
        t = trama().replace("<RazonSocial>CLIENTE PRUEBA</RazonSocial>", "<RazonSocial></RazonSocial>")
        self.assertIn("RazonSocial vacía", self.titulos(self.diag(t)))

    def test_ec_con_razon_social(self):
        self.assertNotIn("RazonSocial vacía", self.titulos(self.diag(trama())))


class Pasaporte(Base):
    def test_pasaporte_como_cedula(self):
        d = self.diag(trama(tipo="05", num="AB123456"))
        self.assertIn("parece pasaporte", self.titulos(d))

    def test_fix_pasaporte(self):
        t = D.corregir_texto(trama(tipo="05", num="AB123456"), ["ec_pasaporte"])
        t = t[0] if isinstance(t, tuple) else t
        self.assertIn("<TipoIdentificacion>06</TipoIdentificacion>", t)

    def test_cedula_normal_no_avisa(self):
        self.assertNotIn("pasaporte", self.titulos(self.diag(trama())))


class CatalogoSintomas(unittest.TestCase):
    def test_no_suben_al_portal(self):
        D.cargar_mensajes()
        txt = "desde ayer no suben las facturas a Satcom"
        import re
        self.assertTrue(any(re.search(m[0], txt, re.I) for m in D.MENSAJES))


class NumeroVacio(Base):
    def test_sin_numero(self):
        t = trama().replace("<NumeroDocumento>001-001-000000001</NumeroDocumento>", "<NumeroDocumento></NumeroDocumento>")
        self.assertIn("NumeroDocumento vacío", self.titulos(self.diag(t)))

    def test_con_numero(self):
        self.assertNotIn("NumeroDocumento vacío", self.titulos(self.diag(trama())))

if __name__ == "__main__":
    unittest.main()


class PagoMayor(Base):
    def _con_pagos(self, monto):
        t = trama().replace("<Pais>", "<Pagos><Pago><Total>%s</Total></Pago></Pagos><Pais>", 1) % () if False else trama()
        return t.replace("<Pais>Ecuador", "<Pagos><Pago><Total>%s</Total></Pago></Pagos><Pais>Ecuador" % monto, 1)

    def test_pago_superior_avisa(self):
        self.assertIn("formas de pago suman", self.titulos(self.diag(self._con_pagos("1150.00"))))

    def test_pago_exacto_no_avisa(self):
        self.assertNotIn("formas de pago suman", self.titulos(self.diag(self._con_pagos("115.00"))))

    def test_catalogo_ticket_llave_y_tranaction(self):
        txt = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "reglas_pais.json"), encoding="utf-8").read()
        self.assertIn("TranActionId", txt)
        self.assertIn("llave criptogr", txt)


class CatalogoTanda3(unittest.TestCase):
    def test_patrones(self):
        import json, re
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        msgs = json.load(open(ruta, encoding="utf-8"))["mensajes"]
        casos = {"error conexión con el autorizador": "EC", "RUC con un dígito menos o adicional": "EC",
                 "consecutivo inicial ya emitido": "CO", "el producto no tiene cabys": "CR"}
        for texto, pais in casos.items():
            self.assertIn(pais, [m["pais"] for m in msgs if re.search(m["patron"], texto, re.I)], texto)


class CatalogoTanda4(unittest.TestCase):
    def _hay(self, texto, pais):
        import json, re, os
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        d = json.load(open(ruta, encoding="utf-8"))
        return any(m["pais"] == pais and re.search(m["patron"], texto, re.I) for m in d["mensajes"])

    def test_nc_sin_documento_asociado(self):
        self.assertTrue(self._hay("La nota de crédito sin documento asociado", "EC"))

    def test_iva_mezclado_mismo_codigo(self):
        self.assertTrue(self._hay("mismo código de transacción con IVA 19% y 0%", "CO"))

    def test_pdf_vs_xml(self):
        self.assertTrue(self._hay("Valor total del PDF diferente al XML", "EC"))


class CatalogoTanda5(unittest.TestCase):
    def _hay(self, texto, pais):
        import json, re, os
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        d = json.load(open(ruta, encoding="utf-8"))
        return any(m["pais"] == pais and re.search(m["patron"], texto, re.I) for m in d["mensajes"])

    def test_cr_barrio(self):
        self.assertTrue(self._hay("cvc-maxLength-valid: length = '75' ... maxLength '50' for type '#AnonType_BarrioUbicacionType'", "CR"))

    def test_cr_cabys_invalido(self):
        self.assertTrue(self._hay("El código indicado en el campo 'Código de Producto/Servicio' no se encuentra en el Catálogo de Bienes y Servicios CAByS", "CR"))

    def test_cr_precio_cero(self):
        self.assertTrue(self._hay("El precio unitario de la línea debe ser mayor a cero", "CR"))

    def test_cr_gravados(self):
        self.assertTrue(self._hay("El monto total de servicios gravados no coincide con la suma", "CR"))


class CatalogoTanda6(unittest.TestCase):
    def _hay(self, texto, pais):
        import json, re, os
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        d = json.load(open(ruta, encoding="utf-8"))
        return any(m["pais"] == pais and re.search(m["patron"], texto, re.I) for m in d["mensajes"])

    def test_ec_ya_autorizado(self):
        self.assertTrue(self._hay("los documentos ya se encontraban en estado Recibido y Autorizado ante el SRI", "EC"))

    def test_co_nc_sin_referencia(self):
        self.assertTrue(self._hay("La nota de crédito sin referencia a factura", "CO"))


class CatalogoTanda7(unittest.TestCase):
    def _hay(self, texto, pais):
        import json, re, os
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        d = json.load(open(ruta, encoding="utf-8"))
        return any(m["pais"] == pais and re.search(m["patron"], texto, re.I) for m in d["mensajes"])

    def test_ec_id_caracteres(self):
        self.assertTrue(self._hay("NumeroIdentificacion contiene caracteres inválidos. Solo se permiten letras", "EC"))

    def test_co_rango_inferior(self):
        self.assertTrue(self._hay("Número de factura es inferior al número inicial del rango de numeración autorizado", "CO"))

    def test_ec_minibar(self):
        self.assertTrue(self._hay("el producto minibar no esta enviando impuestos", "EC"))

    def test_ec_iva15(self):
        self.assertTrue(self._hay("facturas sin autorizar por el cambio de iva al 15%", "EC"))

    def test_ec_email_100(self):
        self.assertTrue(self._hay("superando el valor máximo permitido de 100 caracteres en el campo email", "EC"))


class IdCaracteres(Base):
    def test_punto_inicial_ec_es_error(self):
        d = self.diag(trama(tipo="04", num=".0918959412001"))
        self.assertIn("NumeroIdentificacion con caracteres no permitidos (.0918959412001)", self.titulos(d))

    def test_id_normal_no_avisa(self):
        d = self.diag(trama())
        self.assertFalse([t for t in self.titulos(d) if "caracteres no permitidos" in t])

    def test_guion_permitido(self):
        d = self.diag(trama(tipo="06", num="AB-123"))
        self.assertFalse([t for t in self.titulos(d) if "caracteres no permitidos" in t])


class CatalogoObjectRef(unittest.TestCase):
    def test_object_reference(self):
        import json, re, os
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        d = json.load(open(ruta, encoding="utf-8"))
        self.assertTrue(any(m["pais"] == "EC" and re.search(m["patron"], "Object reference not set", re.I) for m in d["mensajes"]))


class CatalogoTanda8(unittest.TestCase):
    def _hay(self, texto, pais):
        import json, re, os
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        d = json.load(open(ruta, encoding="utf-8"))
        return any(m["pais"] == pais and re.search(m["patron"], texto, re.I) for m in d["mensajes"])

    def test_otras_senas(self):
        self.assertTrue(self._hay("En otras señas están enviando un punto", "CR"))

    def test_actividad_hacienda(self):
        self.assertTrue(self._hay("Hacienda realizo un cambio de las actividades económicas a nivel nacional", "CR"))

    def test_total_no_sujeto(self):
        self.assertTrue(self._hay("El resumen de la factura carece del monto Total No Sujeto -107", "CR"))

    def test_version_antigua(self):
        self.assertTrue(self._hay("todos los documentos del establecimiento rechazados", "CR"))

    def test_ya_tiene_nc(self):
        self.assertTrue(self._hay("indica que ya tiene una N/C que la aplica", "CR"))


class CatalogoNCRef(unittest.TestCase):
    def test_nc_referencia_inexistente(self):
        import json, re, os
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reglas_pais.json")
        d = json.load(open(ruta, encoding="utf-8"))
        t = "el documento electrónico que se deseaba hacer NC no existía en el ente fiscal"
        self.assertTrue(any(m["pais"] == "CR" and re.search(m["patron"], t, re.I) for m in d["mensajes"]))
