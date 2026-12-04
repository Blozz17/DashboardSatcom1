# -*- coding: utf-8 -*-
"""04/12/2026: Centro de control que decide (pedido de Julian, auditoría de PM): Índice de salud 0-100, alerta temprana
(proyección a 30 días, rechazos fuera de lo normal, mañana atascados, resoluciones por vencer), «¿Qué pasa si…?»
y «Qué hacer hoy» con el botón de la herramienta. pulso_centro.py solo lee; aquí con datos inventados."""
import os
import unittest
from datetime import datetime, timedelta
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _base  # noqa: F401
import pulso_centro as PC

AHORA = datetime.now().replace(microsecond=0)


def _iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%S")


def seg_de(corridas, vistos):
    """corridas: [(dias_atras, [llaves])]; vistos: {llave: (dias_desde_primera, info)}."""
    return {"corridas": [{"carpeta": "x%d" % i, "fecha": _iso(AHORA - timedelta(days=d)), "llaves": ll}
                         for i, (d, ll) in enumerate(corridas)],
            "vistos": {k: {"primera": _iso(AHORA - timedelta(days=d)), "ultima": _iso(AHORA), "info": i}
                       for k, (d, i) in vistos.items()}}


VISTOS = {"a": (5, {"numero": "FE1", "pais": "CO", "accion": "mismo"}),
          "b": (2, {"numero": "001-00002-01-0000005217", "pais": "CR", "accion": "reemision_cr"}),
          "c": (0, {"numero": "FE3", "pais": "CO", "accion": "opera"}),
          "d": (0, {"numero": "34250", "pais": "BO", "accion": "revisar"}),
          "v": (0, {"tipo": "POR VENCER", "serie": "FE"})}
SUBE = seg_de([(6, ["a"]), (3, ["a", "b"]), (0, ["a", "b", "c", "d", "v"])], VISTOS)
HOY = AHORA.strftime("%Y-%m-%d")
R_HOY = {"hoy": True, "total": 5, "urgentes": [], "informe": "x", "fecha": AHORA}


class Datos(unittest.TestCase):
    def test_actuales_y_ritmo(self):
        self.assertEqual(len(PC.actuales(SUBE)), 5)
        rt = PC.ritmo(SUBE)
        self.assertAlmostEqual(rt["entran"], 4 / 6.0, places=2)          # b, c, d, v en 6 días
        self.assertEqual(rt["salen"], 0)
        self.assertEqual(PC.ritmo(seg_de([(0, ["a"])], VISTOS)), {})
        self.assertEqual(PC.ritmo({}), {})

    def test_desglose_filtra_pais_y_sin_avisos(self):
        self.assertEqual(sum(PC.desglose(SUBE).values()), 4)
        self.assertEqual(PC.desglose(SUBE, "CO"), {("CO", "mismo"): 1, ("CO", "opera"): 1})
        self.assertEqual(PC.paises_presentes(SUBE), ["BO", "CO", "CR"])

    def test_anomalia_de_hotel(self):
        dias = [(AHORA - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 5)]
        radar = [{"hotel": "HRSJ", "dia": d, "rech": 1} for d in dias] + [{"hotel": "HRSJ", "dia": HOY, "rech": 9},
                                                                          {"hotel": "OK", "dia": HOY, "rech": 1},
                                                                          {"hotel": "OK", "dia": dias[0], "rech": 1},
                                                                          {"hotel": "OK", "dia": dias[1], "rech": 2}]
        an = PC.anomalias(radar)
        self.assertEqual([a["hotel"] for a in an], ["HRSJ"])
        self.assertEqual(PC.anomalias([{"hotel": "N", "dia": HOY, "rech": 2}])[0]["media"], 0.0)


class Indice(unittest.TestCase):
    def test_sin_revision(self):
        i = PC.indice_salud({}, {})
        self.assertTrue(i["sin_datos"])
        self.assertEqual(i["tono"], "muted")

    def test_todo_al_dia(self):
        i = PC.indice_salud(R_HOY, seg_de([(1, []), (0, [])], {}))
        self.assertEqual((i["puntaje"], i["tono"], i["titulo"]), (100, "ok", "Al día"))

    def test_resta_por_cada_cosa(self):
        r = dict(R_HOY, urgentes=["FE: rango AGOTADO"])
        i = PC.indice_salud(r, SUBE, hoteles=[{"hotel": "X", "dias": -3, "tono": "bad"}])
        nombres = [c[0] for c in i["componentes"]]
        self.assertEqual(nombres[:4], ["Dejó de facturar", "Atascados", "Pendientes", "Tendencia"])
        self.assertEqual(i["puntaje"], 100 - 35 - 4 - 4 - 10)
        self.assertEqual(i["tono"], "bad")

    def test_revision_vieja_resta(self):
        i = PC.indice_salud(dict(R_HOY, hoy=False), seg_de([(0, [])], {}))
        self.assertEqual(i["puntaje"], 95)


class Alerta(unittest.TestCase):
    def test_proyeccion(self):
        p = PC.proyeccion(SUBE)
        self.assertEqual(p["hoy"], 4)
        self.assertEqual(p["en_n"], round(4 + (4 / 6.0) * 30))

    def test_alertas_ordenadas(self):
        hot = [{"hotel": "MARINA", "dias": 20, "tono": "warn", "vence": "2026-12-24"},
               {"hotel": "LEJOS", "dias": 90, "tono": "ok"}]
        a = PC.alertas_tempranas(dict(R_HOY, urgentes=["FE: firma VENCIDA"]), SUBE, [], hot)
        textos = " | ".join(t for _, t in a)
        self.assertIn("Si sigue así, en 30 días", textos)
        self.assertIn("Mañana 1 documento(s)", textos)                     # «b» lleva 2 días
        self.assertIn("001-00002-01-0000005217", textos)
        self.assertIn("MARINA: la resolución vence en 20", textos)
        self.assertNotIn("LEJOS", textos)
        self.assertEqual([t for t, _ in a], sorted([t for t, _ in a], key=lambda x: {"bad": 0, "warn": 1}[x]))

    def test_nada_que_alertar(self):
        self.assertEqual(PC.alertas_tempranas(R_HOY, seg_de([(1, []), (0, [])], {})), [])


class QuePasaSi(unittest.TestCase):
    def test_baja_a_cero(self):
        s = PC.simular(10, 1, 3)
        self.assertEqual(s["dias_a_cero"], 5)
        self.assertEqual(s["serie"][:3], [8, 6, 4])
        self.assertIn("cero en 5", s["texto"])

    def test_no_baja(self):
        s = PC.simular(10, 3, 2)
        self.assertIsNone(s["dias_a_cero"])
        self.assertEqual(s["en_n"], 40)
        self.assertIn("más de 3 por día", s["texto"])

    def test_ya_en_cero(self):
        self.assertEqual(PC.simular(0, 0, 1)["dias_a_cero"], 0)


class SiguienteAccion(unittest.TestCase):
    def test_orden_y_herramienta(self):
        a = PC.siguientes_acciones(R_HOY, SUBE)
        self.assertEqual([x["clave"] for x in a], ["pendientes", "pendientes", "reemision_cr", "pendientes", "brujula"])
        self.assertIn("atascados", a[0]["texto"])
        self.assertIn("FE1", a[0]["texto"])

    def test_sin_revision_primero_revisar(self):
        a = PC.siguientes_acciones({}, {})
        self.assertEqual(a[0]["clave"], "__revisar__")

    def test_vencido_primero(self):
        a = PC.siguientes_acciones(dict(R_HOY, urgentes=["FE: rango AGOTADO"]), SUBE)
        self.assertEqual((a[0]["clave"], a[0]["tono"]), ("diagnostico", "bad"))

    def test_todo_bien(self):
        self.assertEqual(PC.siguientes_acciones(R_HOY, seg_de([(0, [])], {}))[0]["texto"], "Nada pendiente. Todo al día.")

    def test_resumen_ejecutivo_sin_tablas(self):
        t = PC.resumen_ejecutivo(R_HOY, SUBE, cliente="HRSJ")
        self.assertIn("Índice de salud", t)
        self.assertIn("4 documento(s) pendientes", t)
        self.assertIn("Colombia 2", t)
        self.assertIn("Acciones para hoy", t)
        self.assertNotIn("|", t)


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("sin PySide6")
        import satcom_dashboard as D
        cls.D = D
        cls.bit = os.path.join(os.path.dirname(D.__file__), "bitacora.jsonl")
        cls.copia = open(cls.bit, "rb").read() if os.path.isfile(cls.bit) else None
        cls.antes = {k: os.environ.get(k) for k in ("SATCOM_PORTABLE", "SATCOM_DATOS")}
        os.environ["SATCOM_PORTABLE"], os.environ["SATCOM_DATOS"] = "1", _base.temporal()
        cls.app, cls.v = D.gui(carpeta=os.path.dirname(D.__file__), animar=False, ejecutar=False)

    @classmethod
    def tearDownClass(cls):
        cls.v.close()
        for k, x in cls.antes.items():
            if x is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = x
        if cls.copia is not None and open(cls.bit, "rb").read() != cls.copia:
            open(cls.bit, "wb").write(cls.copia)

    def test_pinta_indice_acciones_alertas_y_simulador(self):
        v = self.v
        v.hoy = R_HOY
        with mock.patch.object(self.D.RH, "_seguimiento_de", return_value=SUBE):
            v.pintar_pulso([], [])
        self.app.processEvents()
        self.assertEqual(v.kpi["salud"].numero, str(100 - 4 - 4 - 10))
        self.assertEqual(v.pulso_acciones.count(), 5)
        self.assertGreaterEqual(v.pulso_alertas.count(), 2)
        self.assertEqual(v.sim_pais.count(), 4)                            # Todos + BO, CO, CR
        v.sim_pais.setCurrentIndex(v.sim_pais.findData("CO"))
        self.assertIn("Colombia: 2 pendiente(s)", v.sim_texto.text())
        v.sim_ritmo.setValue(5)
        self.assertTrue(v._sim_tocado)
        self.assertIn("cero", v.sim_texto.text())
        self.assertEqual(v.sim_curva.inicio, 2)
        with mock.patch.object(self.D.RH, "_seguimiento_de", return_value=SUBE):
            v.pintar_pulso([], [])                                         # repintar no duplica ni pierde el país
        self.assertEqual(v.pulso_acciones.count(), 5)
        self.assertEqual(v.sim_pais.currentData(), "CO")
        self.assertEqual(v.sim_ritmo.value(), 5)

    def test_copiar_resumen(self):
        from PySide6.QtWidgets import QApplication
        v = self.v
        v._pulso = (R_HOY, SUBE, [], [])
        v.copiar_resumen_ejecutivo()
        self.assertIn("Índice de salud", QApplication.clipboard().text())


if __name__ == "__main__":
    unittest.main()
