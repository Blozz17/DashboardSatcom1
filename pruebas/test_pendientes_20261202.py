# -*- coding: utf-8 -*-
"""pendientes 1.1: detectar, agrupar por causa, regla por país y aplicar con un solo OK (sin BD real)."""
import base64
import gzip
import json
import struct
import types
import unittest
from unittest import mock

import _base  # noqa: F401
import pendientes as P


def trama(bill, hotel="H1", pais="EC", nit="1790000000001"):
    js = {"DocumentInfo": {"HotelCode": hotel, "BillNo": bill, "CountryCode": pais, "PropertyTaxNumber": nit,
                           "TerminalId": "1", "FolioType": "FE"}, "FolioInfo": {"FolioHeaderInfo": {"FolioNo": "1"}}}
    crudo = json.dumps(js).encode()
    return base64.b64encode(struct.pack("<I", len(crudo)) + gzip.compress(crudo)).decode()


class Reglas(unittest.TestCase):
    def test_clasificar(self):
        self.assertEqual(P.clasificar("Execution Timeout Expired")[0], "timeout")
        self.assertEqual(P.clasificar("El número de identificación es inválido")[0], "identificacion")
        self.assertEqual(P.clasificar("RECHAZADA: monto total erroneo")[0], "rechazo")
        self.assertTrue(P.clasificar("RECHAZADA: monto")[2])
        self.assertEqual(P.clasificar("", "3")[0], "secuencia")
        self.assertEqual(P.clasificar("")[0], "sin_mensaje")
        self.assertEqual(P.clasificar("StatusCode 99 Regla: FAD06")[:3:2], ("rechazo", True))
        self.assertEqual(P.clasificar("Regla: FAJ43b documento no valido")[0], "rechazo")
        self.assertEqual(P.clasificar("ErrorEnvio")[:3:2], ("conexion", False))
        self.assertEqual(P.clasificar("PendienteValidacionSATCOM")[0], "config")              # v1.2: Sara r4, configuración o licencia
        self.assertEqual(P.clasificar("No es posible leer la firma electronica .p12")[0], "config")

    def test_regla_por_pais(self):
        # no llegó al ente: mismo número en los 4 países
        for pais in ("EC", "CR", "CO", "BO"):
            self.assertEqual(P.regla_pais(pais, "timeout", False)[0], P.A_MISMO, pais)
        # rechazado por el ente
        self.assertEqual(P.regla_pais("CR", "rechazo", True)[0], P.A_CR)
        self.assertEqual(P.regla_pais("EC", "rechazo", True)[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("CO", "rechazo", True)[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("BO", "rechazo", True)[0], P.A_REVISAR)
        # web: CR nunca se reprocesa en la web
        self.assertEqual(P.regla_pais("CR", "rechazo", True, origen="web")[0], P.A_CR)
        self.assertEqual(P.regla_pais("BO", "rechazo", True, origen="web")[0], P.A_WEB)
        # sin número: número nuevo; ID inválido: Opera; validación y desconocidos: revisar
        self.assertEqual(P.regla_pais("EC", "timeout", False, tiene_numero=False)[0], P.A_NUEVO)
        self.assertEqual(P.regla_pais("EC", "identificacion", False)[0], P.A_PERFIL)
        self.assertEqual(P.regla_pais("EC", "validacion", False)[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("EC", "otro", False)[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("", "timeout", False)[0], P.A_REVISAR)
        # v1.1: sin número solo se envía si el error es de conexión/timeout y el país se conoce
        self.assertEqual(P.regla_pais("EC", "otro", False, tiene_numero=False)[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("CO", "validacion", False, tiene_numero=False)[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("", "timeout", False, tiene_numero=False)[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("CO", "conexion", False, tiene_numero=False)[0], P.A_NUEVO)
        # v1.1: web Colombia rechazada por la DIAN no se reprocesa igual; país desconocido tampoco
        self.assertEqual(P.regla_pais("CO", "rechazo", True, origen="web")[0], P.A_REVISAR)
        self.assertEqual(P.regla_pais("", "timeout", False, origen="web")[0], P.A_REVISAR)

    def test_pais_de(self):
        self.assertEqual([P.pais_de(x) for x in ("EC", "ECU", "Costa Rica", "col", "BOL", "", "XX")],
                         ["EC", "EC", "CR", "CO", "BO", "", ""])

    def test_riesgos_y_resumen(self):
        a = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="001-001-000000010", id="1")
        b = P.pendiente("bd", "SIN NUMERO", "timeout", "2", "CO", id="2")
        c = P.pendiente("bd", "POR REPROCESAR", "RECHAZADA", "2", "CR", numero="1", id="3")
        self.assertEqual((a["accion"], b["accion"], c["accion"]), (P.A_MISMO, P.A_NUEVO, P.A_CR))
        self.assertEqual(b["riesgos"], ["produccion", "secuencial"])
        auto, lineas = P.resumen_riesgo([a, b, c])
        self.assertEqual(len(auto), 2)
        self.assertTrue(any("AVANZA" in l for l in lineas))
        self.assertTrue(any("se detiene todo" in l for l in lineas))
        g = P.agrupar([c, a, b])
        self.assertEqual(g[0]["accion"], P.A_MISMO)               # automáticas primero
        self.assertIn("Reemisión", P.informe([a, b, c]))


class Deteccion(unittest.TestCase):
    def test_cabecera_y_huecos(self):
        c = P.cabecera(trama("105"))
        self.assertEqual((c["bill"], c["hotel"], c["pais"]), ("105", "H1", "EC"))
        h = P.huecos_bill([("H1", "100"), ("H1", "103"), ("H1", "500"), ("H2", "7"), ("H2", "8")])
        self.assertEqual(dict(h), {"H1": [101, 102]})              # el salto 103 -> 500 no cuenta
        self.assertEqual(P.fecha_vecina({("H1", "100"): "2026-12-01 10:00", ("H1", "103"): "2026-12-02 09:00"},
                                        "H1", 101), ["2026-12-01", "2026-12-02"])

    def test_de_conciliacion(self):
        import conciliador as CC
        filas = [dict(id=1, id_externo="F1", numero_comprobante="001-001-000000010", fecha_in="2026-12-01 10:00",
                      estado="2", detalle_proceso="Timeout expired", pais="EC", bill="10"),
                 dict(id=2, id_externo="F2", numero_comprobante="", fecha_in="2026-12-01 10:05", estado="2",
                      detalle_proceso="El número de identificación es inválido", pais="CO", bill="11"),
                 dict(id=3, id_externo="F3", numero_comprobante="001-001-000000012", fecha_in="2026-12-01 10:06",
                      estado="1", detalle_proceso="", pais="EC")]
        pend = P.de_conciliacion(CC.conciliar(filas), filas)
        por = {p["id_externo"]: p for p in pend}
        self.assertEqual(por["F1"]["accion"], P.A_MISMO)
        self.assertEqual(por["F1"]["id"], "1")
        self.assertEqual(por["F2"]["accion"], P.A_PERFIL)
        self.assertNotIn("F3", por)

    def test_detectar_con_api_confirma_huecos(self):
        import conciliador as CC
        filas = [dict(id=1, id_externo="F1", numero_comprobante="001-001-000000010", fecha_in="2026-12-01 10:00",
                      estado="2", detalle_proceso="Timeout", pais="EC")]
        bl = [("H1", "100", "2026-12-01 10:00", "EC", "179"), ("H1", "103", "2026-12-01 11:00", "EC", "179")]

        class Cli:
            def consultar_tramas(self, f):
                return "url", (200, json.dumps([{"request_opera": {}}]) if f["bill_no"] == 101 else "[]")
        with mock.patch.object(CC, "leer_flip", return_value=filas), \
                mock.patch.object(CC, "leer_secuenciales", return_value=([], "")), \
                mock.patch.object(P, "bills_de_bd", return_value=bl), \
                mock.patch.object(P, "cliente_api", return_value=Cli()):
            pend, ctx = P.detectar(object(), 7, {"usuario": "u", "clave": "c"}, log=lambda s: None)
        nollego = [p for p in pend if p["tipo"] == "NO LLEGO A FLIP"]
        self.assertEqual([p["bill"] for p in nollego], ["102"])     # el 101 sí está en el API
        self.assertEqual(nollego[0]["accion"], P.A_OPERA)
        self.assertEqual(ctx["huecos_bill"], 1)

    def test_huecos_sin_api_quedan_para_revisar(self):
        import conciliador as CC
        bl = [("H1", "100", "2026-12-01", "EC", "1"), ("H1", "102", "2026-12-01", "EC", "1")]
        with mock.patch.object(CC, "leer_flip", return_value=[]), \
                mock.patch.object(CC, "leer_secuenciales", return_value=([], "")), \
                mock.patch.object(P, "bills_de_bd", return_value=bl):
            pend, _ = P.detectar(object(), 7, {}, log=lambda s: None)
        self.assertEqual([(p["bill"], p["accion"]) for p in pend], [("101", P.A_REVISAR)])


class Aplicar(unittest.TestCase):
    def _rp(self, seq, api_usa=True):
        """RP falso: tabla de secuenciales en memoria y API que consume el número."""
        estado = dict(seq)
        hechos = []

        def asignar(c, b, t, info, llave, valor):
            antes = estado[llave]
            estado[llave] = valor
            return antes

        class Cli:
            def enviar(self, payload):
                hechos.append(payload)
                if api_usa:
                    estado["A"] += 1
                return 200, '{"FiscalFolioNo": "X"}'

        rp = types.SimpleNamespace(
            crear_copia_secuenciales=lambda c, b, t: "dbo.sec_BK",
            asignar_secuencial=asignar,
            leer_secuencial=lambda c, b, t, info, llave: estado[llave],
            sin_numero_fiscal=lambda cuerpo: "",
            diferencias_secuenciales=lambda c, b, t, copia, info: {"filas": [
                dict(llave=k, antes=seq[k], ahora=v) for k, v in estado.items() if v != seq[k]], "nuevas": []},
            restaurar_secuenciales=lambda c, b, t, copia, info, filas: (
                [estado.__setitem__(f["llave"], seq[f["llave"]]) for f in filas], len(filas), [])[1:])
        return rp, Cli(), estado, hechos

    def test_mismo_numero_y_devuelve_secuencial(self):
        rp, cli, estado, hechos = self._rp({"A": 50})
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="001-001-000000010", id="1")
        p.update(payload="{}", sec_llave="A", sec_num=10)
        sec = dict(conn=None, base="b", tabla="t", info={})
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "SS", None), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=""):
            res = P.aplicar(None, cli, [p], sec, log=lambda s: None)
        self.assertIn("enviado", list(res.values())[0])
        self.assertEqual(estado["A"], 50)                          # quedó como estaba
        self.assertEqual(len(hechos), 1)

    def test_api_no_usa_el_numero(self):
        rp, cli, estado, _ = self._rp({"A": 50}, api_usa=False)
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="10", id="1")
        p.update(payload="{}", sec_llave="A", sec_num=10)
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "SS", None), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=""):
            res = P.aplicar(None, cli, [p], dict(conn=None, base="b", tabla="t", info={}), log=lambda s: None)
        self.assertIn("no usó el número", list(res.values())[0])
        self.assertEqual(estado["A"], 50)

    def test_candado(self):
        ss = types.SimpleNamespace(exigir_escritura=mock.Mock(side_effect=RuntimeError("candado")))
        with mock.patch.object(P, "SS", ss):
            with self.assertRaises(RuntimeError):
                P.aplicar(None, None, [], None)

    def test_preparar_sin_fila_segura_pasa_a_revisar(self):
        rp = types.SimpleNamespace(cargar_settings=lambda: {}, decodificar=lambda t: {"raw_texto": '{"DocumentInfo": {}}'},
                                   numero_de_comprobante=lambda n: "10", info_tabla_sec=lambda c, b, t: {},
                                   sugerir_fila_sec=lambda it, js, filas, mapa: ("", "", 3))
        import conciliador as CC
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="10", id="1")
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "trama_de", return_value="x"), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=""), \
                mock.patch.object(CC, "leer_secuenciales", return_value=([{"llave": 1}, {"llave": 2}], "dbo.sec")):
            listos, sec = P.preparar_envio(object(), [p], log=lambda s: None)
        self.assertEqual(listos, [])
        self.assertEqual(p["accion"], P.A_REVISAR)
        self.assertEqual(p["riesgos"], [])

    def test_preparar_ya_emitido_no_reenvia(self):
        import conciliador as CC
        rp = types.SimpleNamespace(cargar_settings=lambda: {}, info_tabla_sec=lambda c, b, t: {})
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="10", id="1", id_externo="F1")
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "ya_emitido", return_value=True), \
                mock.patch.object(rp, "consultar", create=True, return_value=([], [[0]])), \
                mock.patch.object(CC, "leer_secuenciales", return_value=([], "")):
            listos, _ = P.preparar_envio(object(), [p], log=lambda s: None)
        self.assertEqual((listos, p["accion"]), ([], P.A_REVISAR))
        self.assertIn("No se envía", p["explicacion"])

    # ---- v1.1: casos borde de duplicado / secuencial ----
    def _preparar(self, pendientes, filas, sugerida="A", motivo=""):
        import conciliador as CC
        rp = types.SimpleNamespace(cargar_settings=lambda: {},
                                   decodificar=lambda t: {"raw_texto": '{"DocumentInfo": {}}'},
                                   numero_de_comprobante=lambda n: str(int(n.split("-")[-1])),
                                   info_tabla_sec=lambda c, b, t: {},
                                   sugerir_fila_sec=lambda it, js, fs, mapa: (sugerida, "", 1))
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "trama_de", return_value="x"), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=motivo), \
                mock.patch.object(CC, "leer_secuenciales", return_value=(filas, "dbo.sec")):
            return P.preparar_envio(object(), pendientes, log=lambda s: None)

    def test_preparar_numero_no_menor_que_siguiente_va_a_revisar(self):
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="001-001-000000060", id="1")
        listos, _ = self._preparar([p], [{"llave": "A", "valor": 50}])
        self.assertEqual((listos, p["accion"]), ([], P.A_REVISAR))
        q = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="001-001-000000010", id="2")
        listos, _ = self._preparar([q], [{"llave": "A", "valor": 50}])
        self.assertEqual(listos, [q])
        self.assertEqual((q["sec_llave"], q["sec_num"]), ("A", 10))

    def test_preparar_numero_duplicado_va_a_revisar(self):
        a = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="001-001-000000010", id="1")
        b = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="001-001-000000010", id="2")
        listos, _ = self._preparar([a, b], [{"llave": "A", "valor": 50}])
        self.assertEqual(listos, [])
        self.assertEqual((a["accion"], b["accion"]), (P.A_REVISAR, P.A_REVISAR))

    def test_preparar_motivo_no_envia(self):
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="001-001-000000010", id="1")
        listos, _ = self._preparar([p], [{"llave": "A", "valor": 50}], motivo="ya quedó procesado")
        self.assertEqual((listos, p["accion"]), ([], P.A_REVISAR))

    def test_motivo_para_no_enviar(self):
        respuestas = []
        rp = types.SimpleNamespace(consultar=lambda c, b, q, par: ([], [[respuestas.pop(0)]]))
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="10", id="5", id_externo="F1")
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "ya_emitido", return_value=False):
            respuestas[:] = [0, 0]
            self.assertEqual(P.motivo_para_no_enviar(None, p), "")
            respuestas[:] = [1]
            self.assertIn("más nuevo", P.motivo_para_no_enviar(None, p))
            respuestas[:] = [0, 1]
            self.assertIn("duplicaría", P.motivo_para_no_enviar(None, p))
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "ya_emitido", return_value=True):
            self.assertIn("procesado", P.motivo_para_no_enviar(None, p))

    def test_se_detiene_tras_el_primer_fallo(self):
        rp, cli, estado, hechos = self._rp({"A": 50}, api_usa=False)
        ps = []
        for i, n in enumerate((10, 11)):
            p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero=str(n), id=str(i + 1))
            p.update(payload="{}", sec_llave="A", sec_num=n)
            ps.append(p)
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "SS", None), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=""):
            res = P.aplicar(None, cli, ps, dict(conn=None, base="b", tabla="t", info={}), log=lambda s: None)
        self.assertEqual(len(hechos), 1)
        self.assertIn("se detuvo", res[P._llave(ps[1])])
        self.assertEqual(estado["A"], 50)

    def test_nunca_sube_el_secuencial(self):
        rp, cli, estado, hechos = self._rp({"A": 10})     # el siguiente ya es 10: reusar el 10 no aplica
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="10", id="1")
        p.update(payload="{}", sec_llave="A", sec_num=10)
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "SS", None), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=""):
            res = P.aplicar(None, cli, [p], dict(conn=None, base="b", tabla="t", info={}), log=lambda s: None)
        self.assertIn("NO ENVIADO", list(res.values())[0])
        self.assertEqual((hechos, estado["A"]), ([], 10))

    def test_nuevos_antes_de_la_copia(self):
        rp, cli, estado, hechos = self._rp({"A": 50})
        orden = []
        copia_original = rp.crear_copia_secuenciales
        rp.crear_copia_secuenciales = lambda c, b, t: (orden.append("copia"), copia_original(c, b, t))[1]
        envio_original = cli.enviar
        cli.enviar = lambda payload: (orden.append(payload), envio_original(payload))[1]
        m = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="10", id="1")
        m.update(payload="mismo", sec_llave="A", sec_num=10)
        n = P.pendiente("bd", "SIN NUMERO", "timeout", "2", "EC", id="2")
        n.update(payload="nuevo")
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "SS", None), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=""):
            P.aplicar(None, cli, [m, n], dict(conn=None, base="b", tabla="t", info={}), log=lambda s: None)
        self.assertEqual(orden, ["nuevo", "copia", "mismo"])

    def test_motivo_justo_antes_no_envia(self):
        rp, cli, estado, hechos = self._rp({"A": 50})
        p = P.pendiente("bd", "POR REPROCESAR", "timeout", "2", "EC", numero="10", id="1")
        p.update(payload="{}", sec_llave="A", sec_num=10)
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "SS", None), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value="ya quedó procesado"):
            res = P.aplicar(None, cli, [p], dict(conn=None, base="b", tabla="t", info={}), log=lambda s: None)
        self.assertIn("NO ENVIADO", list(res.values())[0])
        self.assertEqual((hechos, estado["A"]), ([], 50))


class Inicio(unittest.TestCase):
    def test_tres_tarjetas_y_mas(self):
        import satcom_dashboard as D
        mods, aviso = D.cargar_modulos(_base.temporal())
        self.assertEqual([m["clave"] for m in mods], ["pendientes", "rx", "diagnostico", "mas"])
        self.assertEqual([m["nombre"] for m in mods[:3]], ["Pendientes", "Buscar folio", "Salud del servidor"])
        mas = [m["clave"] for m in D.cargar_modulos.mas]
        for c in ("reprocesos", "doctor", "reprocesador", "reproceso_web", "tramas"):
            self.assertIn(c, mas)
        self.assertNotIn("auditoria", mas)                       # las ocultas siguen ocultas
        self.assertTrue(all(not m["tecla"] for m in D.cargar_modulos.mas))


if __name__ == "__main__":
    unittest.main()
