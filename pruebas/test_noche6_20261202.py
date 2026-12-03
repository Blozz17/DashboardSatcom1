# -*- coding: utf-8 -*-
"""02/12/2026 (noche, 6.ª tanda): el inicio del dashboard dice cómo quedó la última revisión y desofusca lo pegado."""
import base64
import gzip
import json
import os
import struct
import tempfile
import unittest
from datetime import datetime

import _base  # noqa: F401
import pendientes as P
import resumen_hoy as RH


def _p(n, tipo="POR REPROCESAR", causa="Execution Timeout Expired", serie=""):
    return P.pendiente("bd", tipo, causa, "2", "EC", numero="001-001-%09d" % n, id=str(n), bill=str(5000 + n),
                       hotel="HQ", fecha="2026-12-01 10:00:00", serie=serie)


def _trama(js):
    gz = gzip.compress(json.dumps(js).encode("utf-8"))
    return base64.b64encode(struct.pack("<i", len(gz)) + gz).decode()


RX = {"DocumentInfo": {"HotelCode": "HQ", "BillNo": "4402", "CountryCode": "EC"},
      "FolioInfo": {"FolioHeaderInfo": {"FolioNo": "77", "BillNo": "4402"}}, "Postings": [{"Amt": 10.5}] * 30}


class ResumenDeLaRevision(unittest.TestCase):
    def test_sin_revisiones(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(RH.resumen([d, "", os.path.join(d, "no_existe")]), {})
            self.assertEqual(RH.linea_tarjeta({}), "")
            self.assertEqual(RH.aviso_urgente({}), "")

    def test_dos_revisiones(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = os.path.join(d, "pendientes")
            P.guardar_informe([_p(1), _p(2)], None, os.path.join(raiz, "20261201_080000"), "HQ", fuente="srvA")
            agotado = _p(9, "POR VENCER", "rango AGOTADO (fin 10, siguiente 11)", "FE 001")
            P.guardar_informe([_p(2), _p(3), agotado], None, os.path.join(raiz, "20261202_080000"), "HQ", fuente="srvA")
            r = RH.resumen([d], ahora=datetime(2026, 12, 2, 9, 0))
            self.assertTrue(r["informe"].endswith(os.path.join("20261202_080000", "informe.html")))
            self.assertTrue(r["hoy"])
            self.assertEqual((r["total"], r["nuevos"], r["avisos"]), (3, 2, 1))
            self.assertEqual(len(r["urgentes"]), 1)
            l = RH.linea_tarjeta(r, ahora=datetime(2026, 12, 2, 9, 0))
            self.assertEqual(l, "3 pendientes · 1 urgente · 2 nuevos · hoy 08:00")
            self.assertIn("FE 001: rango AGOTADO", RH.aviso_urgente(r))
            r2 = RH.resumen([d], ahora=datetime(2026, 12, 3, 9, 0))
            self.assertFalse(r2["hoy"])
            self.assertTrue(RH.linea_tarjeta(r2, ahora=datetime(2026, 12, 3, 9, 0)).endswith("ayer 08:00"))

    def test_carpetas_raras_y_seguimiento_danado(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = os.path.join(d, "pendientes")
            P.guardar_informe([], None, os.path.join(raiz, "20261202_080000"), "HQ", fuente="srvA")
            os.makedirs(os.path.join(raiz, "basura"))
            os.makedirs(os.path.join(raiz, "20261203_080000"))          # sin informe.html: no cuenta
            with open(os.path.join(raiz, "seguimiento_otro.json"), "w") as f:
                f.write("{dañado")
            r = RH.resumen([d, d], ahora=datetime(2026, 12, 2, 9, 0))
            self.assertIn("20261202_080000", r["informe"])
            self.assertEqual(r["total"], 0)
            self.assertTrue(RH.linea_tarjeta(r, ahora=datetime(2026, 12, 2, 9, 0)).startswith("Nada pendiente"))

    def test_el_seguimiento_es_el_de_esa_revision(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = os.path.join(d, "pendientes")
            P.guardar_informe([_p(1)], None, os.path.join(raiz, "20261202_080000"), "A", fuente="srvA")
            P.guardar_informe([_p(1), _p(2), _p(3)], None, os.path.join(raiz, "20261202_070000"), "B", fuente="srvB")
            r = RH.resumen([d], ahora=datetime(2026, 12, 2, 9, 0))
            self.assertEqual(r["total"], 1)                                # el de srvA (la carpeta más nueva)

    def test_urgente(self):
        self.assertTrue(RH._urgente("firma electrónica VENCIDA el 01/12/2026"))
        self.assertTrue(RH._urgente("firma electrónica vence el 05/12/2026 (en 3 días)"))
        self.assertFalse(RH._urgente("firma electrónica vence el 20/12/2026 (en 18 días)"))
        self.assertTrue(RH._urgente("quedan 12 números (~2 días al ritmo de 6 por día)"))
        self.assertFalse(RH._urgente("quedan 400 números (~80 días al ritmo de 5 por día)"))
        self.assertFalse(RH._urgente(None))


class TramaPegada(unittest.TestCase):
    def test_reconoce(self):
        t = _trama(RX)
        self.assertTrue(RH.parece_trama(t))
        self.assertTrue(RH.parece_trama("  " + t + "\r\n"))
        self.assertTrue(RH.parece_trama("id\ttrama\n15\t%s\n" % t))
        sin_largo = base64.b64encode(gzip.compress(json.dumps(RX).encode())).decode()
        self.assertTrue(RH.parece_trama(sin_largo))

    def test_no_confunde(self):
        self.assertFalse(RH.parece_trama("4402"))
        self.assertFalse(RH.parece_trama("FE160001"))
        self.assertFalse(RH.parece_trama(""))
        self.assertFalse(RH.parece_trama(None))
        xml_b64 = base64.b64encode(b"<Requerimiento>" + b"x" * 200 + b"</Requerimiento>").decode()
        self.assertFalse(RH.parece_trama(xml_b64))                       # Base64 de un XML de un log: no es trama
        self.assertFalse(RH.parece_trama("A" * 500))

    def test_desofusca_una_y_varias(self):
        with tempfile.TemporaryDirectory() as d:
            c, rutas = RH.desofuscar_pegado(_trama(RX), d)
            self.assertEqual([os.path.basename(r) for r in rutas], ["trama_4402.json"])
            self.assertTrue(c.startswith(os.path.join(d, "desofuscadas")))
            with open(rutas[0], encoding="utf-8") as f:
                self.assertEqual(json.load(f)["DocumentInfo"]["BillNo"], "4402")
            otro = dict(RX, DocumentInfo=dict(RX["DocumentInfo"], BillNo="4403"))
            c2, rutas2 = RH.desofuscar_pegado("id;trama\n1;%s\n2;%s\n" % (_trama(RX), _trama(otro)), d)
            self.assertEqual(len(rutas2), 2)

    def test_cortada(self):
        with tempfile.TemporaryDirectory() as d:
            t = _trama(RX)
            _, rutas = RH.desofuscar_pegado(t[:len(t) // 2], d)
            self.assertLessEqual(len(rutas), 1)                            # no revienta; lo que se pueda


class FakeRP:
    """log_tramas_flip de mentira: {id_externo: [(id, estado, detalle, numero), ...]}."""
    def __init__(self, filas, sin_detalle=False):
        self.filas, self.sin_detalle, self.sqls = filas, sin_detalle, []

    def consultar(self, conn, base, sql, params=()):
        self.sqls.append(sql)
        assert sql.lstrip().upper().startswith("SELECT")                 # solo lectura
        f = self.filas.get(params[0], [])
        if "COUNT(*)" in sql:
            return ["n"], [(sum(1 for x in f if str(x[1]) == "1"),)]
        if "detalle_proceso" in sql and self.sin_detalle:
            raise RuntimeError("Invalid column name 'detalle_proceso'")
        f = sorted(f, reverse=True)[:1]
        return ["id", "estado", "detalle", "numero"], [tuple(x if "detalle_proceso" in sql else (x[0], x[1], "", x[3])) for x in f]


class Quedaron(unittest.TestCase):
    def _pend(self):
        out = []
        for n in (1, 2, 3, 4):
            p = _p(n)
            p.update(id_externo="EXT%d" % n, id=str(10 + n), accion=P.A_MISMO)
            out.append(p)
        return out

    def test_veredictos(self):
        pend = self._pend()
        res = {P._llave(pend[0]): "HTTP 200 · enviado con su número 1", P._llave(pend[1]): "HTTP 200 · enviado con su número 2",
               P._llave(pend[2]): "HTTP 200 · enviado con su número 3", P._llave(pend[3]): "NO ENVIADO: se detuvo"}
        fake = FakeRP({"EXT1": [(11, 2, "x", "N1"), (20, 1, "", "N1")],
                       "EXT2": [(12, 2, "x", "N2"), (21, 3, "Clave   de acceso\nregistrada", "N2")],
                       "EXT3": [(13, 2, "x", "N3")]})
        viejo = P._rp
        P._rp = lambda: fake
        try:
            self.assertEqual(len(P.enviados(pend, res)), 3)
            self.assertEqual(P.verificar_reenvios({}, pend, res, log=lambda *_: None), (1, 1, 1))
            self.assertIn("QUEDÓ AUTORIZADO (N1)", res[P._llave(pend[0])])
            self.assertIn("SIGUE CON ERROR: Clave de acceso registrada", res[P._llave(pend[1])])
            self.assertTrue(res[P._llave(pend[2])].endswith("SIN RESPUESTA TODAVÍA"))
            self.assertEqual(res[P._llave(pend[3])], "NO ENVIADO: se detuvo")
            self.assertEqual(len(P.enviados(pend, res)), 1)                 # solo el que falta se vuelve a mirar
            fake.filas["EXT3"].append((30, 1, "", "N3"))
            self.assertEqual(P.verificar_reenvios({}, pend, res, log=lambda *_: None), (2, 1, 0))   # cuenta de todo el envío
            self.assertEqual(res[P._llave(pend[2])], "HTTP 200 · enviado con su número 3 · QUEDÓ AUTORIZADO (N3)")
        finally:
            P._rp = viejo

    def test_sin_columna_detalle_y_textos(self):
        pend = self._pend()[:1]
        res = {P._llave(pend[0]): "HTTP 200 · ok"}
        viejo = P._rp
        P._rp = lambda: FakeRP({"EXT1": [(40, 2, "boom", "N1")]}, sin_detalle=True)
        try:
            self.assertEqual(P.verificar_reenvios({}, pend, res, log=lambda *_: None), (0, 1, 0))
            self.assertIn("SIGUE CON ERROR: sin detalle", res[P._llave(pend[0])])
        finally:
            P._rp = viejo
        self.assertIn("2 siguen con error", P.texto_verificacion(1, 2, 0))
        self.assertIn("míralos en mySatcom", P.texto_verificacion(0, 0, 1, final=True))

    def test_correo_dice_autorizado(self):
        import cierre as CI
        p = self._pend()[0]
        self.assertEqual(CI.estado_final(p, {P._llave(p): "HTTP 200 · x · QUEDÓ AUTORIZADO (N1)"}), "Autorizado")
        self.assertEqual(CI.estado_final(p, {P._llave(p): "HTTP 200 · x · SIGUE CON ERROR: y"}), "En revisión por Satcom")
        self.assertEqual(CI.estado_final(p, {P._llave(p): "HTTP 200 · x"}), "Reenviado")


class UnFolio(unittest.TestCase):
    def test_filtrar(self):
        pend = [_p(183188), _p(2), P.pendiente("bd", "NO LLEGO A FLIP", "", "", "EC", bill="5600", hotel="HQ")]
        pend[1]["id_externo"] = "EXT-77"
        self.assertEqual(len(P.filtrar_folio(pend, [])), 3)
        self.assertEqual(P.filtrar_folio(pend, ["5600"]), [pend[2]])
        self.assertEqual(P.filtrar_folio(pend, ["183188"]), [pend[0]])           # por el final del número fiscal
        self.assertEqual(P.filtrar_folio(pend, ["001-001-000183188"]), [pend[0]])
        self.assertEqual(P.filtrar_folio(pend, ["ext-77"]), [pend[1]])
        self.assertEqual(P.filtrar_folio(pend, ["88"]), [])                       # muy corto: no adivina
        self.assertEqual(P.filtrar_folio(pend, ["5183188"]), [])
        self.assertEqual(len(P.filtrar_folio(pend, ["5600", "5002"])), 2)          # 5002 es el bill de _p(2)

    def test_parcial_no_cuenta_como_revision(self):
        with tempfile.TemporaryDirectory() as d:
            import satcom_sesion as SS
            viejo = os.environ.get(SS.ENV_DATOS)
            os.environ[SS.ENV_DATOS] = d
            try:
                P.guardar_informe([_p(1), _p(2)], None, os.path.join(d, "pendientes", "20261201_080000"), fuente="srvA")
                ruta = P.guardar_informe([_p(2)], None, None, fuente="srvA", parcial=True)
                self.assertTrue(os.path.basename(os.path.dirname(ruta)).startswith("folio_"))
                r = RH.resumen([d], ahora=datetime(2026, 12, 1, 9, 0))
                self.assertEqual((r["total"], os.path.basename(os.path.dirname(r["informe"]))), (2, "20261201_080000"))
                with open(os.path.join(d, "pendientes", "seguimiento_srva.json"), encoding="utf-8") as f:
                    self.assertEqual(len(json.load(f)["corridas"]), 1)
            finally:
                if viejo is None:
                    os.environ.pop(SS.ENV_DATOS, None)
                else:
                    os.environ[SS.ENV_DATOS] = viejo

    def test_argumentos(self):
        import argparse
        llamado = {}
        viejo = P.gui
        P.gui = lambda **k: llamado.update(k)
        try:
            P.main(["4402"])
            self.assertEqual(llamado, {"folios": ["4402"], "dias": 30})
            P.main(["4402", "--dias", "60"])
            self.assertEqual(llamado["dias"], 60)
            P.main([])
            self.assertEqual(llamado, {"folios": [], "dias": None})
        finally:
            P.gui = viejo


class Dashboard(unittest.TestCase):
    def test_registro(self):
        import satcom_dashboard as D
        self.assertEqual(D.VERSION, "3.10")
        m = next(x for x in D.MODULOS if x["clave"] == "desofuscador")
        self.assertEqual((m["especial"], m["script"]), ("html", "desofuscador.html"))
        with tempfile.TemporaryDirectory() as d:
            prin, _ = D.cargar_modulos(d)
            self.assertIn("desofuscador", [x["clave"] for x in D.cargar_modulos.mas])
            self.assertEqual([x["clave"] for x in prin], ["pendientes", "rx", "diagnostico", "mas"])
        self.assertIsNotNone(D.RH)


if __name__ == "__main__":
    unittest.main()
