# -*- coding: utf-8 -*-
"""Reprocesador Simphony 1.15 (07/12/2026, Julian): «Configuración efectiva» del Api Integraciones. La pantalla
localhost:8099/configuraciones lee el appsettings.json; aqui se lee en solo lectura, sin mostrar claves, y se marcan
los valores que explican casos."""
import json
import os
import tempfile
import unittest

import _base  # noqa: F401
import reprocesador_simphony as R

CFG = {
    "TransactionServiceConfig": {"OidcUrl": "https://idm.ejemplo", "Username": "usuario_oracle", "Password": "SECRETO_TS"},
    "PortConfig": {"WebApiPort": 8098, "DashboardPort": 8099},
    "ProcesoControlIntegracionConfig": {"CheckIntervalMinutos": 240, "Webhook": {"Url": "https://hook.ejemplo", "Secret": "SECRETO_HOOK"}},
    "MySatcomConfig": {
        "Emisor": "SCOL", "TipoAPP": "Simphony", "CanalEnvio": "ApiClientV5", "UrlApiClient": "http://localhost:9040/",
        "UsuarioApiClient": "USR_OFUSCADO", "ClaveApiClient": "CLAVE_OFUSCADA", "BddUser": "sa", "BddPassword": "SECRETO_BD",
        "CadenaConexionBDD": "Data Source=JAM\\MSSQLSATCOM;Initial Catalog=fiscalDB;User ID=sa;Password=SECRETO_CADENA",
        "fiscalDBEntities": "Data Source=JAM\\MSSQLSATCOM;Initial Catalog=fiscalDB;User ID=sa;Password=SECRETO_ENT",
        "PasswordServicioExterno": "12345", "UserServicioExterno": "Restaunsa", "UrlTokenExterno": "", "UserToken": "",
        "AmbientePruebas": True, "ConsultarEstadoComprobante": True, "ReintentosConsultaComprobante": "12",
        "ConsultarEstadoComprobanteCada": "60", "EnviarPendientesCada": "1", "PurgarDatosBDD": "True",
        "TiempoRetencionBDD": "60", "HoraEjecucionPurgaBDD": "23", "PosEnviar": True, "EnvioSincrono": False,
        "WebService_NoProcessPayloads_Path": "NoAuthorizedPayloads"},
    "SyncOptions": {"Enabled": False, "ReplicationEnabled": True},
}
SECRETOS = ("SECRETO_TS", "SECRETO_HOOK", "USR_OFUSCADO", "CLAVE_OFUSCADA", "SECRETO_BD", "SECRETO_CADENA", "SECRETO_ENT",
            "usuario_oracle", "12345", "Restaunsa")


def _archivo(cfg=CFG):
    d = tempfile.mkdtemp()
    ruta = os.path.join(d, "appsettings.json")
    with open(ruta, "w", encoding="utf-8-sig") as f:
        json.dump(cfg, f)
    return ruta


class ConfigEfectiva(unittest.TestCase):
    def test_lee_todas_las_llaves_aplanadas(self):
        p = R.leer_config_api(_archivo())
        self.assertEqual(p["MySatcomConfig.CanalEnvio"], "ApiClientV5")
        self.assertEqual(p["ProcesoControlIntegracionConfig.Webhook.Secret"], "SECRETO_HOOK")
        self.assertEqual(p["PortConfig.WebApiPort"], 8098)

    def test_nunca_muestra_claves_ni_usuarios(self):
        t = R.texto_config_efectiva(_archivo())
        for s in SECRETOS:
            self.assertNotIn(s, t, s)
        self.assertIn("servidor JAM\\MSSQLSATCOM / base fiscalDB (usuario y clave ocultos)", t)
        self.assertIn("CanalEnvio = ApiClientV5", t)
        self.assertIn("WebService_NoProcessPayloads_Path = NoAuthorizedPayloads", t)

    def test_oculta_valor_con_credenciales_aunque_la_llave_no_lo_diga(self):
        self.assertEqual(R.valor_config_visible("MySatcomConfig.Algo", "http://u:p@host/"), "(oculto)")
        self.assertEqual(R.valor_config_visible("MySatcomConfig.UrlApiClient", "http://localhost:9040/"), "http://localhost:9040/")
        self.assertEqual(R.valor_config_visible("MySatcomConfig.UrlTokenExterno", ""), "(sin valor)")

    def test_contexto_para_otras_herramientas(self):
        c = R.contexto_api(_archivo())
        self.assertEqual((c["reintentos_consulta"], c["consultar_cada_min"], c["horas_consulta"]), (12, 60, 12.0))
        self.assertTrue(c["ambiente_pruebas"]); self.assertTrue(c["purgar_bdd"]); self.assertEqual(c["retencion_dias"], 60)
        self.assertEqual(R.contexto_api(os.path.join(tempfile.mkdtemp(), "no_existe.json")), {})

    def test_avisos_que_explican_casos(self):
        a = {k: (t, txt) for t, k, txt in R.alertas_config(R.leer_config_api(_archivo()))}
        self.assertEqual(a["AmbientePruebas"][0], "warn")
        self.assertIn("12 veces cada 60 min", a["ReintentosConsultaComprobante"][1])
        self.assertIn("60 días", a["PurgarDatosBDD"][1])
        self.assertIn("-1, 1 y 5", a["EnviarPendientesCada"][1])
        self.assertIn("SyncOptions", a)

    def test_avisos_graves(self):
        cfg = json.loads(json.dumps(CFG))
        m = cfg["MySatcomConfig"]
        m.update(ConsultarEstadoComprobante="False", PosEnviar=False, UrlApiClient="", AmbientePruebas=False, PurgarDatosBDD=False)
        a = {k: t for t, k, _ in R.alertas_config(R.leer_config_api(_archivo(cfg)))}
        self.assertEqual(a["ConsultarEstadoComprobante"], "bad")
        self.assertEqual(a["PosEnviar"], "bad")
        self.assertEqual(a["CanalEnvio"], "bad")
        self.assertNotIn("AmbientePruebas", a); self.assertNotIn("PurgarDatosBDD", a)

    def test_salud_usa_el_contexto(self):
        filas = [("Autorizado", 90, 80, 300), ("En proceso del Autorizador", 5, 2, 20)]
        sin = R.evaluar_salud(filas)
        con = R.evaluar_salud(filas, {"horas_consulta": 12.0, "reintentos_consulta": 12, "consultar_cada_min": 60})
        self.assertEqual(len(con["lineas"]), len(sin["lineas"]) + 1)
        self.assertTrue(any("12 veces cada 60 min" in l for l in con["lineas"]))

    def test_appsettings_con_comentarios(self):
        d = tempfile.mkdtemp(); ruta = os.path.join(d, "appsettings.json")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write('{\n  // comentario\n  "MySatcomConfig": {"CanalEnvio": "FTP"}\n}\n')
        self.assertEqual(R.contexto_api(ruta)["canal"], "FTP")


if __name__ == "__main__":
    unittest.main()
