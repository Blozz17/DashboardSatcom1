# -*- coding: utf-8 -*-
"""02/12/2026 (noche, 3.ª tanda): el seguimiento se lleva por servidor SQL (no mezcla hoteles ni guarda la clave)."""
import json
import os
import tempfile
import unittest

import _base  # noqa: F401
import pendientes as P


def _p(n):
    return P.pendiente("bd", "POR REPROCESAR", "Execution Timeout Expired ZZSECRETO", "2", "EC", numero="001-001-%09d" % n,
                       id=str(n), bill=str(5000 + n), hotel="HQ", fecha="2026-12-01 10:00:00")


class SeguimientoPorServidor(unittest.TestCase):
    def test_servidor(self):
        self.assertEqual(P._servidor({"servidor": "10.0.0.5\\SQL", "clave": "x"}), "10.0.0.5\\SQL")
        self.assertEqual(P._servidor(None), "")
        self.assertEqual(P._servidor("raro"), "")

    def test_no_mezcla_servidores_ni_guarda_clave(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = os.path.join(d, "pendientes")
            c1, c2, c3 = (os.path.join(raiz, x) for x in ("20261201_080000", "20261202_080000", "20261202_090000"))
            P.guardar_informe([_p(1), _p(2)], None, c1, "Hotel A", fuente="srvA")
            P.guardar_informe([_p(7)], None, c2, "Hotel B", fuente="srvB")       # otro hotel en medio
            P.guardar_informe([_p(2)], None, c3, "Hotel A", fuente="srvA")
            with open(os.path.join(c3, "informe.html"), encoding="utf-8") as f:
                h = f.read()
            self.assertIn("1 resuelto(s)", h)                    # el _p(1) de srvA, no lo de srvB
            self.assertIn("0 nuevo(s)", h)
            archivos = sorted(x for x in os.listdir(raiz) if x.startswith("seguimiento_"))
            self.assertEqual(archivos, ["seguimiento_srva.json", "seguimiento_srvb.json"])
            for a in archivos:
                with open(os.path.join(raiz, a), encoding="utf-8") as f:
                    self.assertNotIn("ZZSECRETO", json.dumps(json.load(f)))   # nunca el mensaje


class ParaHoy(unittest.TestCase):
    def test_orden_y_textos(self):
        import informe_dia as ID
        from collections import Counter
        venc = [P.pendiente("bd", "POR VENCER", "rango AGOTADO (fin 10, siguiente 11)", "", "", serie="FE 001"),
                P.pendiente("bd", "POR VENCER", "firma electrónica vence el 20/12/2026 (en 18 días)", "", "", serie="firma 7")]
        docs = [_p(1), _p(2)]
        c = Counter(["mismo", "mismo", "opera", "revisar", "reemision_cr"])
        pasos = ID.para_hoy(docs * 3, venc, c, {"desde": {"a": 5, "b": 1}, "primera_vez": False})
        self.assertTrue(pasos[0].startswith("<b>Ya dejó de facturar:</b> FE 001"))
        self.assertIn("1 aviso(s)", pasos[1])
        self.assertIn("1 documento(s) llevan 3 días", pasos[2])
        self.assertIn("para 2 documento(s)", pasos[3])
        self.assertIn("Costa Rica", pasos[4])
        self.assertIn("Del hotel:</b> 1", pasos[5])
        self.assertIn("A mano:</b> 2", pasos[6])

    def test_nada(self):
        import informe_dia as ID
        from collections import Counter
        self.assertIn("Nada pendiente", ID.para_hoy([], [], Counter())[0])
        self.assertIn("Para hoy, en este orden", P.informe_html([_p(1)]))


class CorreoAvisos(unittest.TestCase):
    def test_solo_firma(self):
        import cierre as CI
        f = P.pendiente("bd", "POR VENCER", "firma electrónica vence el 20/12/2026 (en 18 días)", "", "", serie="firma del emisor 7")
        a, c = CI.correo([f], hotel="HQ")
        self.assertIn("aviso: firma electrónica por vencer", a)
        self.assertNotIn("resuelto", a)
        self.assertIn("FIRMA ELECTRÓNICA POR VENCER", c)
        self.assertNotIn("NUMERACIÓN POR VENCER", c)

    def test_mixto(self):
        import cierre as CI
        f = P.pendiente("bd", "POR VENCER", "firma electrónica VENCIDA el 01/12/2026", "", "", serie="firma del emisor 7")
        n = P.pendiente("bd", "POR VENCER", "quedan 40 números (~8 días al ritmo de 5 por día)", "", "", serie="FE 001")
        a, c = CI.correo([n, f], hotel="HQ")
        self.assertIn("numeración y firma", a)
        self.assertLess(c.index("NUMERACIÓN POR VENCER"), c.index("FIRMA ELECTRÓNICA"))
        self.assertIn("FE 001: quedan 40", c)


class BorradorCorreo(unittest.TestCase):
    def test_solo_si_el_hotel_debe_hacer_algo(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a"), os.path.join(d, "b")
            P.guardar_informe([_p(1)], None, a, "HQ")
            self.assertFalse(os.path.exists(os.path.join(a, "correo_cliente.txt")))
            nl = P.pendiente("bd", "NO LLEGO A FLIP", "", "", "EC", bill="5600", hotel="HQ", fecha="2026-12-01")
            P.guardar_informe([_p(1), nl], None, b, "HQ")
            with open(os.path.join(b, "correo_cliente.txt"), encoding="utf-8") as f:
                t = f.read()
            self.assertIn("LO QUE NECESITAMOS DE USTEDES", t)
            self.assertIn("5600", t)
            self.assertNotIn("ZZSECRETO", t)                   # el mensaje crudo no va al cliente
            self.assertTrue(os.path.isfile(os.path.join(b, "evidencia_cliente.csv")))


if __name__ == "__main__":
    unittest.main()
