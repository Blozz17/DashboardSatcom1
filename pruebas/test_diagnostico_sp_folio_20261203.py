# -*- coding: utf-8 -*-
"""Diagnóstico de SP 1.2 (HRSJ 03/12/2026): buscar por folio/BillNo, folio en cero (grossamount 0) e id_apiclient
repetido entre fechas (los SP fallan con «La subconsulta ha devuelto más de un valor»)."""
import datetime
import unittest

import _base  # noqa: F401
import diagnostico_sp as D

F1 = datetime.datetime(2025, 4, 11, 11, 48, 17)
F2 = datetime.datetime(2026, 11, 21, 11, 48, 17)
COLS = [x.strip() for x in "id, id_apiclient, id_emisor, numero_comprobante, id_externo, fecha_in, estado, detalle_proceso".split(",")]


def consultor(cabeceras=(), totales=(), log=()):
    llamadas = []

    def consultar(sql, p=()):
        llamadas.append(sql)
        if "flip_folioheaderinfo" in sql and "foliono AS" in sql:
            return ["id_sat", "fecha_sat"], [(i, f) for i, f, folio in cabeceras if str(folio) == p[0]]
        if "flip_folioheaderinfo" in sql:
            return ["fecha_sat", "foliono"], [(f, folio) for i, f, folio in cabeceras if i == p[0]]
        if "flip_totalinfo" in sql:
            return ["grossamount"], [(t,) for i, t in totales if i == p[0]]
        if "log_tramas_flip" in sql and "id_apiclient = ? AND" in sql:
            return COLS, [r for r in log if r[1] == p[0] and abs((r[5] - p[1]).total_seconds()) <= 120]
        return COLS, []
    return consultar, llamadas


class Folio(unittest.TestCase):
    def test_busca_por_folio_con_la_fecha(self):
        log = [(1, 81742497, 8, "001-01", "x", F1, None, ""), (2, 81742497, 8, None, "y", F2, 3, "subconsulta")]
        q, llamadas = consultor(cabeceras=[(81742497, F1, 3001), (81742497, F2, 4002)], log=log)
        casos = D.buscar_caso(None, "4002", consultar=q)
        self.assertEqual([c["id"] for c in casos], [2])                 # el del folio 4002, no el otro de 2025
        self.assertEqual(casos[0]["_como"], "folio")
        self.assertTrue(all(s.lstrip().upper().startswith("SELECT") for s in llamadas))

    def test_repetido_y_cero(self):
        q, _ = consultor(cabeceras=[(81742497, F1, 3001), (81742497, F2, 4002)], totales=[(81742497, 0)])
        r = D.revisar_folio(None, {"id_apiclient": 81742497, "fecha_in": F2}, consultar=q)
        self.assertEqual((r["repetido"], r["cero"]), (2, True))
        self.assertIn("Opera", " ".join(r["avisos"]))
        self.assertIn("no reprocesar", " ".join(r["avisos"]))

    def test_normal_sin_avisos(self):
        q, _ = consultor(cabeceras=[(5, F1, 3001)], totales=[(5, 150000.0)])
        self.assertEqual(D.revisar_folio(None, {"id_apiclient": 5, "fecha_in": F1}, consultar=q),
                         {"cero": False, "repetido": 0, "avisos": []})

    def test_diagnosticar_lleva_los_avisos(self):
        api = {"peso_bases": lambda c: [], "buscar_caso": lambda c, v: [{"id": 1, "id_apiclient": 7, "id_emisor": 8,
               "numero_comprobante": "x", "fecha_in": F1}], "fila_emisor": lambda c, i: {}, "procedimientos": lambda c: [],
               "definicion": lambda c, sp: "", "revisar_folio": lambda c, caso: {"cero": True, "repetido": 0,
                                                                                    "avisos": ["Folio en cero"]}}
        rep = D.diagnosticar(None, "x", pais="CR", api=api)
        self.assertTrue(rep["folio_cero"])
        self.assertIn("Folio en cero", rep["avisos"])


if __name__ == "__main__":
    unittest.main()
