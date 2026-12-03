# -*- coding: utf-8 -*-
"""Reprocesador 2.7: poner el secuencial no se cuelga si la fila está bloqueada (caso Metrotel).
Se extraen solo las funciones necesarias (el módulo completo necesita PySide) y se prueban con
una conexión simulada que responde el error 1222 de SQL Server."""
import ast
import os
import re
import unittest
from datetime import datetime

import _base  # noqa: F401

RUTA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reprocesador_tramas.py")
NOMBRES = {"TIMEOUT_CONSULTA_SEG", "ESPERA_BLOQUEO_MS", "TIMEOUT_API_SEG", "BloqueoSQL", "es_bloqueo",
           "quien_bloquea", "mensaje_bloqueo", "asignar_secuencial", "crear_copia_secuenciales", "mensaje_sql",
           "desofuscar_config", "url_api_desde_config", "URL_DEFAULT",
           "ofuscar_config", "sin_numero_fiscal", "restaurar_secuenciales"}


def cargar(estado):
    arbol = ast.parse(open(RUTA, encoding="utf-8").read())
    partes = []
    for n in arbol.body:
        nombre = getattr(n, "name", None) or (n.targets[0].id if isinstance(n, ast.Assign)
                                              and isinstance(n.targets[0], ast.Name) else None)
        if nombre in NOMBRES:
            partes.append(n)
    import base64, binascii, urllib.parse
    import json
    ns = {"json": json, "re": re, "base64": base64, "binascii": binascii, "urllib": urllib, "datetime": datetime, "_candado": lambda a: None,
          "_q": lambda x: "[%s]" % x, "_qtabla": lambda t: t, "_a_siguiente": lambda info, v: v}

    def conectar_sql(c, base):
        return Conexion(estado)

    def consultar(c, base, sql, params=()):
        estado["consultas"].append(sql)
        return [], estado.get("sesiones", [])
    ns.update(conectar_sql=conectar_sql, consultar=consultar)
    exec(compile(ast.Module(body=partes, type_ignores=[]), RUTA, "exec"), ns)
    return ns


class Cursor:
    def __init__(self, est):
        self.est, self.rowcount = est, 1

    def execute(self, sql, params=()):
        self.est["sql"].append(sql)
        if "WITH (UPDLOCK)" in sql or "INTO" in sql or sql.lstrip().startswith("UPDATE t SET"):
            if not any("LOCK_TIMEOUT" in s for s in self.est["sql"]):
                raise AssertionError("se pidió el bloqueo sin SET LOCK_TIMEOUT: así se colgaba")
            raise Exception("[42000] [Microsoft][ODBC Driver 17 for SQL Server][SQL Server]"
                            "Lock request time out period exceeded. (1222)")


class Conexion:
    def __init__(self, est):
        self.est, self.autocommit = est, True

    def cursor(self):
        return Cursor(self.est)

    def commit(self):
        self.est["commit"] = True

    def rollback(self):
        self.est["rollback"] = True

    def close(self):
        pass


INFO = {"llave": "ed_id", "valor": "ed_num_siguiente", "extras": [], "desfase": 0}


class Bloqueo(unittest.TestCase):
    def setUp(self):
        self.est = {"sql": [], "consultas": [],
                    "sesiones": [(77, "Microsoft SQL Server Management Studio - Query", "SRV-HOTEL", "sa",
                                  datetime(2026, 11, 27, 9, 15, 0), "sleeping", 1)]}
        self.ns = cargar(self.est)

    def test_asignar_no_se_cuelga_y_dice_quien(self):
        with self.assertRaises(self.ns["BloqueoSQL"]) as cm:
            self.ns["asignar_secuencial"]({}, "sat_catalogo", "dbo.sc_emisor_documento", INFO, 5, 100)
        msg = self.ns["mensaje_sql"](cm.exception)
        self.assertIn("sesión 77", msg)
        self.assertIn("transacción abierta", msg)
        self.assertIn("COMMIT o ROLLBACK", msg)
        self.assertIn("No se cambió nada", msg)
        self.assertTrue(self.est.get("rollback"))
        self.assertFalse(self.est.get("commit"))
        self.assertIn("SET LOCK_TIMEOUT 15000", self.est["sql"][0])

    def test_copia_tampoco_se_cuelga(self):
        with self.assertRaises(self.ns["BloqueoSQL"]):
            self.ns["crear_copia_secuenciales"]({}, "sat_catalogo", "dbo.sc_emisor_documento")

    def test_sin_sesiones_pide_reintentar(self):
        self.est["sesiones"] = []
        with self.assertRaises(self.ns["BloqueoSQL"]) as cm:
            self.ns["asignar_secuencial"]({}, "sat_catalogo", "dbo.t", INFO, 5, 100)
        self.assertIn("vuelve a intentar", str(cm.exception))

    def test_reconoce_errores(self):
        es = self.ns["es_bloqueo"]
        self.assertTrue(es("Lock request time out period exceeded. (1222)"))
        self.assertTrue(es("Se superó el tiempo de espera de la solicitud de bloqueo. (1222)"))
        self.assertTrue(es("[HYT00] Query timeout expired"))
        self.assertFalse(es("Login failed for user 'sa'. (18456)"))


class CredencialesConfig(unittest.TestCase):
    """2.8: Configurar se llena con UsuarioAPI / ClaveAPI / ApiUrl del mySatcom.config."""
    def setUp(self):
        self.ns = cargar({"sql": [], "consultas": []})

    def test_usuario_tipo_permisos(self):
        import base64
        ofus = base64.b64encode("".join(c + "01"[i % 2] for i, c in enumerate("satcom&ADMIN")).encode()).decode()
        self.assertEqual(self.ns["desofuscar_config"](ofus), "satcom&ADMIN")
        self.assertEqual(self.ns["desofuscar_config"]("czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x"), "satcom&ADMIN")

    def test_texto_plano_queda_igual(self):
        self.assertEqual(self.ns["desofuscar_config"]("apiuser"), "apiuser")

    def test_url_del_config(self):
        u = self.ns["url_api_desde_config"]("http://localhost:9010/", "http://localhost:9040/api/flip/integracion/procesar")
        self.assertEqual(u, "http://localhost:9010/api/flip/integracion/procesar")


class Version29(unittest.TestCase):
    """2.9, probado en el lab: FLIP exige Basic con credenciales ofuscadas; 200 con FiscalFolioNo '--' no emitió."""
    def setUp(self):
        self.est = {"sql": [], "consultas": [], "sesiones": []}
        self.ns = cargar(self.est)

    def test_ofuscar_igual_al_config(self):
        self.assertEqual(self.ns["ofuscar_config"]("satcom&ADMIN"), "czBhMXQwYzFvMG0xJjBBMUQwTTFJME4x")

    def test_no_ofusca_dos_veces(self):
        o = self.ns["ofuscar_config"]("serviciossat2&SCOL")
        self.assertEqual(self.ns["ofuscar_config"](o), o)
        self.assertEqual(self.ns["desofuscar_config"](o), "serviciossat2&SCOL")

    def test_200_sin_numero_fiscal(self):
        f = self.ns["sin_numero_fiscal"]
        self.assertIn("no emitió", f('{"FiscalFolioNo": "--", "Mensaje": "Secuencial no configurado"}'))
        self.assertIn("Secuencial no configurado", f('{"FiscalFolioNo": "--", "Mensaje": "Secuencial no configurado"}'))
        self.assertIn("no emitió", f("Proceso OK. Número Fiscal: --"))
        self.assertEqual(f('{"FiscalFolioNo": "001-FE-01-FE150001"}'), "")
        self.assertEqual(f("OK"), "")                # sin el campo no se puede saber: no se marca

    def test_restaurar_con_espera_acotada(self):
        info = {"llave": "ed_id", "valor": "ed_num_siguiente", "extras": []}
        with self.assertRaises(self.ns["BloqueoSQL"]):
            self.ns["restaurar_secuenciales"]({}, "sat_catalogo", "dbo.t", "dbo.t_BK", info,
                                              [{"llave": 43, "ahora": 150002}])
        self.assertIn("SET LOCK_TIMEOUT", self.est["sql"][0])


if __name__ == "__main__":
    unittest.main()
