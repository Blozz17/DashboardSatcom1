# -*- coding: utf-8 -*-
"""seguimiento.py 1.0 + informe_dia 1.1 (02/12/2026): nuevos, resueltos, fuera de rango, misma corrida dos veces."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

import _base  # noqa: F401
import seguimiento as S
import informe_dia as ID


def p(n, fecha="2026-12-01 10:00:00", tipo="ERROR", **k):
    d = dict(origen="flip", id=str(n), id_externo="F%d" % n, numero="001-001-%09d" % n, bill=str(5000 + n),
             tipo=tipo, fecha=fecha, accion="mismo", causa="conexion", titulo_causa="Sin conexión", mensaje="secreto %d" % n)
    d.update(k)
    return d


AHORA = datetime(2026, 12, 2, 8, 0, 0)


class Seguimiento(unittest.TestCase):
    def test_primera_vez(self):
        datos = S.cargar("/no/existe.json")
        seg = S.registrar(datos, [p(1), p(2)], "c/20261202_080000", AHORA)
        self.assertTrue(seg["primera_vez"])
        self.assertEqual(seg["nuevos"], [])
        self.assertIn("primera revisión", S.texto(seg))

    def test_nuevos_resueltos_y_fuera(self):
        datos = S.cargar("/no/existe.json")
        viejo = p(3, fecha="2026-11-20 10:00:00")
        S.registrar(datos, [p(1), p(2), viejo], "c/a", AHORA - timedelta(days=4))
        seg = S.registrar(datos, [p(2), p(4)], "c/b", AHORA, dias=7)
        self.assertEqual(seg["nuevos"], [S.llave(p(4))])
        self.assertEqual([r["numero"] for r in seg["resueltos"]], [p(1)["numero"]])
        self.assertEqual([r["numero"] for r in seg["fuera_de_rango"]], [viejo["numero"]])
        self.assertEqual(seg["desde"][S.llave(p(2))], 4)
        t = S.texto(seg)
        self.assertIn("1 nuevo(s), 1 resuelto(s)", t)
        self.assertIn("1 salieron del rango", t)
        self.assertIn("llevan 3 días", t)

    def test_misma_corrida_dos_veces(self):
        datos = S.cargar("/no/existe.json")
        S.registrar(datos, [p(1)], "c/a", AHORA - timedelta(days=1))
        s1 = S.registrar(datos, [p(1), p(2)], "c/b", AHORA)
        s2 = S.registrar(datos, [p(1), p(2)], "c/b", AHORA + timedelta(minutes=5))   # «Informe del día» otra vez
        self.assertEqual(s1["nuevos"], s2["nuevos"])
        self.assertEqual(len(datos["corridas"]), 2)

    def test_no_guarda_mensaje_y_olvida(self):
        datos = S.cargar("/no/existe.json")
        S.registrar(datos, [p(1)], "c/a", AHORA - timedelta(days=60))
        S.registrar(datos, [p(2)], "c/b", AHORA)
        self.assertNotIn("secreto", json.dumps(datos))
        self.assertNotIn(S.llave(p(1)), datos["vistos"])

    def test_seguir_en_disco_y_archivo_danado(self):
        with tempfile.TemporaryDirectory() as d:
            c1 = os.path.join(d, "pendientes", "20261201_080000")
            c2 = os.path.join(d, "pendientes", "20261202_080000")
            os.makedirs(c1)
            r = S.ruta(c1, "Hotel Quito")
            self.assertTrue(r.endswith(os.path.join("pendientes", "seguimiento_hotel_quito.json")))
            with open(r, "w", encoding="utf-8") as f:
                f.write("{dañado")
            S.seguir([p(1)], c1, "Hotel Quito", ahora=AHORA - timedelta(days=1))
            seg = S.seguir([p(2)], c2, "Hotel Quito", ahora=AHORA)
            self.assertEqual(len(seg["resueltos"]), 1)
            self.assertFalse(os.path.exists(r + ".tmp"))

    def test_por_vencer_no_sale_del_rango(self):
        datos = S.cargar("/no/existe.json")
        v = p(9, fecha="", tipo="POR VENCER", serie="001-001")
        S.registrar(datos, [v], "c/a", AHORA - timedelta(days=1))
        seg = S.registrar(datos, [], "c/b", AHORA)
        self.assertEqual(len(seg["resueltos"]), 1)


class InformeConSeguimiento(unittest.TestCase):
    def test_html(self):
        datos = S.cargar("/no/existe.json")
        S.registrar(datos, [p(1), p(2)], "c/a", AHORA - timedelta(days=5))
        pend = [p(2), p(4)]
        seg = S.registrar(datos, pend, "c/b", AHORA)
        grupos = [{"titulo": "Sin conexión", "accion": "mismo", "pais": "EC", "cantidad": 2, "explicacion": "x",
                   "items": pend}]
        h = ID.armar(pend, grupos, {}, {}, seg=seg)
        self.assertIn("nuevos desde la última revisión", h)
        self.assertIn("<span class='nuevo'>nuevo</span>", h)
        self.assertIn("<span class='viejo'>5 días</span>", h)
        self.assertIn("Ya no aparecen", h)
        self.assertIn(p(1)["numero"], h)
        self.assertIn("<th>Desde</th>", h)

    def test_html_sin_seguimiento(self):
        h = ID.armar([], [], {}, {})
        self.assertNotIn("nuevos desde", h)
        self.assertIn("Todo al día", h)


if __name__ == "__main__":
    unittest.main()
