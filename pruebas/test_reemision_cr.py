# -*- coding: utf-8 -*-
"""Reemisión Costa Rica (reemision_cr.py 1.3): Excel, consecutivos nuevos, clave, registro y DTO de la reemisión."""
import os
import re
import unittest
from datetime import datetime
from pathlib import Path

from _base import HERRAMIENTAS, temporal

import reemision_cr as R

CAB = ["IdReq", "Fecha", "Identificacion", "RazonSocial", "TipoDocumento", "NumeroComprobante", "Estado", "ClaveNumerica"]


def fila(idr, fecha, num, clave=None, estado="Rechazado"):
    clave = clave or ("50617112600310213279" + "0" + num + "3" + "57038156")[:50]
    return [idr, fecha, "3102253942", "CLIENTE SRL", "Factura electronica", num, estado, clave]


def clave_de(num, ced="003102132790"):
    return "506171126" + ced + num + "1" + "12345678"


FILAS = [
    ["ECODESARROLLO", "", "", "", "", "", "", ""],
    [""] * 8,
    CAB,
    ["269013320359610701", "46343", "3102253942", "GRUPO SRL", "Factura electronica", "00100010010000018333", "Rechazado",
     clave_de("00100010010000018333")],
    ["269013304661167011", "46327", "310247998", "OTRO SRL", "Factura electronica", "00100010010000018228", "Rechazado",
     clave_de("00100010010000018228")],
    [""] * 8,
    ["MARINA", "", "", "", "", "", "", ""],
    CAB,
    ["263013321431758221", "46344", "3102863742", "Marine SRL", "Factura electronica", "00100005010000013556", "Rechazado",
     clave_de("00100005010000013556", "003102332703")],
]

DTO = """<?xml version="1.0" encoding="utf-8"?>
<Requerimiento>
  <InformacionAdicional>
    <Campo id="9">
      <Descripcion>Timestamp</Descripcion>
      <Valor>2026-11-16T15:37:36.5374695-06:00</Valor>
    </Campo>
  </InformacionAdicional>
  <Codigo>01</Codigo>
  <NumeroDocumento>0000018333</NumeroDocumento>
  <FechaEmision>16/11/2026 15:37:31</FechaEmision>
  <EstadoComprobante>Rechazado</EstadoComprobante>
  <ClaveAcceso>50617112600310213279000100010010000018333357038156</ClaveAcceso>
  <NumeroAutorizacion>50617112600310213279000100010010000018333357038156</NumeroAutorizacion>
  <FechaAutorizacion>16/11/2026 15:40:00</FechaAutorizacion>
  <IdRequerimiento>269013320359610701</IdRequerimiento>
  <Pais>CostaRica</Pais>
  <Establecimiento>001</Establecimiento>
  <Punto>00010</Punto>
</Requerimiento>
"""


class TestClaveYConsecutivo(unittest.TestCase):
    def test_partes(self):
        p = R.partes_numero("00100010010000018333")
        self.assertEqual((p["sucursal"], p["terminal"], p["tipo"], p["consecutivo"]), ("001", "00010", "01", 18333))
        self.assertIsNone(R.partes_numero("1.00100010010000E+19"))
        self.assertEqual(R.armar_numero("1", "10", "1", 18400), "00100010010000018400")

    def test_clave_nueva(self):
        c = R.armar_clave("3102132790", "00100010010000018400", datetime(2026, 11, 30, 10, 0), seguridad="00000001")
        self.assertEqual(len(c), 50)
        self.assertEqual(c, "506301126003102132790" + "00100010010000018400" + "1" + "00000001")
        pc = R.partes_clave(c)
        self.assertEqual((pc["cedula"], pc["numero"], pc["situacion"], pc["seguridad"]),
                         ("003102132790", "00100010010000018400", "1", "00000001"))
        self.assertEqual(len(R.armar_clave("3102132790", "00100010010000018400", datetime(2026, 11, 30))), 50)
        with self.assertRaises(ValueError):
            R.armar_clave("3102132790", "123", datetime(2026, 11, 30))


class TestExcel(unittest.TestCase):
    def test_bloques_y_series(self):
        comps = R.leer_filas(FILAS)
        self.assertEqual(len(comps), 3)
        self.assertEqual([c.grupo for c in comps], ["ECODESARROLLO", "ECODESARROLLO", "MARINA"])
        self.assertTrue(all(c.ok for c in comps), [c.problemas for c in comps])
        self.assertEqual(comps[0].fecha, "17/11/2026")                  # número de serie de Excel
        ss = R.series(comps)
        self.assertEqual([R.clave_serie_corta(s) for s in ss], ["001-00010-01", "001-00005-01"])
        self.assertEqual(len(ss[("003102132790", "001", "00010", "01")]), 2)

    def test_problemas(self):
        filas = [CAB,
                 ["1", "", "", "", "", "00100010010000018333", "Rechazado", clave_de("00100010010000018334")],
                 ["2", "", "", "", "", "00100010010000018335", "Aceptado", clave_de("00100010010000018335")],
                 ["3", "", "", "", "", "00100010010000018336", "Rechazado", clave_de("00100010010000018336")],
                 ["4", "", "", "", "", "00100010010000018336", "Rechazado", clave_de("00100010010000018336")],
                 ["5", "", "", "", "", "1.0010001001E+19", "Rechazado", clave_de("00100010010000018337")],
                 ["6", "", "", "", "", "00100010010000018338", "Procesando", clave_de("00100010010000018338")]]
        c = R.leer_filas(filas)
        self.assertIn("La clave trae el consecutivo", " ".join(c[0].problemas))
        self.assertIn("ya está aceptado", " ".join(c[1].problemas))
        self.assertTrue(c[2].ok)
        self.assertIn("Repetido", " ".join(c[3].problemas))
        self.assertIn("perdió dígitos", " ".join(c[4].problemas))
        self.assertTrue(c[5].ok and c[5].avisos)                       # no dice Rechazado: solo aviso
        self.assertEqual(sum(len(v) for v in R.series(c).values()), 2)


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.comps = R.leer_filas(FILAS)
        self.ahora = datetime(2026, 11, 30, 10, 0)

    def test_asigna_por_fecha(self):
        p = R.planear(self.comps, {"001-00010-01": 18400, "001-00005-01": 13600}, ahora=self.ahora)
        self.assertFalse(p["errores"] or p["faltan"])
        nuevos = {a.comp.id_req: a.numero_nuevo for a in p["asignaciones"]}
        self.assertEqual(nuevos["269013304661167011"], "00100010010000018400")     # el más viejo primero
        self.assertEqual(nuevos["269013320359610701"], "00100010010000018401")
        self.assertEqual(nuevos["263013321431758221"], "00100005010000013600")
        av = p["avance"][("003102132790", "001", "00010", "01")]
        self.assertEqual(av, (18400, 18401, 18402, 2))
        for a in p["asignaciones"]:
            pc = R.partes_clave(a.clave_nueva)
            self.assertEqual(pc["numero"], a.numero_nuevo)
            self.assertEqual(pc["cedula"], a.comp.cedula)
            self.assertEqual(pc["dia"] + pc["mes"] + pc["anio"], "301126")
        self.assertIn("siguiente libre = 18402", R.resumen(p))

    def test_falta_y_siguiente_viejo(self):
        p = R.planear(self.comps, {"001-00010-01": 18333}, ahora=self.ahora)
        self.assertTrue(p["errores"])
        self.assertEqual([R.clave_serie_corta(s) for s in p["faltan"]], ["001-00005-01"])
        self.assertFalse(p["asignaciones"])

    def test_registro_no_reutiliza(self):
        reg = os.path.join(temporal(), R.REGISTRO)
        p = R.planear(self.comps, {"001-00010-01": 18400, "001-00005-01": 13600}, ahora=self.ahora)
        R.registrar(reg, p, "plan")                                     # un plan no gasta números
        self.assertFalse(R.planear(self.comps, {"001-00010-01": 18400, "001-00005-01": 13600}, ahora=self.ahora,
                                   registro=reg)["errores"])
        R.registrar(reg, p, "produccion")
        p2 = R.planear(self.comps, {"001-00010-01": 18401, "001-00005-01": 13700}, ahora=self.ahora, registro=reg)
        self.assertTrue(any("ya se usaron" in e for e in p2["errores"]))
        p3 = R.planear(self.comps, {"001-00010-01": 18402, "001-00005-01": 13600}, ahora=self.ahora, registro=reg)
        self.assertEqual(len(p3["errores"]), 1)                          # solo choca la serie 00005


class TestDto(unittest.TestCase):
    def setUp(self):
        self.comps = R.leer_filas(FILAS)
        self.ahora = datetime(2026, 11, 30, 10, 5, 9)
        self.plan = R.planear(self.comps, {"001-00010-01": 18400, "001-00005-01": 13600}, ahora=self.ahora)
        self.asig = next(a for a in self.plan["asignaciones"] if a.comp.id_req == "269013320359610701")

    def test_dto_reemision(self):
        t, probs = R.dto_reemision(DTO, self.asig, self.ahora)
        self.assertEqual(probs, [])
        self.assertIn("<NumeroDocumento>0000018401</NumeroDocumento>", t)
        self.assertIn("<FechaEmision>30/11/2026 10:05:09</FechaEmision>", t)
        self.assertIn("<Valor>2026-11-30T10:05:09-06:00</Valor>", t)
        for tag in R.CAMPOS_AUTORIZACION + ["FechaAutorizacion"]:
            self.assertNotIn("<%s>" % tag, t)
        self.assertIn("<IdRequerimiento>269013320359610701</IdRequerimiento>", t)

    def test_dto_de_otra_serie(self):
        otro = DTO.replace("<Punto>00010</Punto>", "<Punto>00040</Punto>")
        _, probs = R.dto_reemision(otro, self.asig, self.ahora)
        self.assertTrue(any("El DTO es de" in p for p in probs))

    def test_preparar_lotes(self):
        dtos, sal = temporal(), temporal()
        orig = Path(dtos) / "Comprobante_269013320359610701.xml"
        orig.write_text(DTO, encoding="utf-8")
        r = R.preparar_dtos(self.plan, dtos, sal, ahora=self.ahora, aduana=False)
        self.assertEqual(len(r["listos"]), 1)
        self.assertEqual(len(r["sin_dto"]), 2)
        ruta = r["listos"][0][1]
        self.assertIn(os.path.join("01_PRODUCCION", "001-00010-01", "Lote_01"), str(ruta))
        self.assertEqual(r["testing"], [])                                # sin datos de testing no hay copia
        self.assertIn("0000018401", ruta.read_text(encoding="utf-8"))
        self.assertEqual(orig.read_text(encoding="utf-8"), DTO)            # el original no se toca
        self.assertTrue((r["raiz"] / "PLAN_reemision.csv").exists())
        self.assertTrue((r["raiz"] / "03_SIN_DTO.txt").exists())


class TestTesting(unittest.TestCase):
    def setUp(self):
        self.comps = R.leer_filas(FILAS)
        self.ahora = datetime(2026, 11, 30, 10, 5, 9)
        self.plan = R.planear(self.comps, {"001-00010-01": 18400, "001-00005-01": 13600}, ahora=self.ahora)

    def test_copia_testing(self):
        dtos, sal = temporal(), temporal()
        (Path(dtos) / "Comprobante_269013320359610701.xml").write_text(DTO, encoding="utf-8")
        datos = dict(R.TESTING_DEFECTO, Establecimiento="006", Punto="88888", RucEmisor="")
        r = R.preparar_dtos(self.plan, dtos, sal, ahora=self.ahora, aduana=False, testing=datos)
        prod = r["listos"][0][1].read_text(encoding="utf-8")
        test = r["testing"][0][1].read_text(encoding="utf-8")
        self.assertIn(os.path.join("01_TESTING", "001-00010-01", "Lote_01"), str(r["testing"][0][1]))
        self.assertIn("<NumeroDocumento>0000018401</NumeroDocumento>", prod)
        self.assertIn("<Establecimiento>001</Establecimiento>", prod)
        self.assertIn("<NumeroDocumento>0000000000</NumeroDocumento>", test)
        self.assertIn("<Establecimiento>006</Establecimiento>", test)
        self.assertIn("<Punto>88888</Punto>", test)
        self.assertNotIn("NumeroAutorizacion", test)
        self.assertTrue(r["avisos_testing"] == [])                       # RucEmisor vacío: no se toca ni se avisa

    def test_campo_que_falta_y_guardado(self):
        t, av = R.copia_testing(DTO, {"CodigoEmisor": "965"})
        self.assertEqual(t, DTO)
        self.assertTrue(av and "CodigoEmisor" in av[0])
        with self.assertRaises(ValueError):
            R.copia_testing(DTO, {"Punto": "<x>"})
        ruta = os.path.join(temporal(), R.CONFIG)
        R.guardar_testing({"Establecimiento": "006", "Punto": "88888"}, ruta)
        d = R.cargar_testing(ruta)
        self.assertEqual((d["Establecimiento"], d["Punto"], d["NumeroDocumento"]), ("006", "88888", ""))
        self.assertEqual(R.cargar_testing(os.path.join(temporal(), "no.json"))["NumeroDocumento"], "0000000000")


class _Cursor:
    def __init__(self, cn):
        self.cn, self.rowcount, self._r = cn, -1, []

    def execute(self, sql, params=()):
        self.cn.sql.append(sql)
        if sql.startswith("SELECT") and not params:                     # SQL genérico (DSN): todas las filas
            cols = [c.strip() for c in re.match(r"SELECT (.*) FROM", sql).group(1).split(",")]
            inv = {v: k for k, v in self.cn.mapa.items()}
            self._r = [tuple(f[inv.get(c, c)] for c in cols) for f in self.cn.filas]
        elif sql.startswith("SELECT"):
            tipo, est, pto = (int(x) for x in params)
            self._r = [tuple(f[c] for c in R.COLS_SEC) for f in self.cn.filas
                       if (int(f["CodigoTipo"]), int(f["Establecimiento"]), int(f["Punto"])) == (tipo, est, pto)]
        elif sql.startswith("UPDATE"):
            nuevo, id_, antes = params
            hit = [f for f in self.cn.filas if f["Id"] == id_ and f["Secuencia"] == antes]
            for f in hit:
                self.cn.pendiente[id_] = nuevo
            self.rowcount = len(hit)

    def fetchall(self):
        return self._r


class _Conexion:
    """fiscalDB.dbo.SECUENCIALES de mentira: los UPDATE quedan pendientes hasta commit."""
    def __init__(self, filas):
        self.filas, self.pendiente, self.sql, self.commits, self.rollbacks = filas, {}, [], 0, 0
        self.mapa = {}                                                    # columna lógica -> real (DSN)

    def cursor(self):
        return _Cursor(self)

    def commit(self):
        for f in self.filas:
            if f["Id"] in self.pendiente:
                f["Secuencia"] = self.pendiente[f["Id"]]
        self.pendiente, self.commits = {}, self.commits + 1

    def rollback(self):
        self.pendiente, self.rollbacks = {}, self.rollbacks + 1


def fila_sec(id_, ruc, punto, secuencia, tipo="01"):
    return dict(Id=id_, Tipo="FE", RucEmisor=ruc, CodigoTipo=tipo, Establecimiento="001", Punto=punto, Secuencia=secuencia,
                ValidarRangos=False, RangoInicioSecuencia=None, RangoFinSecuencia=None)


class TestSecuenciales(unittest.TestCase):
    def setUp(self):
        self.comps = R.leer_filas(FILAS)
        self.cn = _Conexion([fila_sec(1, "3102132790", "00010", 18399), fila_sec(2, "3102332703", "00005", 13599),
                             fila_sec(3, "3102132790", "00010", 500, tipo="04")])

    def plan(self, leidos):
        return R.planear(self.comps, {s: d["siguiente"] for s, d in leidos.items()}, ahora=datetime(2026, 11, 30, 10, 0))

    def test_leer_y_avanzar(self):
        leidos, err = R.leer_siguientes_sec(self.cn, list(R.series(self.comps)))
        self.assertEqual(err, [])
        self.assertEqual(sorted(d["siguiente"] for d in leidos.values()), [13600, 18400])
        p = self.plan(leidos)
        ens = R.avanzar_secuenciales(self.cn, p, ensayo=True)
        self.assertEqual([(h["antes"], h["despues"]) for h in ens], [(18399, 18401), (13599, 13600)])
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18399, 13599, 500])     # ensayo: nada cambia
        R.avanzar_secuenciales(self.cn, p, ensayo=False)
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18401, 13600, 500])
        nuevos = sorted(a.numero_nuevo for a in p["asignaciones"])
        self.assertEqual(nuevos[-1], "00100010010000018401")                               # = Secuencia final
        with self.assertRaises(R.ErrorSecuencial):                                          # no se avanza dos veces
            R.avanzar_secuenciales(self.cn, p, ensayo=False)
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18401, 13600, 500])

    def test_alguien_facturo_en_el_medio(self):
        leidos, _ = R.leer_siguientes_sec(self.cn, list(R.series(self.comps)))
        p = self.plan(leidos)
        self.cn.filas[1]["Secuencia"] = 13600                                              # el POS sacó uno
        with self.assertRaises(R.ErrorSecuencial):
            R.avanzar_secuenciales(self.cn, p, ensayo=False)
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18399, 13600, 500])      # todo o nada
        self.assertEqual(self.cn.commits, 0)

    def test_multiemisor_y_ambiguo(self):
        self.cn.filas.append(fila_sec(4, "3101999999", "00010", 77))
        leidos, err = R.leer_siguientes_sec(self.cn, list(R.series(self.comps)))
        self.assertEqual(err, [])                                                          # elige por cédula
        self.assertEqual(leidos[("003102132790", "001", "00010", "01")]["fila"]["Id"], 1)
        self.cn.filas.append(fila_sec(5, "3-102-332703", "00005", 9))
        leidos, err = R.leer_siguientes_sec(self.cn, list(R.series(self.comps)))
        self.assertTrue(err and "exactamente 1" in err[0])

    def test_plan_con_errores_no_avanza(self):
        p = R.planear(self.comps, {"001-00010-01": 18400}, ahora=datetime(2026, 11, 30))
        with self.assertRaises(R.ErrorSecuencial):
            R.avanzar_secuenciales(self.cn, p, ensayo=True)
        self.assertEqual(self.cn.sql, [])

    def test_sql(self):
        p = R.planear(self.comps, {"001-00010-01": 18400, "001-00005-01": 13600}, ahora=datetime(2026, 11, 30))
        sql = R.sql_avance(p)
        sql.encode("ascii")
        self.assertIn("SET Secuencia = 18401", sql)
        self.assertIn("AND Secuencia = 18399;", sql)
        self.assertEqual(sql.count("IF @@ROWCOUNT <> 1 BEGIN ROLLBACK;"), 2)
        self.assertEqual(sql.count("COMMIT;"), 1)
        with self.assertRaises(ValueError):
            R.sql_avance(R.planear(self.comps, {}, ahora=datetime(2026, 11, 30)))


class TestSecuencialDsn(unittest.TestCase):
    """v1.3: el Sybase del sender de Opera CR por DSN: SQL genérico, tabla y columnas configurables."""
    def setUp(self):
        self.comps = R.leer_filas(FILAS)
        filas = [fila_sec(1, "3102132790", "10", 18399), fila_sec(2, "3102332703", "5", 13599)]
        for f in filas:                                                 # Sybase: sin columnas de rango
            f["ValidarRangos"] = 1
            f["RangoFinSecuencia"] = None
        self.cn = _Conexion(filas)

    def test_leer_y_avanzar_por_dsn(self):
        cfg = R.config_sec({"motor": "dsn"})
        self.assertEqual(cfg["tabla"], "FiscalDB.SECUENCIALES")
        leidos, err = R.leer_siguientes_sec(self.cn, list(R.series(self.comps)), cfg=cfg)
        self.assertEqual(err, [])
        self.assertIn("FROM FiscalDB.SECUENCIALES", self.cn.sql[0])
        self.assertNotIn("TRY_CONVERT", " ".join(self.cn.sql))
        self.assertNotIn("WITH (", " ".join(self.cn.sql))
        p = R.planear(self.comps, {s: d["siguiente"] for s, d in leidos.items()}, ahora=datetime(2026, 12, 1))
        R.avanzar_secuenciales(self.cn, p, ensayo=True, cfg=cfg)
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18399, 13599])
        R.avanzar_secuenciales(self.cn, p, ensayo=False, cfg=cfg)
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18401, 13600])
        self.assertIn("UPDATE FiscalDB.SECUENCIALES SET Secuencia = ? WHERE Id = ? AND Secuencia = ?", self.cn.sql)

    def test_columnas_propias(self):
        self.cn.mapa = {"Secuencia": "SEC_ACTUAL", "Id": "SEC_ID"}
        cfg = R.config_sec({"motor": "dsn", "tabla": "FiscalDB.CONSECUTIVOS",
                            "columnas": {"Secuencia": "SEC_ACTUAL", "Id": "SEC_ID", "Tipo": "", "RucEmisor": ""}})
        leidos, err = R.leer_siguientes_sec(self.cn, list(R.series(self.comps)), cfg=cfg)
        self.assertEqual(err, [])
        self.assertTrue(self.cn.sql[0].startswith("SELECT SEC_ID, CodigoTipo"))
        self.assertIn("UPDATE FiscalDB.CONSECUTIVOS SET SEC_ACTUAL = ? WHERE SEC_ID = ? AND SEC_ACTUAL = ?", R._sql_update(cfg))
        for malo in ({"motor": "dsn", "tabla": "x; DROP TABLE y"}, {"columnas": {"Secuencia": ""}},
                     {"columnas": {"Id": "a b"}}):
            with self.assertRaises(ValueError):
                R.config_sec(malo)

    def test_sql_generico(self):
        p = R.planear(self.comps, {"001-00010-01": 18400, "001-00005-01": 13600}, ahora=datetime(2026, 12, 1))
        sql = R.sql_avance_generico(p, R.config_sec({"motor": "dsn"}))
        sql.encode("ascii")
        self.assertIn("UPDATE FiscalDB.SECUENCIALES SET Secuencia = 18401 WHERE CAST(CodigoTipo AS INT) = 1", sql)
        self.assertIn("AND Secuencia = 18399;", sql)
        self.assertNotIn("TRY_CONVERT", sql)
        self.assertIn("-- COMMIT;", sql)                                # el COMMIT lo decide quien lo corre

    def test_defecto_dsn(self):
        ruta = os.path.join(temporal(), R.CONFIG)
        c = R.cargar_conexion(ruta)
        self.assertEqual((c["motor"], c["servidor"]), ("dsn", "FiscalDB"))
        R.guardar_config("conexion", {"motor": "sqlserver", "servidor": "SRV1"}, ruta)
        self.assertEqual(R.cargar_conexion(ruta)["servidor"], "SRV1")


class TestEnElCentro(unittest.TestCase):
    def test_tarjeta_y_exe(self):
        leer = lambda n: open(os.path.join(HERRAMIENTAS, n), encoding="utf-8", errors="replace").read()
        self.assertIn('script="reemision_cr.py"', leer("satcom_dashboard.py"))
        self.assertIn('"reemision_cr.py"', leer("satcom_app.py"))
        self.assertIn("reemision_cr.py", leer("Construir exe.bat"))


if __name__ == "__main__":
    unittest.main()
