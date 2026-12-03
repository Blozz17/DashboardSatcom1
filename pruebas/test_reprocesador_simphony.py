# -*- coding: utf-8 -*-
"""Reprocesador Simphony 1.0: logica sin ventana (desofuscar, decodificar, plantillas, armado del envio)."""
import base64
import gzip
import struct
import unittest

import _base  # noqa: F401
import reprocesador_simphony as R

PAYLOAD = ('<OraPayloadEntity version="24.5.1.0"><Check CheckNum="11785"><Header><FieldList>'
           '<OraPayloadEntityField field="CurrentDateTime" type="Value" value="10/07/2025 15:51:27" />'
           '<OraPayloadEntityField field="DocumentType" type="Value" value="01" />'
           '<OraPayloadEntityField field="Ambiente" type="Value" value="2" />'
           '</FieldList></Header></Check></OraPayloadEntity>')
REQ = ('<Requerimiento><InformacionAdicional><Campo id="2"><Descripcion>CHECKNUMBER</Descripcion><Valor>11785</Valor>'
       '</Campo></InformacionAdicional><FechaEmision>07/10/2025 15:51:27</FechaEmision><Establecimiento>001</Establecimiento>'
       '<Codigo>01</Codigo><Punto>00002</Punto><Nota a="x{y}"/></Requerimiento>')


class Reprocesador(unittest.TestCase):
    def test_ofuscar_ida_y_vuelta(self):
        self.assertEqual(R.desofuscar(R.ofuscar("usuario&NEMO")), "usuario&NEMO")
        self.assertEqual(R.desofuscar("texto normal"), "texto normal")

    def test_decodificar_gzip_utf8_y_ofuscado(self):
        crudo = PAYLOAD.encode("utf-8")
        utf8 = base64.b64encode(struct.pack("<i", len(crudo)) + gzip.compress(crudo)).decode()
        self.assertEqual(R.decodificar(utf8)[0], PAYLOAD)
        self.assertEqual(R.decodificar(base64.b64encode(gzip.compress(crudo)).decode())[0], PAYLOAD)
        self.assertEqual(R.decodificar(R.ofuscar(PAYLOAD))[0], PAYLOAD)
        self.assertEqual(R.decodificar(PAYLOAD), (PAYLOAD, []))
        self.assertEqual(R.desofuscar2(R.ofuscar2("usuario&NEMO")), "usuario&NEMO")
        self.assertEqual(R.decodificar(R.ofuscar2(PAYLOAD))[0], PAYLOAD)

    def test_analizar(self):
        self.assertEqual(R.analizar(PAYLOAD)["cheque"], "11785")
        r = R.analizar(REQ)
        self.assertEqual((r["tipo"], r["punto"], r["fecha"]), ("requerimiento", "00002", "07/10/2025 15:51:27"))

    def test_secuencia_en_plantilla_y_requerimiento(self):
        x = R.plantilla_con_secuencia("<xsl:template><Requerimiento><InformacionAdicional></InformacionAdicional>", 7)
        self.assertIn("<Descripcion>SecuenciaDocumento</Descripcion><Valor>7</Valor>", x)
        q = R.requerimiento_con_secuencia(REQ, 5)
        self.assertEqual(R.analizar(q)["secuencia"], "5")
        self.assertIn("x{{y}}", R.plantilla_literal(q))          # llaves no son AVT

    def test_preparar_envio_requerimiento_avisos(self):
        payload, xslt, avisos = R.preparar_envio(REQ, "cr", 9, payload_original=PAYLOAD)
        self.assertEqual(payload, PAYLOAD)
        self.assertIn("SecuenciaDocumento", xslt)
        self.assertTrue(any("04" in a for a in avisos))
        p2, _, av2 = R.preparar_envio(REQ, "cr", 9)                # v1.3: sin payload original -> payload minimo
        self.assertEqual(R.analizar(p2)["cheque"], "11785")
        self.assertTrue(any("payload minimo" in a for a in av2))

    def test_rutas_y_escanear_carpetas(self):                    # v1.3: las dos rutas (Api Integraciones y POS.API)
        import json, os, tempfile
        with tempfile.TemporaryDirectory() as d:
            api = os.path.join(d, "Api"); os.makedirs(os.path.join(d, "NoAuthorizedPayloads"))
            os.makedirs(os.path.join(d, "FTP", "Entrada")); os.makedirs(os.path.join(d, "FTP", "Originales"))
            cfg = os.path.join(d, "appsettings.json")
            json.dump({"MySatcomConfig": {"WebService_NoProcessPayloads_Path": "NoAuthorizedPayloads",
                                          "WebService_NoProcessRequerimientosSAT_Path": "NoAuthorizedRequerimientosSAT"}},
                      open(cfg, "w"))
            ms = os.path.join(d, "mySatcom.config")
            open(ms, "w").write("<c><Keys><myKey><Nombre>BuzonFTP</Nombre><Valor>%s</Valor></myKey></Keys></c>"
                                % os.path.join(d, "FTP", "Entrada"))
            rutas = R.rutas_pendientes({"ruta": cfg}, ms)
            nombres = [r for _, r in rutas]
            self.assertIn(os.path.join(d, "NoAuthorizedPayloads"), nombres)
            self.assertIn(os.path.join(api, "NoAuthorizedRequerimientosSAT"), nombres)
            self.assertIn(os.path.join(d, "FTP", "Originales"), nombres)
            open(os.path.join(d, "NoAuthorizedPayloads", "p.xml"), "w").write(PAYLOAD)
            open(os.path.join(d, "FTP", "Originales", "r.xml"), "w").write(R.ofuscar(REQ))
            open(os.path.join(d, "FTP", "Entrada", "flip.xml"), "w").write("<Otro/>")
            enc = R.escanear(rutas)
            self.assertEqual(sorted(e["tipo"] for e in enc), ["payload", "requerimiento"])
            self.assertEqual(len(R.escanear(rutas, cheque="99999")), 0)
            self.assertIn("POS.API", [e for e in enc if e["tipo"] == "requerimiento"][0]["origen"])

    def test_rutas_de_web_config(self):                          # v1.5: cada cliente las tiene distintas
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "Web.config")
            with open(c, "w") as f:
                f.write('<configuration><appSettings><add key="RutaOriginales" value="D:\\Satcom\\Originales"/>'
                        '<add key="CarpetaPendientes" value="Pendientes"/><add key="RutaLogs" value="D:\\Logs"/>'
                        '<add key="UrlApiClient" value="http://x/"/><add key="Transaccional" value="Data Source=a;Password=b"/>'
                        '<add key="RutaXSLT" value="XSLT"/></appSettings></configuration>')
            rs = [p for _, _, p in R.rutas_de_config(c)]
            self.assertIn("D:\\Satcom\\Originales", rs)
            self.assertIn(os.path.join(d, "Pendientes"), rs)
            self.assertFalse(any("Logs" in p or "XSLT" in p or "http" in p or "Data Source" in p for p in rs))

    def test_decidir_reenviar_reprocesar_nada(self):            # v1.6: junta Reenvio y Reprocesador
        completa = "<Requerimiento>" + "x" * 600 + "<NumeroDocumento>0000000007</NumeroDocumento></Requerimiento>"
        # c) estado 0 -> nada
        self.assertEqual(R.decidir({"estado": "0", "trama": completa, "numero": "7"})["camino"], R.NADA)
        # a) estado 1 / -1 con requerimiento completo -> reenviar con el mismo numero
        for e in ("1", "-1"):
            d = R.decidir({"estado": e, "trama": completa, "numero": "001-00002-0000000007"})
            self.assertEqual((d["camino"], d["mantener"]), (R.REENVIAR, True))
        # b) sin fila, estado 6 sin requerimiento, trama corta, sin numero, rechazado CR -> reprocesar
        self.assertEqual(R.decidir(None)["camino"], R.REPROCESAR)
        d = R.decidir({"estado": "6", "trama": "<Requerimiento/>", "numero": "0"})
        self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, False))
        d = R.decidir({"estado": "1", "trama": "<Requerimiento><NumeroDocumento>1</NumeroDocumento></Requerimiento>", "numero": "1"})
        self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, True))
        self.assertIn("corto", d["motivo"])
        sin_num = completa.replace("0000000007", "0")
        self.assertEqual(R.decidir({"estado": "1", "trama": sin_num, "numero": "0"})["camino"], R.REPROCESAR)
        d = R.decidir({"estado": "1", "trama": completa, "numero": "7", "estado_comprobante": "Rechazado"}, "cr")
        self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, False))
        self.assertEqual(R.decidir({"estado": "1", "trama": completa, "numero": "7", "estado_comprobante": "Rechazado"}, "col")["camino"],
                         R.REENVIAR)                                     # fuera de CR el rechazado se reenvia igual

    def test_decidir_con_casillas(self):                         # v1.7: cambiar secuencial / fecha a hoy
        completa = "<Requerimiento>" + "x" * 600 + "<NumeroDocumento>0000000007</NumeroDocumento></Requerimiento>"
        fila = {"estado": "1", "trama": completa, "numero": "7"}
        self.assertEqual(R.decidir(fila)["camino"], R.REENVIAR)                        # sin casillas: igual que antes
        d = R.decidir(fila, "cr", nuevo_numero=True)
        self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, False))
        self.assertIn("numero nuevo pedido", d["motivo"].lower())
        d = R.decidir(fila, "ec", fecha_hoy=True)
        self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, True))           # la fecha sola mantiene el numero
        self.assertIn("fecha a hoy pedida", d["motivo"].lower())
        d = R.decidir({"estado": "0", "trama": completa, "numero": "7"}, "cr", True, True)
        self.assertEqual(d["camino"], R.NADA)                                          # estado 0 sigue en NADA
        self.assertIn("DUPLICARIA", d["motivo"])

    def test_fecha_a_hoy_mismo_formato(self):
        from datetime import datetime
        ahora = datetime(2026, 11, 30, 9, 5, 7)
        req = REQ.replace("</Requerimiento>", "<ClaveAcceso>506123</ClaveAcceso><NumeroAutorizacion>99</NumeroAutorizacion></Requerimiento>")
        q, vieja, nueva = R.fecha_a_hoy(req, ahora)
        self.assertEqual((vieja, nueva), ("07/10/2025 15:51:27", "30/11/2026 09:05:07"))
        i = R.analizar(q)
        self.assertEqual(i["fecha"], "30/11/2026 09:05:07")
        self.assertIn("<ClaveAcceso />", q.replace("<ClaveAcceso></ClaveAcceso>", "<ClaveAcceso />"))
        self.assertNotIn("506123", q)
        self.assertNotIn(">99<", q)
        iso = REQ.replace("07/10/2025 15:51:27", "2025-10-07T15:51:27")
        self.assertEqual(R.fecha_a_hoy(iso, ahora)[2], "2026-11-30T09:05:07")

    def test_reserva_solo_con_la_casilla(self):
        # la reserva usa el documento con la regla CR 01 sin cliente -> 04; sin casilla el camino no pide reservar
        self.assertEqual(R.documento_para_reserva(R.analizar(REQ), "cr"), ("04", "001", "00002"))
        self.assertEqual(R.documento_para_reserva(R.analizar(REQ), "ec"), ("01", "001", "00002"))
        fila = {"estado": "6", "trama": "<Requerimiento/>", "numero": "5"}
        self.assertFalse(R.decidir(fila, "ec")["nuevo_numero"])
        self.assertTrue(R.decidir(fila, "ec")["mantener"])                             # mantiene el 5: no se reserva nada
        self.assertTrue(R.decidir(fila, "ec", nuevo_numero=True)["nuevo_numero"])
        with self.assertRaises(ValueError):
            R.documento_para_reserva({"codigo": "01"}, "cr")                           # sin est/punto no se adivina

    def test_casillas_en_otro_pais(self):                        # v1.7: valen para cualquier pais (aqui Colombia)
        from datetime import datetime
        req_co = ('<Requerimiento><InformacionAdicional><Campo id="2"><Descripcion>CHECKNUMBER</Descripcion><Valor>501'
                  '</Valor></Campo></InformacionAdicional><FechaEmision>2025-10-07 15:51:27</FechaEmision>'
                  '<Establecimiento>008</Establecimiento><Codigo>01</Codigo><Punto>RAL</Punto>'
                  '<ClaveAcceso>CUFE123</ClaveAcceso><Pais>Colombia</Pais></Requerimiento>')
        info = R.analizar(req_co)
        self.assertEqual(R.documento_para_reserva(info, "col"), ("01", "008", "RAL"))   # sin regla 01->04
        self.assertEqual(R.documento_para_reserva(info, "cr"), ("01", "008", "RAL"))    # manda el pais del documento
        q, vieja, nueva = R.fecha_a_hoy(req_co, datetime(2026, 11, 30, 8, 1, 2))
        self.assertEqual((vieja, nueva), ("2025-10-07 15:51:27", "2026-11-30 08:01:02"))   # respeta su formato
        self.assertNotIn("CUFE123", q)
        completa = "<Requerimiento>" + "x" * 600 + "<NumeroDocumento>SETP990000045</NumeroDocumento></Requerimiento>"
        fila = {"estado": "1", "trama": completa, "numero": "SETP990000045"}
        for nn, fh in ((True, False), (False, True), (True, True)):
            d = R.decidir(fila, "col", nn, fh)
            self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, not nn))

    def test_copiar_requerimiento_y_payload(self):               # v1.8: copiar desde el Diagnostico
        largo = REQ.replace("<Punto>00002</Punto>", "<Punto>00002</Punto>" + "<Nota>%s</Nota>" % ("x" * 5000))
        fila = {"tf_num": 8, "trama": largo, "payload": R.ofuscar(PAYLOAD)}
        d = {"entrada": "99002", "fila": fila}
        req = R.texto_para_copiar(d, "requerimiento")
        self.assertIn("x" * 5000, req)                                  # el XML completo, no un pedazo
        self.assertEqual(R.analizar(req)["cheque"], "11785")
        self.assertIn("\n", req)                                        # formateado
        pay = R.texto_para_copiar(d, "payload")                         # venia ofuscado: sale decodificado
        self.assertEqual(R.analizar(pay)["tipo"], "payload")
        with self.assertRaises(ValueError) as e:
            R.texto_para_copiar({"entrada": "11785", "fila": {"tf_num": 4, "trama": "<Requerimiento/>", "payload": PAYLOAD}})
        self.assertIn("no tiene requerimiento", str(e.exception))
        with self.assertRaises(ValueError):
            R.texto_para_copiar({"entrada": "55555", "fila": None}, "payload")

    def test_identificadores_y_portal(self):                     # v1.9: lo que lleva al portal
        fila = {"tf_num": 8, "numero": "FE100002", "id_respuesta": "263030333519645455", "clave": ""}
        ids = R.identificadores(None, fila)                       # sin BD: solo lo de TRANSACCION_FE
        self.assertEqual((ids["id_req"], ids["numero"]), ("263030333519645455", "FE100002"))
        d = {"cheque": "99002", "tf_num": 8, **ids, "num_completo": "001-FE-01-FE100002", "cufe": "ab" * 48, "fecha": "30/11/2026 14:25:40"}
        linea = R.linea_identificadores(d)
        for t in ("Cheque=99002", "TF_NUM=8", "IdRequerimiento=263030333519645455", "Numero=001-FE-01-FE100002",
                  "CUFE/Clave=" + "ab" * 48, "Fecha emision=30/11/2026 14:25:40"):
            self.assertIn(t, linea)
        self.assertNotIn("CUFE", R.linea_identificadores({"cheque": "1", "tf_num": 2}))   # sin datos no inventa
        self.assertEqual(R.url_portal("http://localhost:9020/", "SCOL"), "http://localhost:9020/Ingreso/SCOL")
        with self.assertRaises(ValueError):
            R.url_portal("", "SCOL")
        self.assertEqual(R.url_cufe(None, "x", "57", True), "")
        resp = ('{"payloadResponse":"<OraPayloadResponseEntity><Response CheckNum=\\"11785\\" PartnerId=\\"001-00002-04-7\\" '
                'HarmonyId=\\"0000000007\\"><Saving><OraPayloadEntityField field=\\"Clave\\" type=\\"Value\\" value=\\"5060710\\" />"}')
        self.assertEqual(R.ids_de_respuesta(resp), {"PartnerId": "001-00002-04-7", "HarmonyId": "0000000007", "Clave": "5060710"})

    def test_reprocesar_usa_el_requerimiento_guardado(self):    # v1.10: caso BD en estado 6 con trama completa
        completa = "<Requerimiento>" + "x" * 600 + "<NumeroDocumento>100004</NumeroDocumento></Requerimiento>"
        minimo = R.payload_minimo({"cheque": "99004", "guid": "LAB-SCOL-99004"})
        fila = {"estado": "6", "trama": completa, "payload": minimo, "numero": "FE100004"}
        d = R.decidir(fila, "col")
        self.assertEqual((d["camino"], d["mantener"]), (R.REPROCESAR, True))
        self.assertIn("requerimiento completo", d["motivo"])
        self.assertIn("Ingresado", d["motivo"])
        doc, orig, origen = R.documentos_para_reprocesar(fila)
        self.assertEqual((doc, orig), (completa, minimo))
        self.assertIn("TF_TRAMA_SAT", origen)
        self.assertEqual(R.numero_original(R.analizar(completa.replace("x" * 600, "")), "FE100004"), 100004)
        sin_trama = dict(fila, trama="<Requerimiento/>")
        self.assertEqual(R.documentos_para_reprocesar(sin_trama)[0], minimo)       # sin trama: el payload
        self.assertIsNone(R.documentos_para_reprocesar({"trama": "", "payload": ""}))

    def test_numero_armado_sin_enviar(self):                     # v1.11
        f = {"numero": "FE100004", "establecimiento": "001", "punto": "FE", "tipo": "01"}
        self.assertEqual(R.numero_armado(f), "001-FE-01-FE100004")
        self.assertEqual(R.identificadores(None, f)["num_completo"], "001-FE-01-FE100004")
        self.assertEqual(R.numero_armado({"numero": "001-00002-0000000007", "establecimiento": "001"}), "001-00002-0000000007")
        self.assertEqual(R.numero_armado({"numero": "0", "establecimiento": "001", "punto": "0", "tipo": "01"}), "")
        self.assertEqual(R.numero_armado({"numero": "55"}), "55")

    def test_config_rutas_resueltas_y_enmascarado(self):        # v1.11: panel de configuracion
        import base64, json, os, tempfile
        with tempfile.TemporaryDirectory() as d:
            x = os.path.join(d, "Api", "Templates", "XSLT")
            os.makedirs(x)
            with open(os.path.join(x, "PAYLOAD_TO_REQ.xslt"), "w") as f:
                f.write(base64.b64encode(b"<xsl:stylesheet/>").decode())
            cfg_ruta = os.path.join(d, "appsettings.json")
            json.dump({"PortConfig": {"WebApiPort": 8098}, "MySatcomConfig": {
                "Emisor": "SCOL", "WebService_Resources_Path": "Templates", "DirectoryXSLT": "XSLT", "Name_File_Request": "PAYLOAD_TO_REQ",
                "Name_File_Response": "REQUERIMIENTO_TO_RESPONSE", "UsuarioApiClient": R.ofuscar("usuarioSecreto&SCOL"),
                "ClaveApiClient": R.ofuscar("ClaveMuySecreta1"), "BddPassword": "OtraClave2",
                "CadenaConexionBDD": "Data Source=.\\X;Initial Catalog=fiscalDB;User ID=sa;Password=PwdBD3"}}, open(cfg_ruta, "w"))
            c = R.leer_appsettings(cfg_ruta)
            self.assertEqual(c["plantilla"], os.path.join(x, "PAYLOAD_TO_REQ.xslt"))          # rutas resueltas
            self.assertEqual(c["plantilla_resp"], os.path.join(x, "REQUERIMIENTO_TO_RESPONSE.xslt"))
            self.assertEqual(R.plantilla_info(c["plantilla"])[:2], (True, True))              # existe y viene en Base64
            self.assertFalse(R.plantilla_info(c["plantilla_resp"])[0])
            texto = R.resumen_config(c, "Colombia (57)", "http://localhost:9020/", [], mysatcom_config="", configs_pos=[])
            for secreto in ("usuarioSecreto", "ClaveMuySecreta1", "OtraClave2", "PwdBD3", "User ID", "Password", "sa;"):
                self.assertNotIn(secreto, texto)                                                    # nada de claves
            self.assertIn("en Base64", texto)
            self.assertIn("NO EXISTE", texto)
            self.assertIn("Colombia (57)", texto)
            self.assertIn("WebApiPort=8098", texto)

    def test_mantener_numero_original(self):                    # v1.4: reenviar sin consecutivo nuevo
        self.assertEqual(R.numero_original({"numero": "0000000123"}), 123)
        self.assertEqual(R.numero_original({"numero": "SETP990000045"}), 990000045)
        self.assertEqual(R.numero_original({"numero": ""}, "77"), 77)
        self.assertEqual(R.numero_original({"numero": "0"}, ""), 0)
        req = REQ.replace("<Punto>00002</Punto>", "<Punto>00002</Punto><NumeroDocumento>55</NumeroDocumento>")
        n = R.numero_original(R.analizar(req))
        _, xslt, _ = R.preparar_envio(req, "cr", n)
        self.assertIn("<Valor>55</Valor>", xslt)

    def test_validar_reserva_y_respuesta(self):
        self.assertEqual(R.validar_reserva("04", "001", "00002", 3), 3)
        with self.assertRaises(ValueError):
            R.validar_reserva("FE", "001", "00002", 1)
        self.assertEqual(R.leer_respuesta("<OraPayloadResponseCode>3</OraPayloadResponseCode>"
                                          "<OraPayloadResponseRejectReason>No se pudo</OraPayloadResponseRejectReason>"),
                         ("3", "No se pudo"))

    def test_colombia_clave_tecnica_y_pin(self):               # v1.12: GenerarCUFE21 del Api
        clave = "ab" * 32
        self.assertEqual(R.campo_col_requerido("01"), "ClaveTecnica")
        self.assertEqual(R.campo_col_requerido("2"), "ClaveTecnica")
        self.assertEqual(R.campo_col_requerido("91"), "Pin")
        # requerimiento sin clave: se frena con un mensaje claro antes de enviar
        with self.assertRaises(ValueError) as e:
            R.preparar_envio(REQ, "col", 100006)
        self.assertIn("Clave tecnica no proporcionada", str(e.exception))
        self.assertIn("Clave tecnica / Pin (CO)", str(e.exception))
        # con la clave (de la BD o escrita): va en el requerimiento, primera, y el aviso no la muestra
        _, xslt, avisos = R.preparar_envio(REQ, "col", 100006, secretos={"ClaveTecnica": (clave, "TRANSACCION_FE TF_NUM 8 (payload)")})
        self.assertIn("<Descripcion>ClaveTecnica</Descripcion><Valor>%s</Valor>" % clave, xslt)
        self.assertIn("<Valor>100006</Valor>", xslt)
        self.assertTrue(any("****(64)" in a and "TF_NUM 8" in a for a in avisos))
        self.assertFalse(any(clave in a for a in avisos))
        # sale del payload original si lo trae
        orig = PAYLOAD.replace("</FieldList>", '<OraPayloadEntityField field="ClaveTecnica" type="Value" value="%s" /></FieldList>' % clave)
        _, xslt, _ = R.preparar_envio(REQ, "col", 0, payload_original=orig)
        self.assertIn(clave, xslt)
        # si el requerimiento ya la trae no se toca; otros paises no la piden
        con = R.requerimiento_con_campo(REQ, "ClaveTecnica", clave)
        self.assertEqual(R.valor_campo_doc(con, "ClaveTecnica"), clave)
        R.preparar_envio(con, "col", 0)
        R.preparar_envio(REQ, "cr", 0)
        # nota credito: pide Pin
        with self.assertRaises(ValueError) as e:
            R.preparar_envio(REQ.replace("<Codigo>01</Codigo>", "<Codigo>91</Codigo>"), "col", 0)
        self.assertIn("Pin no proporcionado", str(e.exception))

    def test_colombia_payload_y_enmascarado(self):             # v1.12
        import os
        import tempfile
        clave = "cd" * 32
        pay = PAYLOAD.replace("</FieldList>", '<OraPayloadEntityField field="ClaveTecnica" type="Value" value="%s" /></FieldList>' % clave)
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "p.xslt")
            with open(ruta, "w", encoding="utf-8") as f:
                f.write('<xsl:stylesheet xmlns:xsl="http://www.w3.org/1999/XSL/Transform" version="1.0"><xsl:template match="/">'
                        '<Requerimiento><InformacionAdicional></InformacionAdicional></Requerimiento></xsl:template></xsl:stylesheet>')
            _, xslt, _ = R.preparar_envio(pay, "col", 0, ruta)          # la plantilla no la mapea: se agrega literal
            self.assertIn("<Descripcion>ClaveTecnica</Descripcion><Valor>%s</Valor>" % clave, xslt)
            with self.assertRaises(ValueError):
                R.preparar_envio(PAYLOAD, "col", 0, ruta)
        resp = ('{"requerimiento":"<Campo>\\r\\n <Descripcion>ClaveTecnica</Descripcion>\\r\\n <Valor>%s</Valor></Campo>'
                '<OraPayloadEntityField field=\\"Pin\\" type=\\"Value\\" value=\\"20221\\" />"}' % clave)
        t = R.enmascarar_secretos(resp)
        self.assertNotIn(clave, t)
        self.assertNotIn("20221", t)
        self.assertIn("****(64)", t)
        self.assertEqual(R.secreto_de_config("ClaveTecnica", ()), ("", ""))


if __name__ == "__main__":
    unittest.main()
