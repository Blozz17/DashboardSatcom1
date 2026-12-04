# -*- coding: utf-8 -*-
"""04/12/2026, prueba en el CAPS de MARINA (Simphony CR) del .exe del 03/12:
- «Buscar en carpetas» se quedaba «No responde» y no entendía 001-00002-01-0000005217.
- El buscador del Centro no tenía mySatcom.config (en el CAPS la conexión está en el appsettings del Api Integraciones)
  y con «5217» mostraba archivos donde 5217 era parte de una hora (19.8685217).
- Swagger: «con problemas» por api/Version 404 aunque probarconexion daba 200.
- Botones cortados («el camino de lo sele») y cabeceras cortadas.
Nuevo: Traer problemas de fiscalDB, Salud de fiscalDB (tasa, tendencia, proyección), CSV, país por fiscalDB."""
import csv
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import reprocesador_simphony as R
import estado_documento as ED
import diagnostico_mysatcom as DM

REQ = ('<Requerimiento><InformacionAdicional><Campo><Descripcion>CHECKNUMBER</Descripcion><Valor>28539</Valor></Campo>'
       '<Campo><Descripcion>Timestamp</Descripcion><Valor>2026-11-28T09:32:19.8685217-06:00</Valor></Campo>'
       '</InformacionAdicional><Codigo>%s</Codigo><NumeroDocumento>%s</NumeroDocumento><Establecimiento>001</Establecimiento>'
       '<Punto>00002</Punto><Pais>506</Pais></Requerimiento>')


class Carpetas(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.d = os.path.join(self.t, "NoAuthorizedRequerimientosSAT")
        os.makedirs(self.d)
        for i, (cod, num) in enumerate((("01", "0000005217"), ("04", "0000005217"), ("01", "0000009999"))):
            with open(os.path.join(self.d, "RequerimientoSATSec_%d.xml" % i), "w", encoding="utf-8") as f:
                f.write(REQ % (cod, num))
        self.rutas = [("NoAuthorized", self.d)]

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def test_serie_con_tipo(self):
        r = R.escanear(self.rutas, "001-00002-01-0000005217")
        self.assertEqual([x["archivo"] for x in r], ["RequerimientoSATSec_0.xml"])
        self.assertEqual(r[0]["como"], "numero y serie")
        self.assertEqual(len(R.escanear(self.rutas, "00100002040000005217")), 1)

    def test_numero_no_sale_en_la_hora(self):
        r = R.escanear(self.rutas, "8685217")                 # solo está dentro del Timestamp
        self.assertEqual(r, [])

    def test_tope_resumen_y_parar(self):
        res = {}
        R.escanear(self.rutas, "", max_archivos=2, resumen=res)
        self.assertEqual((res["revisados"], res["total"], res["tope"]), (2, 3, True))
        res = {}
        self.assertEqual(R.escanear(self.rutas, "", parar=lambda: True, resumen=res), [])
        self.assertTrue(res["cortado"])

    def test_avance(self):
        vistos = []
        R.escanear(self.rutas, "", avisar=lambda i, n: vistos.append((i, n)))
        self.assertEqual(vistos[0], (0, 3))


class Swagger(unittest.TestCase):
    def test_version_404_no_es_problema(self):
        resp = {"api/Version": (404, ""), "api/Harmony/probarconexion": (200, "Exito")}
        with mock.patch.object(R, "http", lambda m, u, **k: resp[u.split("8098/")[1]]):
            ok, t = R.probar_api("http://localhost:8098/")
        self.assertTrue(ok)
        self.assertIn("normal", t)

    def test_probarconexion_mal_si_es_problema(self):
        with mock.patch.object(R, "http", lambda m, u, **k: (500, "x")):
            self.assertFalse(R.probar_api("http://localhost:8098/")[0])


class _Cur:
    def __init__(self, resp):
        self.resp, self.sql = resp, []

    def execute(self, sql, p=()):
        self.sql.append(sql)
        for clave, filas in self.resp:
            if clave in sql:
                if isinstance(filas, Exception):
                    raise filas
                self.r = filas
                return
        self.r = []

    def fetchall(self):
        return self.r

    def fetchone(self):
        return self.r[0] if self.r else None


class _Cn:
    def __init__(self, resp):
        self.c = _Cur(resp)

    def cursor(self):
        return self.c

    def rollback(self):
        pass


class FiscalDB(unittest.TestCase):
    def test_traer_problemas(self):
        cn = _Cn([("TF_FECHA_RECEPCION >=", [(10, "811", "001-00002-0000005217", 0, "Rechazado"),
                                             (11, "812", "001-00002-0000005218", 1, None)])])
        p = R.problemas_fiscaldb(cn)
        self.assertEqual([x["tf_num"] for x in p], [10, 11])
        self.assertIn("Rechazado 1", R.resumen_problemas(p))
        self.assertIn("TF_ESTADO 1 1", R.resumen_problemas(p))
        self.assertTrue(all(s.lstrip().upper().startswith("SELECT") for s in cn.c.sql))

    def test_traer_problemas_sin_columnas_nuevas(self):
        cn = _Cn([("TF_FECHA_RECEPCION >=", RuntimeError("Invalid column")), ("TF_ESTADO IN (1, -1, 6)", [(5, "1", "x", 1, None)])])
        self.assertEqual(R.problemas_fiscaldb(cn)[0]["tf_num"], 5)

    def test_pais_por_clave(self):
        self.assertEqual(R.pais_de_bd(_Cn([("LEN(TF_CLAVE_ACCESO) = 50", [("506" + "0" * 47,)])])), 506)
        self.assertEqual(R.pais_de_bd(_Cn([("LEN(TF_CLAVE_ACCESO)", []), ("TF_TRAMA_SAT", [("<Requerimiento><Pais>57</Pais>",)])])), 57)
        self.assertIsNone(R.pais_de_bd(_Cn([("LEN", RuntimeError("x"))])))

    def test_salud_marina(self):
        filas = [("Autorizado", 300, 310, 1300), ("Rechazado", 6, 2, 20), ("En proceso del Autorizador", 30, 25, 120),
                 ("Error Envio Autorizador", 1, 0, 1)]
        s = R.evaluar_salud(filas)
        self.assertEqual(s["malos_7"], 7)
        self.assertTrue(s["sube"])
        self.assertEqual(s["tono"], "bad")                      # 300/337 autorizado en 7 días
        self.assertEqual(s["proyeccion_30"], round(37 / 7.0 * 30))
        self.assertIn("SUBE", " ".join(s["lineas"]))
        self.assertIn("Siguiente paso", s["lineas"][-1])

    def test_salud_todo_bien(self):
        s = R.evaluar_salud([("Autorizado", 100, 100, 400)])
        self.assertEqual((s["tono"], s["tasa_7"], s["proyeccion_30"]), ("ok", 100.0, 0))

    def test_salud_sin_columna(self):
        self.assertIsNone(R.salud_fiscaldb(_Cn([("TF_ESTADO_COMPROBANTE", RuntimeError("x"))])))

    def test_csv(self):
        t = tempfile.mkdtemp()
        try:
            ruta = R.exportar_diagnostico([{"entrada": "5217", "estado_comprobante": "Rechazado", "camino": "REPROCESAR",
                                            "motivo": "ver el portal"}], os.path.join(t, "x", "d.csv"))
            with open(ruta, encoding="utf-8-sig") as f:
                filas = list(csv.reader(f, delimiter=";"))
            self.assertEqual(filas[0][4], "estado_comprobante")
            self.assertEqual(filas[1][4], "Rechazado")
        finally:
            shutil.rmtree(t, ignore_errors=True)


class Buscador(unittest.TestCase):
    def test_conexion_del_appsettings(self):
        t = tempfile.mkdtemp()
        try:
            ruta = os.path.join(t, "appsettings.json")
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump({"MySatcomConfig": {"CadenaConexionBDD": "Data Source=POS-X\\SQLEXPRESS;Initial Catalog=fiscalDB;"
                                                                    "Integrated Security=True"}}, f)
            c = ED.conexion_api_integraciones((os.path.join(t, "no.json"), ruta))
            self.assertEqual((c["servidor"], c["base"], c["win_auth"]), ("POS-X\\SQLEXPRESS", "fiscalDB", True))
            self.assertIsNone(ED.conexion_api_integraciones((os.path.join(t, "no.json"),)))
        finally:
            shutil.rmtree(t, ignore_errors=True)

    def test_sin_config_usa_appsettings(self):
        import flip_rx as FR
        with mock.patch.object(FR, "config_por_defecto", lambda: ""), \
                mock.patch.object(ED, "conexion_api_integraciones", lambda: {"servidor": "S", "base": "fiscalDB"}):
            self.assertTrue(callable(ED.consultor_de_config()))
        with mock.patch.object(FR, "config_por_defecto", lambda: ""), \
                mock.patch.object(ED, "conexion_api_integraciones", lambda: None):
            with self.assertRaises(ValueError):
                ED.consultor_de_config()

    def test_simphony_por_serie(self):
        filas = [(10, "28539", "001-00002-0000005217", 0, 0, None, "Rechazado", "506" + "1" * 47, "01"),
                 (11, "28540", "001-00002-0000005217", 0, 0, None, "Autorizado", "506" + "2" * 47, "04")]
        cols = ["TF_NUM", "TF_CHECK_NUM", "TF_NUMERO_DOCUMENTO", "TF_ESTADO", "TF_NUMERO_REPROCESOS", "TF_MENSAJE",
                "TF_ESTADO_COMPROBANTE", "TF_CLAVE_ACCESO", "TF_TIPO_DOCUMENTO"]

        def consultar(sql, p=()):
            if "TF_CLAVE_ACCESO = ?" in sql:
                return cols, [f for f in filas if f[7] == p[0]]
            if "TF_TIPO_DOCUMENTO" in sql:
                return cols, [f for f in filas if f[2].endswith(p[1].lstrip("%"))]
            return cols, []
        r = ED.en_simphony(consultar, {"numero": "001-00002-01-0000005217"})
        self.assertEqual([f["tf_num"] for f in r], [10])
        r = ED.en_simphony(consultar, {"numero": "506" + "2" * 47})
        self.assertEqual([f["tf_num"] for f in r], [11])


class Dashboard(unittest.TestCase):
    def test_numero_no_sale_en_la_hora(self):
        import satcom_dashboard as SD
        self.assertEqual(SD._como_simphony("8685217", REQ % ("01", "0000005217"), "x.xml"), "")
        self.assertTrue(SD._como_simphony("5217", REQ % ("01", "0000005217"), "x.xml"))
        self.assertEqual(SD._como_simphony("001-00002-01-0000005217", REQ % ("01", "0000005217"), "x.xml"), "numero y serie")


class Diagnostico(unittest.TestCase):
    def test_reproceso_trae_estado_comprobante(self):
        s = DM.sql_reproceso_fiscaldb(["001-00002-0000005217"])
        self.assertIn("TF_ESTADO_COMPROBANTE", s)
        self.assertIn("Reemision CR", s)
        s.encode("ascii")


class Interfaz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("sin PySide6")
        cls.app = QApplication.instance() or QApplication([])

    def test_fila_larga_baja_de_linea_y_no_corta(self):
        from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget
        import satcom_theme as ST
        w = QWidget()
        v = QVBoxLayout(w)
        fila = QHBoxLayout()
        botones = [QPushButton("Ejecutar el camino de lo seleccionado %d" % i) for i in range(8)]
        for b in botones:
            fila.addWidget(b)
        fila.addStretch(1)
        v.addLayout(fila)
        corta = QHBoxLayout()
        corta.addWidget(QPushButton("A"))
        v.addLayout(corta)
        self.assertEqual(ST.envolver_filas(w), 1)
        self.assertEqual(ST.envolver_filas(w), 0)                     # ya cambiada: no se repite
        w.resize(700, 600)
        w.show()
        self.app.processEvents()
        for b in botones:
            self.assertGreaterEqual(b.width(), b.sizeHint().width())
        self.assertGreater(len({b.y() for b in botones}), 1)          # bajó de línea
        w.close()

    def test_cabeceras_completas(self):
        from PySide6.QtWidgets import QTableWidget
        import satcom_theme as ST
        t = QTableWidget(0, 2)
        t.setHorizontalHeaderLabels(["estado_comprobante", "x"])
        ST.cabeceras_completas(t)
        fm = t.horizontalHeader().fontMetrics()
        self.assertGreaterEqual(t.horizontalHeader().sectionSize(0), fm.horizontalAdvance("estado_comprobante"))


if __name__ == "__main__":
    unittest.main()
