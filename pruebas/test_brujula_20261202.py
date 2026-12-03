# -*- coding: utf-8 -*-
"""02/12/2026: «¿Qué hago con este rechazo?» (brujula.py 1.0): semáforo, país por el texto, herramienta y texto al cliente."""
import os
import sys
import unittest
from unittest import mock

import _base  # noqa: F401
import brujula as B
import pendientes as PN


class Separar(unittest.TestCase):
    def test_lineas_y_bloques(self):
        self.assertEqual(B.separar(""), [])
        self.assertEqual(B.separar("a\nb\na"), [("a", 2), ("b", 1)])
        self.assertEqual(B.separar("uno\ncontinúa\n\ndos"), [("uno continúa", 1), ("dos", 1)])


class Pais(unittest.TestCase):
    def test_pistas(self):
        self.assertEqual(B.pais_del_texto("Regla: FAD09a, Rechazo: fecha"), "CO")
        self.assertEqual(B.pais_del_texto("Hacienda: clave numérica inválida"), "CR")
        self.assertEqual(B.pais_del_texto("SIN 904 OBSERVADA, CUFD vencido"), "BO")
        self.assertEqual(B.pais_del_texto("CLAVE DE ACCESO REGISTRADA"), "EC")
        self.assertEqual(B.pais_del_texto("DGI: TotalITBMS no coincide"), "PA")
        self.assertEqual(B.pais_del_texto("Execution Timeout Expired"), "")
        self.assertEqual(B.pais_del_texto("DIAN y Hacienda"), "")             # dos países: no adivina

    def test_elegido_manda(self):
        p = B.analizar_uno("Hacienda rechazó", pais="EC")
        self.assertEqual((p["pais"], p["pais_auto"]), ("EC", False))


class Semaforo(unittest.TestCase):
    def test_verde_timeout_con_pais(self):
        p = B.analizar_uno("Execution Timeout Expired", pais="EC")
        self.assertEqual((p["color"], p["accion"], p["herramienta"][0]), (B.VERDE, PN.A_MISMO, "pendientes"))
        self.assertEqual(p["gasta_numero"], "No: mismo número")
        self.assertIn("tardó más de lo permitido", p["para_cliente"])

    def test_sin_pais_pide_elegirlo(self):
        p = B.analizar_uno("Execution Timeout Expired")
        self.assertEqual(p["color"], B.AMARILLO)
        self.assertTrue(p["pasos"][0].startswith("Elige el país"))

    def test_rojo_ya_lo_tiene(self):
        p = B.analizar_uno("CLAVE DE ACCESO REGISTRADA")
        self.assertEqual((p["color"], p["accion"], p["herramienta"]), (B.ROJO, PN.A_NO, None))
        self.assertEqual(p["llego"], "Sí, el ente ya lo tiene")

    def test_reintento_automatico_no_se_reenvia(self):
        p = B.analizar_uno("ErrorEnvioAutorizador", pais="CO")
        self.assertEqual((p["color"], p["accion"]), (B.ROJO, PN.A_NO))

    def test_costa_rica_rechazo(self):
        p = B.analizar_uno("Rechazado por Hacienda: CABYS inexistente")
        self.assertEqual((p["pais"], p["accion"], p["herramienta"][0]), ("CR", PN.A_CR, "reemision_cr"))
        self.assertEqual(p["frase"], "Va con consecutivo nuevo")
        self.assertTrue(any("CABYS" in c for c, _a in p["especificas"]))

    def test_identificacion_es_del_hotel(self):
        p = B.analizar_uno("El número de identificación es inválido", pais="CO")
        self.assertEqual((p["accion"], p["frase"], p["herramienta"]), (PN.A_PERFIL, "Lo hace el hotel", None))
        self.assertEqual(len([x for x in p["pasos"] if "perfil" in x.lower()]), 1)   # sin pasos repetidos

    def test_web_y_simphony(self):
        p = B.analizar_uno("Execution Timeout Expired", pais="EC", origen="web")
        self.assertEqual((p["accion"], p["herramienta"][0]), (PN.A_WEB, "reproceso_web"))
        p = B.analizar_uno("Execution Timeout Expired", pais="CO", origen="simphony")
        self.assertEqual(p["herramienta"][0], "reprocesador_simphony")

    def test_sin_numero(self):
        p = B.analizar_uno("Execution Timeout Expired", pais="BO", tiene_numero=False)
        self.assertEqual((p["accion"], p["gasta_numero"]), (PN.A_NUEVO, "Sí: usa el siguiente número"))


class Texto(unittest.TestCase):
    def test_resumen_y_plan(self):
        planes = B.analizar(B.EJEMPLO)
        self.assertEqual(len(planes), 4)
        r = B.resumen(planes)
        self.assertTrue(r.startswith("4 mensajes:"))
        self.assertIn("NO se reenvía", r)
        t = B.texto_plan(planes)
        self.assertIn("Paso 1:", t)
        self.assertIn("[NO REENVIAR]", t)
        self.assertEqual(B.resumen([]), "Pega un mensaje de error para empezar.")

    def test_sin_dato_del_huesped(self):
        p = B.analizar_uno("El número de identificación es inválido 1712345678", pais="EC")
        self.assertNotIn("1712345678", p["para_cliente"])


class Abrir(unittest.TestCase):
    def test_orden_en_exe_y_en_python(self):
        self.assertEqual(B.orden_abrir("x.py"), [sys.executable, "x.py"])
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertEqual(B.orden_abrir("x.py"), [sys.executable, "--ejecutar", "x.py"])

    def test_registrado_en_el_centro(self):
        import satcom_app
        import satcom_dashboard as D
        self.assertIn("brujula.py", satcom_app.PROPIOS)
        m = [x for x in D.MODULOS if x["clave"] == "brujula"]
        self.assertEqual(m[0]["script"], "brujula.py")
        D.cargar_modulos(_base.temporal())
        self.assertIn("brujula", [x["clave"] for x in D.cargar_modulos.mas])
        for _k, _n, script in list(B.HERRAMIENTA.values()) + [B.SIMPHONY]:
            self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(B.__file__), script)), script)
            self.assertIn(script, satcom_app.PROPIOS)

    def test_pendientes_abre_cr_por_ejecutar_en_el_exe(self):
        with open(PN.__file__, encoding="utf-8") as fh:
            self.assertIn('"--ejecutar", script', fh.read())


class Ventana(unittest.TestCase):
    def test_ventana_offscreen(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            app, v = B.gui(ejecutar=False)
        except ImportError:
            self.skipTest("sin PySide6")
        v.entrada.setPlainText(B.EJEMPLO)
        v.analizar()
        self.assertEqual(len(v.planes), 4)
        self.assertEqual(v.lista.count(), 5)                   # 4 tarjetas + el espacio final
        self.assertTrue(v.b_copiar.isEnabled())
        v.limpiar()
        self.assertEqual(v.lista.count(), 1)
        v.close()


if __name__ == "__main__":
    unittest.main()
