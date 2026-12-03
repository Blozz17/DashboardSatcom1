# -*- coding: utf-8 -*-
"""02/12/2026 (noche, 2.ª tanda): firma por vencer e Informe del día en HTML (sin BD real). Archivo nuevo: no cambia test_noche."""
import csv
import io
import types
import unittest
from datetime import datetime, timedelta
from unittest import mock

import _base  # noqa: F401
import cierre as CI
import pendientes as P


def _p(tipo="POR REPROCESAR", msg="Execution Timeout Expired", pais="EC", **k):
    base = dict(numero="001-001-000000010", id="1", bill="5501", hotel="HQ", fecha="2026-12-01 10:00:00")
    base.update(k)
    return P.pendiente("bd", tipo, msg, "2", pais, **base)



class Firma(unittest.TestCase):
    def test_avisos(self):
        from datetime import date
        f = [dict(emisor="1", vence="2026-11-30"), dict(emisor="2", vence=datetime(2026, 12, 20, 0, 0)),
             dict(emisor="3", vence=date(2027, 6, 1)), dict(emisor="4", vence=None)]
        av = P.avisos_firma(f, hoy=date(2026, 12, 2))
        self.assertEqual([a[0] for a in av], ["VENCIDA", "POR VENCER", "OK"])
        self.assertIn("en 18 días", av[1][2])

    def test_leer_firmas_no_adivina(self):
        llamadas = []
        rp = types.SimpleNamespace(consultar=lambda c, b, q, p=(): (llamadas.append(q), ([], [("fe_id_firma",)]))[1])
        with mock.patch.object(P, "_rp", return_value=rp):
            self.assertEqual(P.leer_firmas(None), [])
        self.assertEqual(len(llamadas), 1)                    # sin las columnas no se consulta la tabla

    def test_leer_firmas_solo_fecha(self):
        respuestas = [([], [("fe_id_emisor",), ("fe_fecha_expiracion",), ("fe_clave",)]), ([], [(7, "2027-01-01")])]
        consultas = []
        rp = types.SimpleNamespace(consultar=lambda c, b, q, p=(): (consultas.append(q), respuestas.pop(0))[1])
        with mock.patch.object(P, "_rp", return_value=rp):
            self.assertEqual(P.leer_firmas(None), [dict(emisor="7", vence="2027-01-01")])
        self.assertNotIn("fe_clave", consultas[1])
        self.assertNotIn("fe_firma_binaria", consultas[1])


class InformeDia(unittest.TestCase):
    def test_html(self):
        ps = [_p(), _p(msg="identificación inválida", id="2", bill="5502"),
              P.pendiente("bd", "POR VENCER", "firma electrónica vence el 20/12/2026", "", "", serie="firma del emisor 7"),
              _p(msg="<script>alert(1)</script>", id="3", bill="5503", numero="001-001-000000099")]
        h = P.informe_html(ps, {P._llave(ps[0]): "HTTP 200 · enviado"}, "Hotel <Q>", 7, {"folios": 9})
        self.assertTrue(h.startswith("<!DOCTYPE html>"))
        self.assertIn("Hotel &lt;Q&gt;", h)
        self.assertNotIn("<script>alert", h)                 # todo escapado
        self.assertIn("firma del emisor 7", h)
        self.assertIn("HTTP 200", h)
        self.assertIn("9 folio(s) revisados", h)

    def test_vacio(self):
        self.assertIn("Todo al día", P.informe_html([]))

    def test_guardar_escribe_html(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            P.guardar_informe([_p()], None, d)
            self.assertTrue(os.path.isfile(os.path.join(d, "informe.html")))


if __name__ == "__main__":
    unittest.main()
