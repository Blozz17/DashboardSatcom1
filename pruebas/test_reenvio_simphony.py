# -*- coding: utf-8 -*-
"""Reenvío Simphony 1.1: kit para Api Integraciones y ApiClientV5."""
import unittest

import _base  # noqa: F401
import reenvio_simphony as R


class Reenvio(unittest.TestCase):
    def test_integraciones_por_tf_num_y_solo_1_y_menos_1(self):
        k = R.armar_kit(dict(destino="integraciones", url="http://localhost:8098/"))
        ps = k["powershell"]
        self.assertIn("api/Harmony/ProcesarComprobantesPendientes", ps)
        self.assertIn("SELECT TOP (200) TF_NUM FROM", ps)
        self.assertIn("TF_ESTADO IN (1, -1)", ps)
        self.assertIn("ids=$l", ps)
        self.assertNotIn("Of $au", ps)
        self.assertNotIn("Get-Credential -Message 'Usuario y clave del Api", ps)     # v1.2.2: sin ventana por defecto
        self.assertIn("Get-Credential", R.armar_kit(dict(destino="integraciones", basic_8098=True))["powershell"])

    def test_apiclient_manda_trama_y_salta_estado_0(self):
        k = R.armar_kit(dict(numeros="1, 2"))
        ps = k["powershell"]
        self.assertIn("api/integraciones/Comprobante/ProcesarArchivoSender", ps)
        self.assertIn("TF_ESTADO <> 0", ps)
        self.assertIn("TF_NUMERO_DOCUMENTO IN (N''1'', N''2'')", ps)

    def test_todo_ascii_y_sin_inyeccion(self):
        k = R.armar_kit(dict(por="TF_GUID", numeros="x1';drop table t--"))
        for v in ("sql_antes", "powershell", "sql_despues"):
            self.assertTrue(all(ord(c) < 128 for c in k[v]))
        self.assertIn("N'x1'''", k["sql_antes"])

    def test_avisa_url_cruzada(self):
        self.assertTrue(any("8098" in a for a in R.armar_kit(dict(url="http://localhost:8098/"))["avisos"]))
        self.assertTrue(any("9040" in a for a in R.armar_kit(dict(destino="integraciones",
                                                                   url="http://localhost:9040/"))["avisos"]))

    def test_errores(self):
        with self.assertRaises(ValueError):
            R.armar_kit(dict(estados="", numeros=""))
        with self.assertRaises(ValueError):
            R.armar_kit(dict(tabla="dbo.x;drop"))
        with self.assertRaises(ValueError):
            R.armar_kit(dict(url="localhost:9040"))

    def test_crudo_ensayo_por_defecto_y_salta_si_ya_hay_fila(self):           # nuevo v1.2
        k = R.armar_kit(dict(destino="crudo", url="http://localhost:8098/", numeros="9001"))
        ps = k["powershell"]
        self.assertIn("api/Harmony/col", ps)
        self.assertIn("$ens=$true", ps)
        self.assertIn("WHERE TF_CHECK_NUM = @c", ps)
        self.assertIn('name=`"payloadSatcom`"', ps)            # v1.2.3: formulario, no JSON
        self.assertIn("Reenviados", ps)
        self.assertNotIn("Get-Credential -Message 'Usuario y clave del Api", ps)
        self.assertTrue(all(ord(c) < 128 for c in ps))

    def test_crudo_envio_real_y_pais(self):
        k = R.armar_kit(dict(destino="crudo", url="http://localhost:8098/", pais="cr", ensayo=False))
        self.assertIn("api/Harmony/cr", k["powershell"])
        self.assertIn("$ens=$false", k["powershell"])
        with self.assertRaises(ValueError):
            R.armar_kit(dict(destino="crudo", pais="xx"))
        with self.assertRaises(ValueError):
            R.armar_kit(dict(destino="crudo", numeros="9001';drop"))

    def test_crudo_formato_real_y_200_vacio(self):                            # nuevo v1.2.1
        ps = R.armar_kit(dict(destino="crudo", url="http://localhost:8098/", ensayo=False))["powershell"]
        self.assertIn('(?:name|field)=\\"Check(?:Number|Num)\\"', ps.replace('"', '\\"'))
        self.assertIn("CheckNum(?:ber)?=", ps)
        self.assertIn("200 vacio", ps)
        self.assertNotIn("Get-Credential -Message 'Usuario y clave del Api", ps)     # v1.2.2
        self.assertIn("Get-Credential", R.armar_kit(dict(destino="crudo", ensayo=False, basic_8098=True))["powershell"])
        self.assertLess(ps.index("no encuentro CheckNumber"), ps.index("$filtro -notcontains"))

    def test_crudo_va_como_formulario_y_lee_rechazo(self):          # v1.2.3: por JSON el API recibe nulo y responde 200 vacio
        ps = R.armar_kit(dict(destino="crudo", pais="cr", ensayo=False, numeros="11785"))["powershell"]
        self.assertIn("multipart/form-data; boundary=$bd", ps)
        self.assertIn('name=`"payloadSatcom`"', ps)
        self.assertNotIn("@{payloadSatcom=$x}|ConvertTo-Json", ps)
        self.assertIn("OraPayloadResponseRejectReason", ps)
        self.assertIn("el API rechazo", ps)

    def test_columnas_xml_sin_len_directo_y_por_tf_num(self):    # v1.2.4: error 8116 (LEN sobre xml) y busqueda por fila
        import re
        for destino in ("apiclient", "integraciones"):
            k = R.armar_kit(dict(destino=destino, por="TF_CHECK_NUM", numeros="11785"))
            todo = k["sql_antes"] + k["powershell"] + k["sql_despues"]
            self.assertIsNone(re.search(r"LEN\(\s*TF_(TRAMA_SAT|PAYLOAD_REQUEST)", todo))
            self.assertIn("TF_CHECK_NUM IN (N'11785')", k["sql_antes"])
        k = R.armar_kit(dict(destino="integraciones", por="TF_NUM", numeros="4"))
        self.assertIn("TF_NUM IN (N''4'')", k["powershell"])

    def test_en_el_centro_y_en_el_exe(self):
        import satcom_app
        import satcom_dashboard as D
        self.assertIn("reenvio_simphony.py", satcom_app.PROPIOS)
        m = [x for x in D.MODULOS if x["script"] == "reenvio_simphony.py"]
        self.assertEqual(len(m), 1)
        self.assertEqual(m[0]["grupo"], "reprocesar")


if __name__ == "__main__":
    unittest.main()
