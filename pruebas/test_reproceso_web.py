# -*- coding: utf-8 -*-
"""Reproceso web 2.2: lectura del Excel del ticket, numero completo, elegir fila, decidir y grilla paginada."""
import json
import threading
import unittest
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import _base  # noqa: F401
import reproceso_web as RW


class Ticket(unittest.TestCase):
    def test_columnas_los_tajibos(self):
        # caso real: la hoja traia "Num" (correlativo) antes de NUMERO_FACTURA y TIPO_IDENTIFICACION antes de CODIGO
        filas = [["Num", "FECHA_EMISION", "NUMERO_FACTURA", "TIPO_IDENTIFICACION", "CODIGO", "TOTAL", "COMPROBANTE"],
                 ["1717", "46343", "27349", "1", "4567890", "120.50", "002-004-010000027349"]]
        p = RW.pedidos_de_filas(filas)[0]
        self.assertEqual(p["numero"], "27349")
        self.assertEqual(p["nit"], "4567890")
        self.assertEqual(p["completo"], "002-004-010000027349")
        self.assertEqual(p["total"], 120.5)

    def test_solo_completo(self):
        p = RW.pedidos_de_filas([["COMPROBANTE"], ["002-004-010000027349"]])[0]
        self.assertEqual(p["numero"], "27349")

    def test_lista_suelta(self):
        self.assertEqual([x["numero"] for x in RW.pedidos_de_filas([["4417"], ["factura 4410"]])], ["4417", "4410"])

    def test_numeros(self):
        self.assertEqual(RW.numero_de_completo("002-004-010000027349"), "27349")
        self.assertEqual(RW.numero_de_completo("002-001-000183188"), "183188")
        self.assertTrue(RW._coincide_numero("002-004-010000027349", "27349"))
        self.assertFalse(RW._coincide_numero("002-004-010000027349", "7349"))
        self.assertTrue(RW.coincide_completo("2-4-10000027349", "002-004-010000027349"))

    def test_fechas(self):
        self.assertEqual(RW.fecha_ticket("46343").date(), datetime(2026, 11, 17).date())
        self.assertEqual(RW.fecha_ticket("17/11/2026").date(), datetime(2026, 11, 17).date())
        self.assertIsNone(RW.fecha_ticket("hola"))

    def test_elegir_por_completo(self):
        filas = [dict(numero="002-004-010000027349", estado="RECHAZADA", total="10", cliente_id="1", fecha=""),
                 dict(numero="002-005-010000027349", estado="RECHAZADA", total="10", cliente_id="1", fecha="")]
        f, motivo = RW.elegir_fila(filas, dict(numero="27349", completo="002-005-010000027349"))
        self.assertEqual(f["numero"], "002-005-010000027349", motivo)

    def test_ya_autorizado(self):
        f, motivo = RW.elegir_fila([dict(numero="1-1", estado="AUTORIZADA", total="1", cliente_id="", fecha="")], {})
        self.assertIsNone(f)
        self.assertIn("autorizado", motivo)


class DetalleEvento(unittest.TestCase):                    # 2.3: FE160001 del lab, "Consulte el detalle->"
    DET = ("[Error 1):  No fue posible generar el documento electrónico.\r\nError 2):  [No es posible leer la firma "
           "electronica.] - [null] - [SCOL -HORA S.A.S-CO] - [C:\\mySatcom\\Temp\\Firmas\\9015185272_0_.p12]\r\n\r\n]\r\n")

    def test_toma_el_detalle(self):
        m = RW.mensaje_evento("Consulte el detalle->", self.DET)
        self.assertIn("No es posible leer la firma", m)
        self.assertNotIn("\r", m)

    def test_aviso_sin_detalle_queda_vacio(self):
        self.assertEqual(RW.mensaje_evento("Consulte el detalle->", ""), "")
        self.assertEqual(RW.mensaje_evento("Aceptado", None), "Aceptado")

    def test_primero_el_que_tiene_texto(self):
        ev = [dict(evento="Proceso_Error", mensaje="", hora="2026-11-27 15:20:00"),
              dict(evento="Proceso_Error", mensaje=RW.mensaje_evento("x", self.DET), hora="2026-11-27 15:16:15")]
        self.assertIn("firma", RW.errores_de_eventos(ev)[0]["mensaje"])

    def test_firma_es_manual(self):
        ev = [dict(evento="Proceso_Error", mensaje=RW.mensaje_evento("x", self.DET), hora="2026-11-27 15:16:15")]
        acc, fixes, motivo = RW.decidir(RW.errores_de_eventos(ev), diag={"hallazgos": [
            dict(nivel="ERROR", fix="cufe")], "pais": "CO"})
        self.assertEqual((acc, fixes), ("manual", []))
        self.assertIn("certificado", motivo)


class Recibido(unittest.TestCase):                         # 2.2: en el lab reenvió un RecibidoAut y cambió el CUFE
    def test_no_reenvia_recibido(self):
        filas = [dict(numero="001-FE-01-FE150001", estado="RecibidoAut", total=None, cliente_id="", fecha="")]
        fila, motivo = RW.elegir_fila(filas, {"numero": "150001"})
        self.assertIsNone(fila)
        self.assertIn("CUFE", motivo)

    def test_rechazado_si(self):
        filas = [dict(numero="1-7001", estado="Rechazado", total=None, cliente_id="", fecha=""),
                 dict(numero="1-7002", estado="RecibidoAut", total=None, cliente_id="", fecha=""),
                 dict(numero="1-7003", estado="Autorizado", total=None, cliente_id="", fecha="")]
        self.assertEqual([p["completo"] for p in RW.pedidos_de_web(filas)], ["1-7001"])

    def test_hora_net(self):
        self.assertEqual(RW.hora_web("texto"), "texto")
        self.assertTrue(RW.hora_web("/Date(1764260000000)/").startswith("2025-") or
                        RW.hora_web("/Date(1764260000000)/").startswith("2025"))


class Decidir(unittest.TestCase):
    def d(self, msg):
        return RW.decidir([{"mensaje": msg}])

    def test_no_reenvia(self):
        for msg in ("CLAVE ACCESO EN PROCESAMIENTO (70)", "Regla: 90, Rechazo: Documento procesado anteriormente"):
            self.assertEqual(self.d(msg)[0], "manual", msg)

    def test_corrige(self):
        self.assertEqual(self.d("Regla: FAD06, CUFE")[:2], ("corregir", ["cufe"]))
        self.assertEqual(self.d("1013 MONTO TOTAL ES ERRONEO")[:2], ("corregir", ["bo_descuento"]))

    def test_reprocesa(self):
        self.assertEqual(self.d("timed out")[0], "reprocesar")
        self.assertEqual(RW.decidir([])[0], "reprocesar")


N = 4500
FILAS = [dict(GetIdComprobante=str(100000 + i), NumComprobante="1-%d" % i, GetInfo="Estado: RECHAZADA",
              TotalComprobante=10.0 + i, IdentificacionCliente="77777", FechaEmision="2026-11-%02d" % (1 + i % 25))
         for i in range(1, N + 1)]


class _Web(BaseHTTPRequestHandler):
    pedidos = {"grilla": 0}

    def log_message(self, *a):
        pass

    def _ok(self, cuerpo, tipo="text/html"):
        b = cuerpo.encode()
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if "DetalleReporte" in self.path:                 # 2.2: los nombres de los eventos van en la columna Evento
            return self._ok('var cols = columns:[{field:"Evento",values:[{"value":17,"text":"AutTrib_Respuesta"},'
                            '{"value":23,"text":"Validacion_Error"},{"value":5,"text":"Recepcion"}]}];')
        self._ok('<form><input type="hidden" name="__tok" value="x"></form><input name="FiltrosComprobante.Pais" value="Bolivia">')

    def do_POST(self):
        cuerpo = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if "ObtenerComrpobantes" in self.path:
            return self._ok(json.dumps({"estado": True}), "application/json")
        if "ConsultarEstadoComprobante" in self.path:     # 2.2: GridEventos (como en mySatcom 6.5.3)
            return self._ok(json.dumps({"Data": [
                {"Hora": "/Date(1764260000000)/", "Evento": 5, "Mensaje": "Recibido"},
                {"Hora": "/Date(1764260100000)/", "Evento": 17, "Mensaje": "RECHAZADA1013: EL CALCULO DEL MONTO TOTAL ES ERRONEO"},
                {"Hora": "/Date(1764260050000)/", "Evento": 23, "Mensaje": "Error de validacion: viejo"}]}), "application/json")
        if "FiltrarComrpobantes" in self.path:
            _Web.pedidos["grilla"] += 1
            q = urllib.parse.parse_qs(cuerpo)
            p, t = int(q["page"][0]), int(q["pageSize"][0])
            return self._ok(json.dumps({"Data": FILAS[(p - 1) * t:p * t], "Total": N}), "application/json")
        self._ok("<html>ok</html>")


class Grilla(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Web)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        receta, _ = RW.receta_para("http://127.0.0.1:%d" % cls.srv.server_port, recetas={})
        cls.cli = RW.ClienteWeb(receta)
        cls.cli.ingresar("u", "c", emisor="1", pais="")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_pagina_y_cache(self):
        d, h = datetime(2026, 9, 28), datetime(2026, 11, 27)
        _Web.pedidos["grilla"] = 0
        r = self.cli.buscar("4417", d, h, fresco=True)           # esta en la pagina 3
        self.assertEqual(r[0]["numero"], "1-4417")
        self.assertEqual(_Web.pedidos["grilla"], 3)
        self.cli.buscar("4410", d, h)                             # mismo rango: cache
        self.assertEqual(_Web.pedidos["grilla"], 3)

    def test_eventos_con_codigo(self):                     # 2.2: antes salían 0 eventos (bug del lab)
        ev = self.cli.eventos("123")
        self.assertEqual([e["evento"] for e in ev], ["Recepcion", "AutTrib_Respuesta", "Validacion_Error"])
        err = RW.errores_de_eventos(ev)
        self.assertIn("1013", err[0]["mensaje"])            # el más reciente primero (hora /Date()/)
        self.assertRegex(ev[0]["hora"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")

    def test_sin_ticket(self):                             # 2.2: toma de la web los no autorizados
        peds = RW.pedidos_de_web(self.cli.todas(datetime(2026, 9, 28), datetime(2026, 11, 27)))
        self.assertTrue(peds)
        self.assertTrue(all(p["origen"] == "web" and p["completo"] for p in peds))

    def test_explica_ausencia(self):
        res = RW.procesar_pedido(self.cli, {"numero": "9999"}, _base.temporal(), datetime(2026, 9, 28), datetime(2026, 11, 27),
                                 log=lambda m: None)
        self.assertIn("4500", res["resultado"])


if __name__ == "__main__":
    unittest.main()
