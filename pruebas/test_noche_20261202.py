# -*- coding: utf-8 -*-
"""02/12/2026 (noche): correo de cierre (cierre.py) y reglas nuevas de Pendientes 1.2 (sin BD real)."""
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


class Correo(unittest.TestCase):
    def test_sin_pendientes(self):
        a, c = CI.correo([], hotel="HQ")
        self.assertIn("resuelto", a)
        self.assertIn("no encontramos", c)

    def test_partes_y_estado(self):
        a = _p()
        b = _p(msg="El número de identificación es inválido 1712345678", id="2", bill="5502", numero="001-001-000000011")
        c = P.pendiente("bd", "NO LLEGO A FLIP", "", "", "EC", bill="5503", hotel="HQ", confirmado=True)
        res = {P._llave(a): "HTTP 200 · enviado con su número 10"}
        asunto, cuerpo = CI.correo([a, b, c], res, contacto="María", caso="77", desde="24/11/2026", hasta="01/12/2026")
        self.assertTrue(asunto.startswith("[Caso 77]"))
        self.assertIn("pendiente de su parte", asunto)
        self.assertIn("Hola María", cuerpo)
        self.assertIn("Reenviado: 1", cuerpo)
        self.assertIn("Folio 5502 del 01/12/2026", cuerpo)
        self.assertIn("Folio 5503\n", cuerpo)                 # sin fecha: no queda «del » colgando
        self.assertIn("el SRI", cuerpo)
        self.assertNotIn("1712345678", cuerpo)                # nunca el dato del huésped del mensaje crudo

    def test_no_dice_reenviado_si_no_se_envio(self):
        _a, cuerpo = CI.correo([_p()])
        self.assertNotIn("QUÉ HICIMOS", cuerpo)
        self.assertIn("Por reenviar: 1", cuerpo)
        self.assertIn("en proceso", _a)

    def test_fallo_queda_en_revision(self):
        a = _p()
        _x, cuerpo = CI.correo([a], {P._llave(a): "NO ENVIADO: ya quedó procesado"})
        self.assertIn("En revisión por Satcom: 1", cuerpo)

    def test_ente_por_pais(self):
        for pais, ente in (("CR", "Hacienda"), ("CO", "La DIAN"), ("BO", "El SIN")):
            _a, cuerpo = CI.correo([_p(msg="RECHAZADA: monto", pais=pais)])
            self.assertIn(ente, cuerpo, pais)

    def test_csv_excel(self):
        b = _p(msg="identificación inválida 1712345678")
        texto = CI.evidencia_csv([b])
        self.assertTrue(texto.startswith("﻿"))
        filas = list(csv.reader(io.StringIO(texto[1:]), delimiter=";"))
        self.assertEqual(filas[0][0], "Hotel")
        self.assertEqual(filas[1][2:5], ["5501", "001-001-000000010", "01/12/2026"])
        self.assertNotIn("1712345678", texto)

    def test_guardar(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            r1, r2 = CI.guardar(os.path.join(d, "x"), "Asunto", "Cuerpo", "﻿a;b\r\n")
            with open(r1, encoding="utf-8") as fh:
                self.assertIn("Asunto: Asunto", fh.read())
            self.assertTrue(os.path.isfile(r2))


class Reglas12(unittest.TestCase):
    def test_reintento_automatico_reciente_no_se_reenvia(self):
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        p = _p(msg="ErrorEnvioAutorizador", fecha=ahora)
        self.assertEqual((p["accion"], p["causa"], p["riesgos"]), (P.A_NO, "reintento_auto", []))
        viejo = (datetime.now() - timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S")
        q = _p(msg="ErrorConexionAutorizador", fecha=viejo)
        self.assertEqual((q["accion"], q["causa"]), (P.A_MISMO, "conexion"))
        self.assertEqual(_p(msg="RecibidoMySatcom", fecha=ahora)["accion"], P.A_NO)
        self.assertEqual(P.clasificar("ErrorEnvio")[0], "conexion")

    def test_horas_desde(self):
        ref = datetime(2026, 12, 2, 12, 0, 0)
        self.assertAlmostEqual(P._horas_desde("2026-12-02 10:00:00", ref), 2.0)
        self.assertAlmostEqual(P._horas_desde("02/12/2026 11:30", ref), 0.5)
        self.assertIsNone(P._horas_desde("", ref))
        self.assertIsNone(P._horas_desde("ayer", ref))

    def test_muchos_intentos_a_revisar(self):
        filas = [dict(id=str(i), id_externo="F1", estado="2", fecha_in="2026-12-01 1%d:00" % i, pais="EC",
                      numero_comprobante="10", detalle_proceso="Timeout") for i in range(3)]
        res = {"hallazgos": [dict(tipo="POR REPROCESAR", id_externo="F1", numero="10")]}
        p = P.de_conciliacion(res, filas)[0]
        self.assertEqual((p["accion"], p["intentos"]), (P.A_REVISAR, 3))
        res2 = P.de_conciliacion(res, filas[:2])[0]
        self.assertEqual(res2["accion"], P.A_MISMO)

    def test_mismo_numero(self):
        self.assertTrue(P._mismo_numero("001-001-000000010", "001001000000010"))
        self.assertTrue(P._mismo_numero("001-001-000000010", "10"))
        self.assertFalse(P._mismo_numero("001-001-000000010", "001-002-000000010"))
        self.assertFalse(P._mismo_numero("", "10"))

    def test_factura_y_su_nc_pendientes_van_a_revisar(self):
        import conciliador as CC
        fac = _p(numero="001-001-000000010", id="1", bill="1")
        nc = _p(numero="001-001-000000020", id="2", bill="2")
        sola = _p(numero="001-001-000000030", id="3", bill="3")
        tramas = {"1": '{"DocumentInfo": {}}',
                  "2": '{"DocumentInfo": {}, "FolioInfo": {"FolioHeaderInfo": '
                       '{"AssociatedBillFiscalBillNo": "001001000000010"}}}',
                  "3": '{"DocumentInfo": {}}'}
        rp = types.SimpleNamespace(cargar_settings=lambda: {}, decodificar=lambda t: {"raw_texto": tramas[t]},
                                   numero_de_comprobante=lambda n: str(int(n.split("-")[-1])),
                                   info_tabla_sec=lambda c, b, t: {},
                                   sugerir_fila_sec=lambda it, js, fs, mapa: ("A", "", 1))
        with mock.patch.object(P, "_rp", return_value=rp), mock.patch.object(P, "trama_de", side_effect=lambda c, i: i), \
                mock.patch.object(P, "motivo_para_no_enviar", return_value=""), \
                mock.patch.object(CC, "leer_secuenciales", return_value=([{"llave": "A", "valor": 50}], "dbo.sec")):
            listos, _ = P.preparar_envio(object(), [fac, nc, sola], log=lambda s: None)
        self.assertEqual(listos, [sola])
        self.assertEqual((fac["accion"], nc["accion"]), (P.A_REVISAR, P.A_REVISAR))

    def test_orden_facturas_primero_y_lo_viejo_primero(self):
        a = dict(fecha="2026-12-02", asoc="10")
        b = dict(fecha="2026-12-03")
        c = dict(fecha="2026-12-01")
        self.assertEqual(sorted([a, b, c], key=P._orden_envio), [c, b, a])

    def test_boton_correo_en_la_ventana(self):
        with open(P.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("Correo para el cliente", src)
        self.assertEqual(P.VERSION, "1.3")                  # 07/12: Pendientes 1.3 (fiscalDB Simphony)


class Veredicto(unittest.TestCase):
    def test_quedo_bien(self):
        v = P.veredicto_folio([dict(estado="2", mensaje="Timeout", fecha="2026-12-01 10:00", numero="10", pais="EC"),
                               dict(estado="1", mensaje="", fecha="2026-12-01 11:00", numero="10", pais="EC")])
        self.assertIn("Quedó bien", v)
        self.assertIn("no reenviar", v)

    def test_doble(self):
        v = P.veredicto_folio([dict(estado="1", fecha="a", numero="10"), dict(estado="SUCCESS", fecha="b", numero="11")])
        self.assertIn("DOS veces", v)

    def test_error_y_que_hacer(self):
        v = P.veredicto_folio([dict(estado="2", mensaje="Execution Timeout Expired", fecha="2026-12-01", numero="10",
                                    pais="EC")])
        self.assertIn("Reenviar con su mismo número", v)
        v = P.veredicto_folio([dict(estado="2", mensaje="El número de identificación es inválido", fecha="x",
                                    numero="10", pais="CO")])
        self.assertIn("perfil", v)

    def test_muchos_intentos(self):
        v = P.veredicto_folio([dict(estado="ERROR", mensaje="Timeout", fecha=str(i), numero="10", pais="EC")
                               for i in range(3)])
        self.assertIn("no lo arregla", v)

    def test_sin_respuesta_y_vacio(self):
        self.assertIn("Sin respuesta", P.veredicto_folio([dict(estado="", fecha="x")]))
        self.assertEqual(P.veredicto_folio([]), "")

    def test_flip_rx_un_solo_folio(self):
        import flip_rx as FR
        t = lambda bill, e, n: dict(hotel="H", bill=bill, estado=e, mensaje="Timeout", ts="2026-12-01T10:00", fiscal=n,
                                    json={"DocumentInfo": {"CountryCode": "EC"}})
        self.assertIn("Quedó bien", FR.veredicto_bd([t("1", "ERROR", "10"), t("1", "SUCCESS", "10")]))
        self.assertEqual(FR.veredicto_bd([t("1", "ERROR", "10"), t("2", "ERROR", "11")]), "")
        self.assertEqual(FR.veredicto_bd([]), "")


class PorVencer(unittest.TestCase):
    def test_rango_y_fecha(self):
        from datetime import date
        secs = [dict(llave="1", valor="990", SecuenciaFin="1000", Prefijo="FE", Resolucion="187", FechaFin="2027-06-01"),
                dict(llave="2", valor="10", SecuenciaFin="5000", Prefijo="NC", FechaFin="2026-12-10"),
                dict(llave="3", valor="5001", SecuenciaFin="5000", Prefijo="ND"),
                dict(llave="4", valor="10", SecuenciaFin="5000", Prefijo="XX", FechaFin="2026-11-30"),
                dict(llave="5", valor="10")]
        filas = [dict(numero_comprobante="FE%d" % n, estado="1") for n in range(950, 990)]
        with mock.patch("conciliador._sec_de_serie", side_effect=lambda serie, s, doc="": secs[0]), \
                mock.patch("conciliador.numero_partes", side_effect=lambda v: ("FE", int(str(v)[2:]))):
            av = P.por_vencer(filas, secs, dias=7, hoy=date(2026, 12, 2))
        txt = {a["serie"]: a["mensaje"] for a in av}
        self.assertIn("quedan 11", txt["FE 187"])
        self.assertIn("vence el 10/12/2026", txt["NC"])
        self.assertIn("AGOTADO", txt["ND"])
        self.assertIn("VENCIDA", txt["XX"])
        self.assertEqual(len(av), 4)
        self.assertTrue(all(a["accion"] == P.A_REVISAR for a in av))

    def test_correo_lo_pone_aparte(self):
        aviso = P.pendiente("bd", "POR VENCER", "resolución vence el 10/12/2026 (en 8 días)", "", "", serie="FE 187")
        a, c = CI.correo([aviso], hotel="HQ")
        self.assertIn("no encontramos", c)
        self.assertIn("NUMERACIÓN POR VENCER", c)
        self.assertIn("FE 187: resolución vence", c)
        self.assertEqual(CI.evidencia_csv([aviso]).count("\r\n"), 1)     # solo el encabezado


class Simphony(unittest.TestCase):
    def test_no_es_servidor_simphony(self):
        self.assertEqual(P.detectar_simphony("C:/no/existe/Documents", log=lambda s: None), [])

    def test_cheques_a_revisar(self):
        import tempfile, revisor_simphony as RS
        filas = [dict(estado="RECHAZADO", motivo="Execution Timeout", cheque="124", rvc="Bar", fecha="2026-12-01 10:00:00",
                      accion="", faltan=[]),
                 dict(estado="SIN RESPUESTA", motivo="", cheque="125", rvc="Bar", fecha="2026-12-01 11:00:00",
                      accion="revisar IIS 8099", faltan=[]),
                 dict(estado="RECHAZADO", motivo="x", cheque="126", rvc="Bar", fecha="2026-12-01 12:00:00", accion="mapear",
                      faltan=[("FORMA DE PAGO SIN MAPEO", "ObjectNumber 9 no está")]),
                 dict(estado="APROBADO", cheque="127", fecha="2026-12-01 12:00:00", faltan=[]),
                 dict(estado="RECHAZADO", motivo="x", cheque="1", rvc="Bar", fecha="2026-10-01 12:00:00", faltan=[])]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(RS, "revisar", return_value=dict(filas=filas)):
            pend = P.detectar_simphony(d, dias=7, log=lambda s: None, ahora=datetime(2026, 12, 2, 9, 0))
        self.assertEqual([p["bill"] for p in pend], ["124", "125", "126"])
        self.assertTrue(all(p["accion"] == P.A_REVISAR and p["origen"] == "simphony" for p in pend))
        self.assertEqual([p["causa"] for p in pend], ["timeout", "sin_respuesta_pos", "mapeo"])
        self.assertIn("ObjectNumber 9", pend[2]["explicacion"])
        _a, c = CI.correo(pend)
        self.assertIn("Cheque", c) if "LO QUE NECESITAMOS" in c else self.assertIn("configurado", c)


if __name__ == "__main__":
    unittest.main()
