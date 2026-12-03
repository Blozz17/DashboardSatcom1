# -*- coding: utf-8 -*-
"""Pruebas de los arreglos de la revisión completa del 27/11/2026 (Reproceso web, In a DTO, dashboard, diagnóstico)."""
import io
import os
import json
import contextlib
import unittest

import _base
import reproceso_web as RW
import in_a_dto as IN
import satcom_dashboard as D
import diagnostico_mysatcom as DG
import doctor_tramas as DT

FLIP = os.path.join(_base.HERRAMIENTAS, "flip_rx.py")

CAMPOS = {"evento": "Evento", "mensaje": "Mensaje", "hora": "Hora", "detalle": "DetalleEventoTexto"}


class EventosConDetalle(unittest.TestCase):          # lab FE160001: Mensaje "Consulte el detalle->" + DetalleEventoTexto
    def test_toma_el_detalle(self):
        f = {"Mensaje": "Consulte el detalle->", "DetalleEventoTexto": "[Error 1):  No fue posible generar el documento "
             "electrónico.\r\nError 2):  [No es posible leer la firma electronica.] - [C:\\x\\9015185272_0_.p12]\r\n]\r\n"}
        m = RW._mensaje_evento(f, CAMPOS)
        self.assertIn("firma electronica", m)
        self.assertNotIn("Consulte", m)

    def test_sin_detalle_queda_el_mensaje(self):
        self.assertEqual(RW._mensaje_evento({"Mensaje": "[Valida DTO]", "DetalleEventoTexto": ""}, CAMPOS), "[Valida DTO]")

    def test_consulte_sin_detalle_no_es_motivo(self):
        ev = [dict(evento="Proceso_Error", mensaje="Consulte el detalle->", hora="2026-11-27 15:16:15")]
        self.assertEqual(RW.errores_de_eventos(ev), [])

    def test_firma_es_manual(self):
        acc, fixes, motivo = RW.decidir([{"mensaje": "Error 2): [No es posible leer la firma electronica.] - [x.p12]"}],
                                        {"pais": "CO", "hallazgos": [{"nivel": "ERROR", "fix": "cufe"}]})
        self.assertEqual(acc, "manual", motivo)
        self.assertIn("configuración", motivo)

    def test_mensaje_propio_se_conserva(self):           # unión 27/11: mensaje real + detalle -> los dos
        m = RW._mensaje_evento({"Mensaje": "Error al firmar", "DetalleEventoTexto": "[a\r\nb]"}, CAMPOS)
        self.assertEqual(m, "Error al firmar · a | b")

    def test_receta_sin_columna_detalle(self):           # receta grabada de un HAR viejo: prueba DetalleEventoTexto igual
        c = {"evento": "Evento", "mensaje": "Mensaje", "hora": "Hora"}
        self.assertEqual(RW._mensaje_evento({"Mensaje": "Consulte el detalle->", "DetalleEventoTexto": "[x]"}, c), "x")

    def test_certificado_vencido_es_manual(self):         # lo que el catálogo del Doctor no nombra lo toma RE_FIRMA
        acc, _, motivo = RW.decidir([{"mensaje": "Certificado vencido del emisor"}], {"pais": "EC", "hallazgos": []})
        self.assertEqual(acc, "manual", motivo)


class InADto(unittest.TestCase):
    def setUp(self):
        self.tmp = _base.temporal()

    def _escribir(self, nombre, texto, enc="utf-8"):
        ruta = os.path.join(self.tmp, nombre)
        with open(ruta, "w", encoding=enc) as f:
            f.write(texto)
        return ruta

    def test_archivo_inexistente_error_claro(self):
        with self.assertRaises(ValueError):
            IN.convertir(os.path.join(self.tmp, "no.txt"))

    def test_no_es_trama(self):
        with self.assertRaises(ValueError):
            IN.convertir(self._escribir("x.xml", "<FacturaElectronica/>"))

    def test_sin_concepto_emision_ni_tipocambio(self):     # antes: AttributeError 'NoneType' ... 'text'
        ruta = self._escribir("InComprobante_262155300000000001.txt",
                              "<Requerimiento><Pais>Colombia</Pais><ResumenComprobante><TotalComprobante>10</TotalComprobante>"
                              "</ResumenComprobante><Detalles/></Requerimiento>")
        salida, avisos = IN.convertir(ruta)
        self.assertTrue(os.path.isfile(salida))
        self.assertIn("<ConceptoEmision>", open(salida, encoding="utf-8").read())

    def test_main_no_corta_el_lote(self):
        buena = self._escribir("InComprobante_262155300000000002.txt", "<Requerimiento><Detalles/></Requerimiento>")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cod = IN.main([os.path.join(self.tmp, "no.txt"), buena])
        self.assertEqual(cod, 1)
        self.assertIn("DTO ->", out.getvalue())

    def test_linea_sin_impuestos_ni_producto(self):       # unión 27/11: plantilla incompleta -> la de BK, con aviso
        ruta = self._escribir("InComprobante_262155300000000003.txt",
                              "<Requerimiento><Pais>Bolivia</Pais><ResumenComprobante><TotalComprobante>10</TotalComprobante>"
                              "</ResumenComprobante><Detalles><Detalle><Cantidad>1</Cantidad></Detalle></Detalles>"
                              "<InformacionAdicional><Campo><Descripcion>Pique</Descripcion><Valor>1 | 10</Valor></Campo>"
                              "</InformacionAdicional></Requerimiento>")
        salida, avisos = IN.convertir(ruta, sellar=False)
        self.assertTrue(os.path.isfile(salida))
        self.assertTrue(any("Producto/Descripcion" in a for a in avisos), avisos)

    def test_doctor_in_a_dto_lote(self):                 # Doctor 1.14: --in-a-dto usa el lote de in_a_dto
        buena = self._escribir("InComprobante_262155300000000004.txt", "<Requerimiento><Detalles/></Requerimiento>")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cod = DT.main(["--in-a-dto", self._escribir("x.xml", "<FacturaElectronica/>"), buena])
        self.assertEqual(cod, 1)
        self.assertIn("ERROR x.xml", out.getvalue())
        self.assertIn("DTO ->", out.getvalue())


class Dashboard(unittest.TestCase):
    def test_trama_cp1252_declarada_utf8(self):           # FTP\Entrada FLIP-*.xml: antes "no es una trama de Satcom"
        ruta = os.path.join(_base.temporal(), "FLIP-1.xml")
        with open(ruta, "wb") as f:
            f.write('<?xml version="1.0" encoding="utf-8"?><Requerimiento><Codigo>01</Codigo>'
                    '<NumeroDocumento>FE1</NumeroDocumento><Descripcion>Facturación</Descripcion></Requerimiento>'.encode("cp1252"))
        d = D.leer_trama_xml(ruta)
        self.assertIsNotNone(d)
        self.assertEqual(d["numero"], "FE1")

    def test_buscar_incluye_xml_sueltos(self):
        c = _base.temporal()
        open(os.path.join(c, "FLIP-2.xml"), "w").write("<Requerimiento><NumeroDocumento>FE77</NumeroDocumento></Requerimiento>")
        self.assertTrue(D.buscar_numero("FE77", D.archivos_para_buscar([c], [])))

    def test_buscar_baja_a_subcarpetas(self):              # 3.4.1: datos\in, datos\logs (prueba con datos reales del PC)
        c = _base.temporal()
        os.makedirs(os.path.join(c, "in"))
        open(os.path.join(c, "in", "FLIP-3.xml"), "w").write("<Requerimiento><NumeroDocumento>FE88</NumeroDocumento></Requerimiento>")
        self.assertTrue(D.buscar_numero("FE88", D.archivos_para_buscar([c], [])))

    def test_in_formato_barras(self):                      # in_a_dto 1.1.1: "VE|...", "IT|..." -> mensaje claro
        c = _base.temporal()
        ruta = os.path.join(c, "InComprobante_262090216770530909.txt")
        open(ruta, "w").write("VE|1|2\nIT|a\n")
        with self.assertRaises(ValueError) as cm:
            IN.convertir(ruta)
        self.assertIn("barras", str(cm.exception))

    def test_buscar_vacio_no_abre_ventana(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(D.main(["--buscar", " "]), 2)


class RxInvalido(unittest.TestCase):                    # flip_rx 1.18 + dashboard 3.4
    def setUp(self):
        self.tmp = _base.temporal()
        self.raro = os.path.join(self.tmp, "rx_raro.json")
        json.dump({"DocumentInfo": {"HotelCode": "H1", "BillNo": "77"}, "FolioInfo": [1, 2]}, open(self.raro, "w"))
        self.cortado = os.path.join(self.tmp, "rx_cortado.json")
        open(self.cortado, "w").write('{"DocumentInfo": {"HotelCode": "H1", "BillNo": "78"}, "FolioInfo": {"Folio')

    def test_no_sale_correcta(self):
        for x in (self.raro, self.cortado):
            r = D.inspeccionar(x, FLIP)
            self.assertEqual((r["tipo"], r["color"]), ("rx", "bad"), x)
            self.assertIn("inválido", r["filas"][0][1])

    def test_lote_lo_muestra_como_rx(self):
        filas, _ = D.inspeccionar_lote([self.raro], FLIP)
        self.assertEqual(filas[0][1], "RX")
        self.assertEqual(filas[0][3], "RX inválido")
        self.assertEqual(filas[0][-1], "bad")


class Diagnostico(unittest.TestCase):
    def test_revisar_config_inexistente(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(DG.main(["--revisar", os.path.join(_base.temporal(), "no.config")]), 1)
        self.assertIn("No se pudo leer", out.getvalue())


if __name__ == "__main__":
    unittest.main()
