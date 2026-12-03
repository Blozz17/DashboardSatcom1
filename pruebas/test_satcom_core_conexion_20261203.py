# -*- coding: utf-8 -*-
"""satcom_core 1.1 (03/12/2026): la conexión SQL robusta vive en el núcleo y la usan Reprocesador,
Simphony, Reemisión CR y la carga de logs. Se prueba con un pyodbc falso (sin servidor real)."""
import types
import unittest
from unittest import mock

import _base  # noqa: F401

import satcom_core as SC


class ErrorFalso(Exception):
    pass


class CnFalsa:
    def __init__(self, cadena):
        self.cadena, self.autocommit, self.timeout = cadena, True, 0


def pyodbc_falso(drivers, fallas=None):
    """fallas: driver -> texto del error que da ese driver."""
    vistos = []

    def connect(cadena, timeout=10, autocommit=True):
        vistos.append(cadena)
        for drv, msg in (fallas or {}).items():
            if "DRIVER={%s}" % drv in cadena:
                raise ErrorFalso(msg)
        cn = CnFalsa(cadena)
        cn.autocommit = autocommit
        return cn
    return types.SimpleNamespace(drivers=lambda: list(drivers), connect=connect, Error=ErrorFalso), vistos


C = {"servidor": "SRVPRUEBA", "win_auth": False, "usuario": "u", "clave": "p"}


class Conexion(unittest.TestCase):
    def setUp(self):
        SC._METODO_OK.clear()
        SC._DESCRIPCION.clear()

    def test_driver_mas_nuevo_primero_y_recuerda(self):
        falso, vistos = pyodbc_falso(["SQL Server", "ODBC Driver 17 for SQL Server", "ODBC Driver 18 for SQL Server"])
        with mock.patch.object(SC, "pyodbc", falso), mock.patch.object(SC, "pytds", None):
            cn = SC.conectar_sql(C, "sat_logging")
        self.assertIn("ODBC Driver 18", cn.cadena)
        self.assertIn("DATABASE=sat_logging", cn.cadena)
        self.assertTrue(cn.autocommit)
        self.assertEqual(cn.timeout, SC.TIMEOUT_CONSULTA_SEG)
        self.assertIn("ODBC Driver 18", SC.driver_en_uso("SRVPRUEBA"))

    def test_si_un_driver_falla_prueba_el_siguiente(self):
        falso, _ = pyodbc_falso(["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server"],
                                {"ODBC Driver 18 for SQL Server": "[IM002] driver dañado"})
        with mock.patch.object(SC, "pyodbc", falso), mock.patch.object(SC, "pytds", None):
            cn = SC.conectar_sql(C)
        self.assertIn("ODBC Driver 17", cn.cadena)

    def test_clave_mala_no_insiste(self):
        falso, vistos = pyodbc_falso(["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server"],
                                     {"ODBC Driver 18 for SQL Server": "Login failed for user (18456)"})
        with mock.patch.object(SC, "pyodbc", falso), mock.patch.object(SC, "pytds", None):
            with self.assertRaises(ErrorFalso):
                SC.conectar_sql(C)
        self.assertEqual(len(vistos), 1)

    def test_en_transaccion(self):
        falso, _ = pyodbc_falso(["ODBC Driver 17 for SQL Server"])
        with mock.patch.object(SC, "pyodbc", falso), mock.patch.object(SC, "pytds", None):
            cn = SC.conectar_sql(C, "fiscalDB", autocommit=False)
        self.assertFalse(cn.autocommit)

    def test_windows_no_manda_clave(self):
        falso, _ = pyodbc_falso(["ODBC Driver 17 for SQL Server"])
        with mock.patch.object(SC, "pyodbc", falso), mock.patch.object(SC, "pytds", None):
            cn = SC.conectar_sql(dict(C, win_auth=True))
        self.assertIn("Trusted_Connection=yes", cn.cadena)
        self.assertNotIn("PWD=", cn.cadena)


class Dsn(unittest.TestCase):
    def test_dsn_y_clave_entre_llaves(self):
        falso, _ = pyodbc_falso([])
        with mock.patch.object(SC, "pyodbc", falso):
            cn = SC.conectar_dsn("FiscalDB", "usr", "a;b}c")
        self.assertEqual(cn.cadena, "DSN=FiscalDB;UID=usr;PWD={a;b}}c};")
        self.assertFalse(cn.autocommit)

    def test_dsn_invalido(self):
        falso, _ = pyodbc_falso([])
        with mock.patch.object(SC, "pyodbc", falso):
            for malo in ("", "x;DRIVER=y", None):
                with self.assertRaises(ValueError):
                    SC.conectar_dsn(malo)


class LasHerramientasUsanElNucleo(unittest.TestCase):
    def test_reprocesador_es_el_mismo(self):
        import reprocesador_tramas as RP
        self.assertIs(RP.conectar_sql, SC.conectar_sql)
        self.assertIs(RP._METODO_OK, SC._METODO_OK)

    def test_simphony_en_transaccion_con_fiscaldb(self):
        import reprocesador_simphony as R
        with mock.patch.object(SC, "conectar_sql", return_value="cn") as m:
            self.assertEqual(R.conectar({"servidor": "S", "usuario": "u", "clave": "p", "win_auth": False}), "cn")
        c, base = m.call_args[0]
        self.assertEqual(base, "fiscalDB")
        self.assertEqual(m.call_args[1], {"autocommit": False})
        self.assertEqual(c["servidor"], "S")

    def test_reemision_dsn(self):
        import reemision_cr as R
        with mock.patch.object(SC, "conectar_dsn", return_value="cn") as m:
            self.assertEqual(R.conectar_sec({"motor": "dsn", "servidor": "FiscalDB", "usuario": "", "clave": ""}), "cn")
        self.assertEqual(m.call_args[0][0], "FiscalDB")


if __name__ == "__main__":
    unittest.main()
