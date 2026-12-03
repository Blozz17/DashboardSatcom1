# -*- coding: utf-8 -*-
"""Cheques de Micros a mySatcom 1.0: hoja CHK A CARGAR, consulta, pegado de Interactive SQL, elegir fila y web."""
import os
import unittest
import zipfile
from datetime import datetime

import _base
import micros_carga as MC

URL = ("https://siat.impuestos.gob.bo/consulta/QR?&nit=1015531026&cuf=457C469DB073EBA1B912EE5394ADA70B0813723BDE27B3D67"
       "EA332F74&numero=%s&t=2")


def _xlsx(ruta, hojas):
    """Excel mínimo (cadenas en línea) con varias hojas: [(nombre, filas)]."""
    def celda(i, j, v):
        ref = "%s%d" % (chr(65 + j), i + 1)
        if isinstance(v, (int, float)):
            return '<c r="%s"><v>%s</v></c>' % (ref, v)
        return '<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (ref, v)
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns:r="r"><sheets>%s</sheets></workbook>' % "".join(
            '<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (n, k + 1, k + 1) for k, (n, _) in enumerate(hojas)))
        # a propósito, la hoja 1 del libro es sheet2.xml (el orden de archivos no es el del libro)
        z.writestr("xl/_rels/workbook.xml.rels", "<Relationships>%s</Relationships>" % "".join(
            '<Relationship Id="rId%d" Target="worksheets/sheet%d.xml"/>' % (k + 1, len(hojas) - k) for k in range(len(hojas))))
        for k, (_, filas) in enumerate(hojas):
            xml = "".join('<row r="%d">%s</row>' % (i + 1, "".join(celda(i, j, v) for j, v in enumerate(f) if v != ""))
                          for i, f in enumerate(filas))
            z.writestr("xl/worksheets/sheet%d.xml" % (len(hojas) - k),
                       '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>%s'
                       '</sheetData></worksheet>' % xml)


CAB = ["Punto", "Empleado de cierre", "Sucursal+Punto+ticket", "Número de ticket", "Fecha de negocio",
       "Fecha y hora de cierre", "Tipo de medio", "Importe de pago", "Subtotal de ticket", "Importe de descuento",
       "Sucursal", "Punto", "Factura", "Comentario"]
# como en el video: 10/11/2026 22:27 = 46336.935...
FILAS = [["CHK A CARGAR A MYSATCOM"], [], CAB,
         ["Bar Cielo SC", "Alejandr Vargas", "346834", 6834, 46336, 46336.93541666667, "EFECTIVO", 150, 150, 0, 3, 4, "#N/D", "MICROS"],
         ["Caliente", "Diego An Saravia", "252374", 2374, 46338, 46338.79791666667, "VISA", 25, 25, 0, 2, 5, "#N/D", "MICROS"],
         ["Eventos", "Gualbert Santilla", "093919", 3919, 46333, 46333.97291666667, "VISA", 120, 120, 0, 0, 9, "#N/D", "MICROS"]]

# Pegado de Interactive SQL (Copiar datos > Filas con encabezados): tabulado, punto de miles y coma decimal.
PEGADO = "\t".join(MC.COLUMNAS + ["DOC_ID", "DOC_MOTIVO"]) + "\n" + "\n".join("\t".join(f + ["1", f[0], "(NULL)"]) for f in [
    # el mismo cheque 6834 en otra fecha (año anterior) y el bueno del 10/11/2026 22:27
    ["178.315", "43.406", "03/11/2026 09:48 PM", "6.834", "9", "224. Daniela Justiniano", "185. Rodrigo Gutierrez",
     "0,000", "150,000", "0,000", "0,000", "0,000", "0,00", "0", "AAA", URL % "16200", "(NULL)", "16", "4", "0"],
    ["179.729", "16.393", "10/11/2026 10:27 PM", "6.834", "10", "229. Alejandr Vargas", "196. Carlos Nakamura",
     "0,000", "150,000", "0,000", "0,000", "0,000", "0,00", "0", "457C469DB073EBA1B912EE5394ADA70B0813723BDE27B3D67EA332F74",
     URL % "16393", "(NULL)", "21", "4", "0"],
    # 2374: fila sin DOC_URL (no se facturó)
    ["180.001", "", "12/11/2026 07:09 PM", "2.374", "5", "262. Diego An Saravia", "262. Diego An Saravia",
     "0,000", "25,000", "0,000", "0,000", "0,000", "0,00", "0", "(NULL)", "(NULL)", "(NULL)", "11", "13", "0"],
])


class Excel(unittest.TestCase):
    def setUp(self):
        self.d = _base.temporal()
        self.ruta = os.path.join(self.d, "39.Revision SIAT.xlsx")
        _xlsx(self.ruta, [("CHK A CARGAR", FILAS), ("FACTURAS A ANULAR SIAT", [["x"]]), ("FACTURAS A REPROCESAR", [["y"]])])

    def test_hoja_y_columnas(self):
        hoja, ch = MC.leer_excel(self.ruta)
        self.assertEqual(hoja, "CHK A CARGAR")
        self.assertEqual([c.ticket for c in ch], ["6834", "2374", "3919"])
        c = ch[0]
        self.assertEqual((c.rvc, c.empleado, c.sucursal, c.punto, c.importe), ("Bar Cielo SC", "Alejandr Vargas", "3", "4", 150.0))
        self.assertEqual(c.cierre.strftime("%d/%m/%Y %H:%M"), "10/11/2026 22:27")

    def test_consulta(self):
        _, ch = MC.leer_excel(self.ruta)
        sql = MC.sql_micros(ch)
        self.assertIn('FROM "DBA"."DOCUMENTO" D', sql)
        self.assertIn("D.DOC_PROCESO_FE, '#' AS SATCOM_FIN, D.*", sql)
        self.assertIn("CAST(D.DOC_BASE_DIF_CERO AS VARCHAR(40)) AS DOC_BASE_DIF_CERO", sql)
        self.assertIn("DOC_CHECK_NUM IN ('2374', '3919', '6834')", sql)
        self.assertIn("DOC_FECHA >= '2026-11-06' AND DOC_FECHA < '2026-11-14'", sql)
        self.assertTrue(sql.rstrip().endswith("COMMIT;"))
        self.assertNotRegex(sql.upper(), r"\b(UPDATE|DELETE|INSERT)\b")

    def test_cruce(self):
        _, ch = MC.leer_excel(self.ruta)
        cr = MC.cruzar(ch, MC.filas_de_pegado(PEGADO))
        a, b, c = cr
        self.assertEqual(a.estado, "encontrado")
        self.assertEqual(a.doc.doc_id, "179729")
        self.assertEqual(a.doc.numero, "16393")
        self.assertEqual(a.completo, "003-004-010000016393")
        self.assertTrue(a.doc.cuf.startswith("457C469D"))
        self.assertEqual(b.estado, "sin_factura")
        self.assertEqual(c.estado, "no_micros")
        out = os.path.join(self.d, "out")
        os.makedirs(out)
        d = MC.escribir(cr, out, "SQL")
        self.assertTrue(os.path.exists(os.path.join(d, "resultado.csv")))
        with open(os.path.join(d, "para_cargar.json"), encoding="utf-8") as f:
            self.assertIn("16393", f.read())
        with open(os.path.join(d, "respaldo_micros.txt"), encoding="utf-8") as f:
            r = f.read()
        self.assertIn("DOC_MOTIVO", r)                   # el registro completo (D.*)
        self.assertIn("[línea pegada]", r)

    def test_relanzar(self):
        _, ch = MC.leer_excel(self.ruta)
        cr = MC.cruzar(ch, MC.filas_de_pegado(PEGADO))
        eleg, avisos = MC.para_relanzar(cr)
        self.assertEqual([c.doc.doc_id for c in eleg], ["179729"])
        self.assertTrue(any("mySatcom" in a for a in avisos))          # aviso: no se revisó la web
        self.assertTrue(any("2374" in a for a in avisos))              # sin factura
        sql = MC.sql_relanzar(eleg)
        self.assertIn('UPDATE "DBA"."DOCUMENTO" SET DOC_PROCESO_FE = 0 WHERE DOC_ID = 179729 '
                      "AND DOC_CHECK_NUM = '6834' AND DOC_PROCESO_FE = 1;", sql)
        self.assertEqual(sum(1 for l in sql.splitlines() if l.startswith("UPDATE")), 1)
        self.assertNotIn("DELETE", sql.upper())
        self.assertIn("COMMIT;", sql)
        # ya revisado en la web y está: no se relanza
        cr[0].web = "ya_esta"
        self.assertEqual(MC.para_relanzar(cr)[0], [])
        cr[0].web = "falta"
        self.assertEqual(len(MC.para_relanzar(cr)[0]), 1)
        cr[0].doc.proceso_fe = 0
        self.assertEqual(MC.para_relanzar(cr)[0], [])
        cr[0].doc.proceso_fe, cr[0].estado = 1, "dudoso"
        self.assertEqual(MC.para_relanzar(cr)[0], [])
        out = os.path.join(self.d, "rel")
        os.makedirs(out)
        cr[0].estado = "encontrado"
        MC.escribir_relanzar(cr, MC.para_relanzar(cr)[0], out)
        self.assertTrue(os.path.exists(os.path.join(out, "relanzar_micros.sql")))
        self.assertTrue(os.path.exists(os.path.join(out, "respaldo_micros.txt")))


class Pegado(unittest.TestCase):
    def test_sin_encabezados_y_con_numero_de_fila(self):
        lineas = PEGADO.split("\n")[1:]
        txt = "\n".join("%d\t%s" % (i + 1, l) for i, l in enumerate(lineas))
        f = MC.filas_de_pegado(txt)
        self.assertEqual(f[1]["DOC_ID"], "179.729")
        self.assertEqual(f[1]["DOC_PROCESO_FE"], "1")
        self.assertEqual(MC.documento(f[1]).numero, "16393")
        self.assertEqual(MC.documento(f[1]).doc_id, "179729")

    def test_copia_con_comas(self):
        """v1.4: Interactive SQL copia 'Filas' con comas y montos con coma decimal (formato del caso 3028, datos de prueba)."""
        propias = ["182269", "33928", "2026-11-26 10:49:51.879", "3028", "12", "200116. Jose Yer Rodriguez",
                   "200116. Jose Yer Rodriguez", "0.000", "30.000", "0.000", "0.000", "0.000", "0.00", "0", "CUFPRUEBA",
                   URL % "33928", "(NULL)", "23", "4", "5", "1", "#"]
        resto = "182269,7045,45,33928,2026-11-26 10:49:51.879,3028,12,1,X,X,0,000,30,000,0,000,(NULL),true,0,00"
        linea = ",".join(propias) + "," + resto
        f = MC.filas_de_pegado(linea)
        self.assertEqual(len(f), 1)
        d = MC.documento(f[0])
        self.assertEqual((d.doc_id, d.numero, d.check, d.proceso_fe, d.total), ("182269", "33928", "3028", 1, 30.0))
        self.assertEqual(d.fecha, datetime(2026, 11, 26, 10, 49, 51))
        self.assertIn(resto, f[0]["_LINEA"])            # D.* completo queda para el respaldo
        ch = MC.cheques_de_texto("3028 26-11-2026 10:49 30.00 2 5 Jose Yer Rodriguez")
        c = MC.cruzar(ch, f)[0]
        self.assertEqual(c.estado, "encontrado")
        self.assertEqual(c.completo, "002-005-010000033928")
        self.assertIn("WHERE DOC_ID = 182269 AND DOC_CHECK_NUM = '3028' AND DOC_PROCESO_FE = 1;",
                      MC.sql_relanzar(MC.para_relanzar([c])[0]))

    def test_numeros_y_fechas(self):
        self.assertEqual(MC.numero("1.205,000"), 1205.0)
        self.assertEqual(MC.numero("3.919"), 3919.0)
        self.assertEqual(MC.numero("150.50"), 150.5)
        self.assertEqual(MC.fecha("28/11/2026 10:05 PM"), datetime(2026, 11, 28, 22, 5))
        self.assertEqual(MC.fecha("2026-11-10 22:27:00.000"), datetime(2026, 11, 10, 22, 27))
        self.assertEqual(MC.fecha("10/11/2026 12:15 AM"), datetime(2026, 11, 10, 0, 15))

    def test_dos_filas_parecidas_queda_dudoso(self):
        ch = [MC.Cheque(fila=4, ticket="6834", cierre=datetime(2026, 11, 10, 22, 27), sucursal="3", punto="4")]
        filas = MC.filas_de_pegado(PEGADO)
        otra = dict(filas[1], DOC_ID="179.730", DOC_NUM="16.394", DOC_FECHA="10/11/2026 10:29 PM", DOC_URL=URL % "16394")
        self.assertEqual(MC.cruzar(ch, filas + [otra])[0].estado, "dudoso")


class AMano(unittest.TestCase):
    """v1.2: solo hay una captura de la hoja (caso cheque 3028, Caliente, 26-11-2026)."""
    def _ok(self, c):
        self.assertEqual(c.ticket, "3028")
        self.assertEqual(c.cierre, datetime(2026, 11, 26, 10, 49))
        self.assertEqual(c.importe, 30.0)
        self.assertEqual((c.sucursal, c.punto), ("2", "5"))

    def test_linea_corta(self):
        ch = MC.cheques_de_texto("3028 26-11-2026 10:49 30.00 2 5")
        self.assertEqual(len(ch), 1)
        self._ok(ch[0])

    def test_linea_con_palabras(self):
        c = MC.cheques_de_texto("cheque 3028, 26/11/2026 10:49, 30,00, suc 2 pto 5, Jose Yer Rodriguez")[0]
        self._ok(c)
        self.assertEqual(c.empleado, "Jose Yer Rodriguez")

    def test_fila_copiada_sin_encabezado(self):
        fila = "\t".join(["Caliente", "Jose Yer Rodriguez", "253028", "3028", "26-11-2026", "26-11-2026 10:49", "VISA",
                          "30.00", "30.00", "0.00", "2", "5", "#N/D", "Fact. 33928 Salto en correlatividad"])
        c = MC.cheques_de_texto(fila)[0]
        self._ok(c)
        self.assertEqual(c.rvc, "Caliente")

    def test_consulta_del_3028(self):
        sql = MC.sql_micros(MC.cheques_de_texto("3028 26-11-2026 10:49 30.00 2 5"))
        self.assertIn("DOC_CHECK_NUM IN ('3028')", sql)
        self.assertIn("DOC_FECHA >= '2026-11-25' AND DOC_FECHA < '2026-11-28'", sql)


class ConfigSender(unittest.TestCase):
    """v1.3: el usuario y la clave del Sybase están en el config del sender (appSettings DB_USER / DB_PWD)."""
    def _config(self, cuerpo):
        ruta = os.path.join(_base.temporal(), "mysatcom.sender.service.exe.config")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0"?><configuration>%s</configuration>' % cuerpo)
        return ruta

    def test_app_settings(self):
        r = self._config('<appSettings><add key="motor" value="Sybase"/><add key="DB_USER" value="usr_prueba"/>'
                         '<add key="DB_PWD" value="clave_prueba"/></appSettings>')
        c = MC.leer_config_sender(r)[0]
        self.assertEqual((c["dsn"], c["usuario"], c["clave"]), ("Micros", "usr_prueba", "clave_prueba"))

    def test_config_real_del_sender(self):
        """Forma del config visto en el video 01/12/2026 (valores de prueba): usuarioFESI / claveFESI van ANTES."""
        r = self._config('<appSettings><add key="motor" value="Sybase"/><add key="sistema" value="Micros"/>'
                         '<add key="dbSchema" value="dba"/><add key="tabla_actualizar" value="DOCUMENTO"/>'
                         '<add key="campo_actualizar" value="DOC_PROCESO_FE"/><add key="campo_filtrar" value="DOC_ID"/>'
                         '<add key="usuarioFESI" value="ftp_x"/><add key="claveFESI" value="ftp_y"/>'
                         '<add key="DB_SERVIDOR" value="Micros"/><add key="DB_USER" value="usr_prueba"/>'
                         '<add key="DB_PWD" value="clave_prueba"/></appSettings>')
        c = MC.leer_config_sender(r)[0]
        self.assertEqual((c["dsn"], c["usuario"], c["clave"]), ("Micros", "usr_prueba", "clave_prueba"))
        self.assertEqual((c["tabla"], c["campo"], c["filtro"]), ("DOCUMENTO", "DOC_PROCESO_FE", "DOC_ID"))
        antes = dict(MC.RELANZAR)
        try:
            MC.aplicar_config(dict(c, campo="DOC_PROCESO_FE; DROP"))           # nombre inválido: se ignora
            self.assertEqual(MC.RELANZAR["campo"], "DOC_PROCESO_FE")
            self.assertEqual(MC.RELANZAR["esquema"], "dba")
        finally:
            MC.RELANZAR.update(antes)

    def test_cadena_de_conexion(self):
        r = self._config('<connectionStrings><add name="FiscalDB" connectionString="DSN=FiscalDB;UID=a;PWD=b"/>'
                         '<add name="Pos" connectionString="DSN=micros;UID=u;PWD={c;d}"/></connectionStrings>')
        c = MC.leer_config_sender(r)[0]
        self.assertEqual((c["dsn"], c["usuario"], c["clave"]), ("micros", "u", "c;d"))


class Web(unittest.TestCase):
    class Cli:
        def __init__(self, filas):
            self.filas = filas

        def buscar(self, numero, desde, hasta, fresco=False, completo=""):
            return [f for f in self.filas if f["numero"].endswith(numero)]

    def _cruce(self):
        ch = MC.Cheque(fila=4, ticket="6834", cierre=datetime(2026, 11, 10, 22, 27), sucursal="3", punto="4")
        return MC.cruzar([ch], MC.filas_de_pegado(PEGADO))[0]

    def test_falta_aunque_el_numero_exista_en_otra_serie(self):
        # como en el video: 16393 existe en 002-006, 003-001... pero no en 003-004
        c = self._cruce()
        MC.revisar_web([c], self.Cli([dict(numero="002-006-010000016393", estado="Autorizado"),
                                      dict(numero="003-001-010000016393", estado="Autorizado")]), log=lambda *_: None)
        self.assertEqual(c.web, "falta")

    def test_ya_esta(self):
        c = self._cruce()
        MC.revisar_web([c], self.Cli([dict(numero="003-004-010000016393", estado="Autorizado")]), log=lambda *_: None)
        self.assertEqual(c.web, "ya_esta")


if __name__ == "__main__":
    unittest.main()
