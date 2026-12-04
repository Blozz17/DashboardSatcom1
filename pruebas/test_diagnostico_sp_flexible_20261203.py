# -*- coding: utf-8 -*-
"""Diagnóstico de SP 1.1 (03/12/2026, primera prueba real en HRSJ): búsqueda flexible (se escribió el número con 19
dígitos), impuestos globales vacíos con IVA por línea = aviso, y el conteo de líneas de detalle."""
import unittest

import _base  # noqa: F401
import diagnostico_sp as D

REAL = "00100001040000084652"
DET_COLS = ["id", "id_sat", "Identidad", "Cantidad", "SubTotal", "Total", "Descripcion"]
IMP_COLS = ["id", "id_sat", "Identidad", "Descripcion", "CodigoImpuesto", "CodigoTarifa", "ValorTarifa",
            "BaseImponible", "ValorImpuesto", "Exonerar", "CodigoItem"]
EXO_COLS = ["id", "id_sat", "identidad", "CodigoImpuesto", "CodigoTarifa", "TipoDocumento", "NumeroDocumento",
            "MontoImpuesto"]
DETALLES = [(DET_COLS, [(1, 97331590, 1, 1, 153639.82, 153639.82, "Alojamiento")]),
            (IMP_COLS, [(1, 97331590, 1, "", "01", "08", 13.0, 153639.82, 19973.18, False, "GROUP_1")]),
            (EXO_COLS, []), (["Id", "Identidad", "Descripcion", "Valor"], [])]


class Flexible(unittest.TestCase):
    def test_coincide_con_ceros_distintos(self):
        self.assertTrue(D.coincide_flexible("0010000104000084652", REAL))      # 19 dígitos (el caso real)
        self.assertTrue(D.coincide_flexible("001000010400000084652", REAL))    # un cero de más
        self.assertTrue(D.coincide_flexible("84652", REAL))
        self.assertTrue(D.coincide_flexible("FE-0000084652", REAL))

    def test_no_trae_otro_documento(self):
        self.assertFalse(D.coincide_flexible("0010000101000084652", REAL))     # factura (01), no tiquete (04)
        self.assertFalse(D.coincide_flexible("0010000104000084653", REAL))
        self.assertFalse(D.coincide_flexible("000", REAL))

    def test_buscar_caso_usa_la_cola(self):
        llamadas = []

        def consultar(sql, p=()):
            llamadas.append(p)
            if "LIKE ?" in sql and p == ("%84652",):
                return None, [(1, 97331590, 8, REAL, 0, "2026-11-26", 0, ""),
                              (2, 5, 8, "0010000101000084652", 0, "2026-11-25", 0, "")]
            return None, []
        casos = D.buscar_caso(None, "0010000104000084652", consultar)
        self.assertEqual([c["numero_comprobante"] for c in casos], [REAL])
        self.assertEqual(casos[0]["_como"], "flexible")
        self.assertIn(("%84652",), llamadas)

    def test_aviso_de_busqueda_flexible(self):
        api = {"peso_bases": lambda c: [], "buscar_caso": lambda c, v: [{"id": 1, "id_apiclient": 97331590,
               "id_emisor": 8, "numero_comprobante": REAL, "_como": "flexible"}],
               "fila_emisor": lambda c, i: {}, "procedimientos": lambda c: [], "definicion": lambda c, sp: ""}
        rep = D.diagnosticar(None, "0010000104000084652", pais="CR", api=api)
        self.assertTrue(any(REAL in a for a in rep["avisos"]))


class ImpuestosPorLinea(unittest.TestCase):
    def test_lineas_cuenta_solo_el_primer_resultado(self):
        n, m = D.evaluar("detalles", DETALLES)
        self.assertEqual(n, "OK")
        self.assertIn("1 línea(s) de detalle", m)
        self.assertIn("1 con impuesto por línea", m)

    def test_globales_vacios_con_iva_por_linea_es_aviso(self):
        partes = [{"parte": "impuestos_globales", "ejecutado": True, "error": None, "nivel": "ERROR", "mensaje": "",
                   "conjuntos": [(["id", "CodigoImpuesto"], [])]},
                  {"parte": "detalles", "ejecutado": True, "error": None, "nivel": "OK", "mensaje": "",
                   "conjuntos": DETALLES}]
        D.ajustar_impuestos_globales(partes)
        self.assertEqual(partes[0]["nivel"], "AVISO")
        self.assertIn("por línea", partes[0]["mensaje"])

    def test_globales_vacios_sin_iva_por_linea_sigue_error(self):
        partes = [{"parte": "impuestos_globales", "ejecutado": True, "error": None, "nivel": "ERROR", "mensaje": "x",
                   "conjuntos": [(["id"], [])]},
                  {"parte": "detalles", "ejecutado": True, "error": None, "nivel": "OK", "mensaje": "",
                   "conjuntos": [DETALLES[0]]}]
        D.ajustar_impuestos_globales(partes)
        self.assertEqual(partes[0]["nivel"], "ERROR")


if __name__ == "__main__":
    unittest.main()
