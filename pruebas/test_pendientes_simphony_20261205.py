# -*- coding: utf-8 -*-
"""05/12/2026 (CLAUDE.md §12.6): Pendientes también lee fiscalDB y las carpetas NoAuthorized* de Simphony.
Solo TF_ESTADO 1/-1 con el requerimiento completo se reenvía en el mismo OK (por TF_NUM); el resto a revisar. Sin BD."""
import os
import sys
import types
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pendientes as P  # noqa: E402
import reprocesador_simphony as RS  # noqa: E402

AHORA = datetime(2026, 12, 5, 10, 0, 0)
REQ = "<Requerimiento><Pais>57</Pais><NumeroDocumento>FE100007</NumeroDocumento>%s</Requerimiento>" % ("<x/>" * 150)


def fila(tf, estado, trama=REQ, ec="", msg="", cheque="4402", numero="FE100007", reproc=0):
    return dict(tf_num=tf, cheque=cheque, estado=estado, numero=numero, estado_comprobante=ec, mensaje=msg, trama=trama,
                payload="<p/>", id_respuesta="", clave="", fecha_respuesta="2026-12-05 08:00:00", establecimiento="",
                punto="", tipo="", reprocesos=reproc, rechazo="", otras=[], como="")


def decidido(f, pais="col"):
    return f, RS.decidir(f, pais)


class DeFiscalDB(unittest.TestCase):
    def test_estado_1_completo_se_reenvia_por_tf_num(self):
        out = P.de_fiscaldb([decidido(fila(10, 1))], "CO")
        self.assertEqual(len(out), 1)
        p = out[0]
        self.assertEqual((p["accion"], p["causa"], p["tf_num"], p["bill"]), (P.A_SIMPHONY, "simphony_reenviar", 10, "4402"))
        self.assertEqual(p["riesgos"], ["produccion"])
        self.assertIn(P.A_SIMPHONY, P.AUTOMATICAS)

    def test_estado_6_queda_para_revisar(self):
        p = P.de_fiscaldb([decidido(fila(11, 6))], "CO")[0]
        self.assertEqual((p["accion"], p["causa"]), (P.A_REVISAR, "simphony_ingresado"))
        self.assertEqual(p["riesgos"], [])

    def test_sin_trama_queda_para_revisar(self):
        p = P.de_fiscaldb([decidido(fila(12, 1, trama="<Requerimiento/>", numero=""))], "CO")[0]
        self.assertEqual(p["accion"], P.A_REVISAR)

    def test_bucle_no_se_reenvia(self):
        p = P.de_fiscaldb([decidido(fila(13, -1, reproc=25))], "CO")[0]
        self.assertEqual((p["accion"], p["causa"]), (P.A_REVISAR, "simphony_bucle"))

    def test_en_proceso_viejo_a_revisar(self):
        p = P.de_fiscaldb([decidido(fila(14, 0, ec="En proceso del Autorizador"))], "CO")[0]
        self.assertEqual((p["accion"], p["causa"]), (P.A_REVISAR, "simphony_en_proceso"))

    def test_cr_rechazado_va_a_reemision(self):
        req = REQ.replace("<Pais>57</Pais>", "<Pais>506</Pais>")
        f = fila(15, 0, trama=req, ec="Rechazado")
        f["pais"] = "CR"
        p = P.de_fiscaldb([(f, RS.decidir(f, "cr"))], "CR")[0]
        self.assertEqual(p["accion"], P.A_CR)

    def test_autorizado_no_sale(self):
        self.assertEqual(P.de_fiscaldb([decidido(fila(16, 0, ec="Autorizado"))], "CO"), [])

    def test_agrupar_y_riesgo(self):
        pend = P.de_fiscaldb([decidido(fila(20, 1)), decidido(fila(21, 1, cheque="4403")), decidido(fila(22, 6))], "CO")
        g = P.agrupar(pend)
        self.assertEqual(g[0]["accion"], P.A_SIMPHONY)
        self.assertEqual(g[0]["cantidad"], 2)
        auto, lineas = P.resumen_riesgo(pend)
        self.assertEqual(len(auto), 2)
        self.assertTrue(any("TF_NUM" in l and "no gasta secuencial" in l for l in lineas))


class Carpetas(unittest.TestCase):
    def doc(self, archivo, factura="", cheque="", fecha="2026-12-05 08:00", carpeta=r"C:\x\NoAuthorizedPayloads"):
        return dict(archivo=archivo, ruta=carpeta + "\\" + archivo, carpeta=carpeta, factura=factura, cheque=cheque,
                    fecha_archivo=fecha)

    def test_no_en_fiscaldb_sale_para_revisar(self):
        out = P.de_carpetas_simphony([self.doc("a.xml", "FE9", "77")], lambda v: None, ahora=AHORA)
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["accion"], out[0]["causa"], out[0]["numero"]), (P.A_REVISAR, "simphony_carpeta", "FE9"))
        self.assertIn("no está en fiscalDB", out[0]["mensaje"])

    def test_autorizado_en_fiscaldb_no_sale(self):
        out = P.de_carpetas_simphony([self.doc("a.xml", "FE9")], lambda v: fila(1, 0, ec="Autorizado"), ahora=AHORA)
        self.assertEqual(out, [])

    def test_ya_listado_por_fiscaldb_no_se_repite(self):
        out = P.de_carpetas_simphony([self.doc("a.xml", "FE9")], lambda v: fila(30, 1), ya=[30], ahora=AHORA)
        self.assertEqual(out, [])

    def test_viejo_no_sale(self):
        out = P.de_carpetas_simphony([self.doc("a.xml", "FE9", fecha="2026-11-01 08:00")], lambda v: None, dias=7,
                                     ahora=AHORA)
        self.assertEqual(out, [])

    def test_payload_y_requerimiento_juntos(self):
        docs = [self.doc("p.xml", "FE9", "77"),
                self.doc("r.xml", "FE9", "77", carpeta=r"C:\x\NoAuthorizedRequerimientosSAT")]
        out = P.de_carpetas_simphony(docs, lambda v: None, ahora=AHORA)
        self.assertEqual(len(out), 1)
        self.assertIn("NoAuthorizedPayloads", out[0]["mensaje"])
        self.assertIn("NoAuthorizedRequerimientosSAT", out[0]["mensaje"])


class Aplicar(unittest.TestCase):
    def setUp(self):
        self.p = P.de_fiscaldb([decidido(fila(10, 1)), decidido(fila(11, 1, cheque="4403"))], "CO")
        self.ctx = dict(cn=object(), base="http://localhost:8098/", pais="57")

    def correr(self, filas, http=200):
        rs = types.SimpleNamespace(leer_filas=mock.Mock(side_effect=lambda cn, v: filas[v]),
                                   decidir=RS.decidir,
                                   reenviar_pendientes=mock.Mock(return_value={"http": http, "texto": "ok"}))
        with mock.patch.dict(sys.modules, {"reprocesador_simphony": rs}), mock.patch.object(P, "SS", None):
            res = P.aplicar(None, None, self.p, None, log=lambda s: None, simphony=self.ctx)
        return res, rs

    def test_reenvia_uno_por_uno_por_tf_num(self):
        res, rs = self.correr({"TF:10": fila(10, 1), "TF:11": fila(11, 1)})
        self.assertEqual([c.args[1] for c in rs.reenviar_pendientes.call_args_list], [[10], [11]])
        self.assertTrue(all(r.startswith("HTTP 200") for r in res.values()))

    def test_si_cambio_no_lo_envia(self):
        res, rs = self.correr({"TF:10": fila(10, 0, ec="Autorizado"), "TF:11": fila(11, 1)})
        self.assertEqual([c.args[1] for c in rs.reenviar_pendientes.call_args_list], [[11]])
        self.assertTrue(res[P._llave(self.p[0])].startswith("NO ENVIADO: cambió"))

    def test_se_detiene_ante_un_error(self):
        res, rs = self.correr({"TF:10": fila(10, 1), "TF:11": fila(11, 1)}, http=500)
        self.assertEqual(rs.reenviar_pendientes.call_count, 1)
        self.assertTrue(res[P._llave(self.p[1])].startswith("NO ENVIADO: se detuvo"))

    def test_sin_conexion_no_envia(self):
        with mock.patch.object(P, "SS", None):
            res = P.aplicar(None, None, self.p, None, log=lambda s: None, simphony=None)
        self.assertTrue(all(r.startswith("NO ENVIADO") for r in res.values()))

    def test_candado(self):
        ss = types.SimpleNamespace(exigir_escritura=mock.Mock(side_effect=RuntimeError("candado")))
        with mock.patch.object(P, "SS", ss):
            with self.assertRaises(RuntimeError):
                P.aplicar(None, None, self.p, None, log=lambda s: None, simphony=self.ctx)


class Verificar(unittest.TestCase):
    def test_quedo_y_sigue_con_error(self):
        p = P.de_fiscaldb([decidido(fila(10, 1)), decidido(fila(11, 1, cheque="4403"))], "CO")
        res = {P._llave(p[0]): "HTTP 200 · reenviado", P._llave(p[1]): "HTTP 200 · reenviado"}
        filas = {"TF:10": fila(10, 0, ec="Autorizado"), "TF:11": fila(11, 1, msg="la DIAN no responde")}
        rs = types.SimpleNamespace(leer_filas=lambda cn, v: filas[v])
        with mock.patch.dict(sys.modules, {"reprocesador_simphony": rs}):
            ok, mal, espera = P.verificar_reenvios(None, p, res, log=lambda s: None, simphony={"cn": object()})
        self.assertEqual((ok, mal, espera), (1, 1, 0))
        self.assertIn(P.MARCA_OK, res[P._llave(p[0])])
        self.assertIn("la DIAN no responde", res[P._llave(p[1])])


class Deteccion(unittest.TestCase):
    def test_sin_appsettings_no_aplica(self):
        self.assertIsNone(P.contexto_simphony("C:/no/existe/appsettings.json"))
        self.assertEqual(P.detectar_simphony_bd(None, log=lambda s: None) if not os.path.isfile(RS.RUTA_APPSETTINGS)
                         else ([], None), ([], None))

    def test_detectar_con_bd_falsa(self):
        filas = {"TF:10": fila(10, 1), "TF:11": fila(11, 6, cheque="4403")}
        probs = [dict(tf_num=10, cheque="4402", numero="FE100007", estado=1, estado_comprobante=""),
                 dict(tf_num=11, cheque="4403", numero="FE100007", estado=6, estado_comprobante="")]
        ctx = dict(cfg={"conn": {}}, base="http://localhost:8098/", cn=object())
        with mock.patch.object(RS, "pais_de_bd", return_value=57), \
                mock.patch.object(RS, "problemas_fiscaldb", return_value=probs), \
                mock.patch.object(RS, "leer_filas", side_effect=lambda cn, v: filas.get(v)), \
                mock.patch.object(RS, "rutas_pendientes", return_value=[]):
            pend, c = P.detectar_simphony_bd(ctx, 7, log=lambda s: None)
        self.assertEqual([p["accion"] for p in pend], [P.A_SIMPHONY, P.A_REVISAR])
        self.assertEqual(c["pais_iso"], "CO")


if __name__ == "__main__":
    unittest.main()
