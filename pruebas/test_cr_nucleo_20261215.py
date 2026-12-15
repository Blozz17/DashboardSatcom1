# -*- coding: utf-8 -*-
"""Caracterizacion del nucleo de Reemision CR (consecutivos, claves de 50, lotes de 10, filas danadas, consecutivo ya
usado). Debe pasar igual con reemision_cr.py de antes y con el nucleo extraido a cr_reemision_nucleo.py.
Todo inventado: sin datos de clientes y con secuenciales simulados."""
import os, sys, tempfile, unittest, zipfile
from datetime import datetime
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reemision_cr as R

CED = "3101000001"                                  # inventada
CAB = ["IdReq", "Fecha", "Identificacion", "RazonSocial", "TipoDocumento", "NumeroComprobante", "Estado", "ClaveNumerica"]
AHORA = datetime(2026, 12, 1, 10, 0)


def num(cons, tipo="01"):
    return "001" + "00010" + tipo + "%010d" % cons


def clave(n, ced=CED):
    return "506" + "301126" + ced.zfill(12) + n + "1" + "12345678"


def fila(idr, cons, estado="Rechazado", tipo="01"):
    n = num(cons, tipo)
    return [str(idr), "46343", "3101000009", "CLIENTE DE PRUEBA", "Factura electronica", n, estado, clave(n)]


FILAS = [["EMISOR DE PRUEBA"] + [""] * 7, CAB]
FILAS += [fila(111000000000000000 + i, 18300 + i) for i in range(25)]        # 25 validas: 3 lotes (10, 10, 5)
FILAS += [fila(222000000000000001, 18300)]                                   # consecutivo repetido
FILAS += [fila(222000000000000002, 18400, estado="Aceptado")]                # ya aceptado: no se reemite
FILAS += [fila(222000000000000003, 700, tipo="03")]                          # otra serie (nota de credito)
DANADA = ["222000000000000004", "46343", "3101000009", "X", "Factura electronica", "1.00100010010000E+19", "Rechazado",
          clave(num(18500))]


def _celda(r, c, v):
    ref = "%s%d" % ("ABCDEFGH"[c], r)
    if isinstance(v, str) and v.startswith("NUM:"):
        return '<c r="%s"><v>%s</v></c>' % (ref, v[4:])
    return '<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (ref, v)


def hacer_xlsx(ruta, filas):
    filas_xml = "".join('<row r="%d">%s</row>' % (i, "".join(_celda(i, j, v) for j, v in enumerate(f) if v != ""))
                        for i, f in enumerate(filas, 1))
    hoja = ('<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<sheetData>%s</sheetData></worksheet>" % filas_xml)
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", hoja)


DTO = """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento>
  <InformacionAdicional><Campo id="9"><Descripcion>Timestamp</Descripcion><Valor>2026-11-16T15:37:36-06:00</Valor></Campo></InformacionAdicional>
  <Codigo>01</Codigo>
  <NumeroDocumento>%(nd)s</NumeroDocumento>
  <FechaEmision>16/11/2026 15:37:31</FechaEmision>
  <EstadoComprobante>Rechazado</EstadoComprobante>
  <ClaveAcceso>%(clave)s</ClaveAcceso>
  <NumeroAutorizacion>%(clave)s</NumeroAutorizacion>
  <FechaAutorizacion>16/11/2026 15:40:00</FechaAutorizacion>
  <IdRequerimiento>%(idr)s</IdRequerimiento>
  <Pais>CostaRica</Pais>
  <Establecimiento>001</Establecimiento>
  <Punto>00010</Punto>
</Requerimiento>
"""


class Excel(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="satcom_cr_")
        self.x = os.path.join(self.d, "rechazados.xlsx")
        hacer_xlsx(self.x, FILAS + [DANADA[:5] + ["NUM:1.00100010010000E+19"] + DANADA[6:]])
        self.comps = R.leer_excel(self.x)

    def test_filas_danadas_y_repetidas_quedan_fuera(self):
        ok = [c for c in self.comps if c.ok]
        mal = [c for c in self.comps if not c.ok]
        self.assertEqual(len(ok), 26)                                # 25 + la nota de credito
        motivos = " | ".join(" ".join(c.problemas) for c in mal)
        self.assertIn("Repetido", motivos)
        self.assertIn("ya está aceptado", motivos)
        self.assertIn("perdió dígitos", motivos)                    # la celda danada por Excel

    def test_planear_asigna_consecutivos_y_claves(self):
        p = R.planear(self.comps, {"001-00010-01": 19000, "001-00010-03": 800}, ahora=AHORA)
        self.assertEqual(p["errores"], [])
        fe = [a for a in p["asignaciones"] if a.comp.partes["tipo"] == "01"]
        self.assertEqual([a.consecutivo_nuevo for a in fe], list(range(19000, 19025)))
        self.assertEqual(fe[0].numero_nuevo, num(19000))
        for a in p["asignaciones"]:
            self.assertEqual(len(a.clave_nueva), 50)
            pc = R.partes_clave(a.clave_nueva)
            self.assertEqual((pc["numero"], pc["cedula"]), (a.numero_nuevo, CED.zfill(12)))
        self.assertEqual(p["avance"][("003101000001", "001", "00010", "01")], (19000, 19024, 19025, 25))
        for a in p["asignaciones"]:                                   # nada del plan trae filas danadas
            self.assertTrue(a.comp.ok)

    def test_siguiente_ya_usado_en_el_excel_no_avanza(self):
        p = R.planear(self.comps, {"001-00010-01": 18310, "001-00010-03": 800}, ahora=AHORA)
        self.assertTrue(any("no puede ser menor o igual" in e for e in p["errores"]))
        self.assertEqual([a for a in p["asignaciones"] if a.comp.partes["tipo"] == "01"], [])

    def test_consecutivo_ya_usado_en_una_reemision_anterior(self):
        reg = os.path.join(self.d, "registro.jsonl")
        p1 = R.planear(self.comps, {"001-00010-01": 19000, "001-00010-03": 800}, ahora=AHORA)
        R.registrar(reg, p1, "avance")
        p2 = R.planear(self.comps, {"001-00010-01": 19010, "001-00010-03": 900}, ahora=AHORA, registro=reg)
        self.assertTrue(any("ya se usaron" in e for e in p2["errores"]))
        with self.assertRaises(R.ErrorSecuencial):                    # con errores no se avanza nada
            R.avanzar_secuenciales(_ConexionFalsa(), p2, ensayo=True)

    def test_dto_en_lotes_de_10(self):
        p = R.planear(self.comps, {"001-00010-01": 19000, "001-00010-03": 800}, ahora=AHORA)
        dtos = os.path.join(self.d, "dtos")
        os.makedirs(dtos)
        for a in p["asignaciones"]:
            if a.comp.partes["tipo"] != "01":
                continue
            with open(os.path.join(dtos, "Comprobante_%s.xml" % a.comp.id_req), "w", encoding="utf-8") as f:
                f.write(DTO % dict(nd="%010d" % a.comp.partes["consecutivo"], clave=a.comp.clave, idr=a.comp.id_req))
        r = R.preparar_dtos(p, dtos, self.d, ahora=AHORA, aduana=False)
        self.assertEqual(len(r["listos"]), 25)
        lotes = {}
        for a, ruta in r["listos"]:
            lotes.setdefault(ruta.parent.name, []).append(ruta)
        self.assertEqual(sorted(len(v) for v in lotes.values()), [5, 10, 10])
        self.assertEqual(len(r["sin_dto"]), 1)                        # la nota de credito no trae DTO
        with open(r["listos"][0][1], encoding="utf-8") as f:
            t = f.read()
        self.assertIn("<NumeroDocumento>0000019000</NumeroDocumento>", t)
        self.assertNotIn("<NumeroAutorizacion>", t)


class _Cur:
    def execute(self, *a):
        raise AssertionError("no debe tocar la BD")


class _ConexionFalsa:
    def cursor(self):
        return _Cur()

    def rollback(self):
        pass


class Secuenciales(unittest.TestCase):
    def test_sql_avance_y_ensayo(self):
        comps = R.leer_filas([CAB] + [fila(111000000000000000 + i, 18300 + i) for i in range(3)])
        p = R.planear(comps, {"001-00010-01": 19000}, ahora=AHORA)
        sql = R.sql_avance(p)
        sql.encode("ascii")
        self.assertIn("BEGIN TRAN", sql)
        self.assertIn("Secuencia = 19002", sql)
        self.assertIn("Secuencia = 18999", sql)


class Extraccion(unittest.TestCase):
    def test_reemision_cr_reexpone_el_nucleo(self):
        import cr_reemision_nucleo as N
        for nombre in ("leer_excel", "revisar", "planear", "armar_clave", "armar_numero", "dto_reemision", "preparar_dtos",
                       "avanzar_secuenciales", "sql_avance", "ErrorSecuencial", "Comprobante"):
            self.assertIs(getattr(R, nombre), getattr(N, nombre), nombre)
        self.assertEqual(R.VERSION, "1.5")

    def test_el_nucleo_no_importa_qt(self):
        raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(raiz, "cr_reemision_nucleo.py"), encoding="utf-8") as f:
            self.assertNotIn("import PySide6", f.read())


if __name__ == "__main__":
    unittest.main()
