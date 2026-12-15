# -*- coding: utf-8 -*-
"""Modo Costa Rica del Reprocesador de tramas: pasos, ensayo por defecto y palabra escrita. Datos inventados."""
import os, sys, tempfile, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
sys.path.insert(0, os.path.dirname(AQUI))
import reprocesador_tramas as RP
from test_cr_nucleo_20261215 import FILAS, hacer_xlsx, DTO, AHORA                 # noqa: E402
from test_reemision_cr import _Conexion, fila_sec                               # noqa: E402


class Pasos(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="satcom_crm_")
        self.x = os.path.join(self.d, "r.xlsx")
        hacer_xlsx(self.x, FILAS[:7])                       # titulo, cabecera y 5 validas
        self.m = RP.ModoCR()
        self.cn = _Conexion([fila_sec(1, "3101000001", "00010", 18999)])

    def test_excel_y_plan(self):
        inf = self.m.cargar_excel(self.x)
        self.assertIn("se pueden reemitir", inf)
        txt = self.m.ver_plan({"001-00010-01": 19000})
        self.assertIn("19000 a 19004", txt)
        self.assertEqual(len(self.m.plan["asignaciones"]), 5)

    def test_plan_con_la_bd_solo_lectura(self):
        self.m.cargar_excel(self.x)
        self.m.ver_plan(cn=self.cn)                          # lee el siguiente: 19000
        self.assertEqual(self.m.plan["asignaciones"][0].consecutivo_nuevo, 19000)
        self.assertEqual(self.cn.pendiente, {})

    def test_sin_la_palabra_no_escribe_nada(self):
        self.m.cargar_excel(self.x)
        self.m.ver_plan({"001-00010-01": 19000})
        espia = _Espia(self.cn)
        for palabra in ("", "avanzar", "SI", "AVANZAR ya"):
            with self.assertRaises(PermissionError):
                self.m.avanzar(espia, palabra, real=True)
        self.assertEqual(espia.llamadas, [])                 # ni siquiera se abre un cursor
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18999])

    def test_ensayo_por_defecto_hace_rollback(self):
        self.m.cargar_excel(self.x)
        self.m.ver_plan({"001-00010-01": 19000})
        hechos = self.m.avanzar(self.cn)
        self.assertEqual((hechos[0]["antes"], hechos[0]["despues"]), (18999, 19004))
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [18999])
        self.assertEqual((self.cn.commits, self.cn.rollbacks), (0, 1))

    def test_con_la_palabra_avanza_y_lo_registra(self):
        self.m.cargar_excel(self.x)
        self.m.ver_plan({"001-00010-01": 19000})
        reg = os.path.join(self.d, "registro.jsonl")
        viejo = self.m.N.ruta_registro
        self.m.N.ruta_registro = lambda carpeta=None: reg
        try:
            self.m.avanzar(self.cn, "AVANZAR", real=True)
        finally:
            self.m.N.ruta_registro = viejo
        self.assertEqual([f["Secuencia"] for f in self.cn.filas], [19004])
        self.assertEqual(self.cn.commits, 1)
        self.assertTrue(os.path.isfile(reg))

    def test_sin_plan_no_avanza(self):
        with self.assertRaises(ValueError):
            self.m.avanzar(self.cn, "AVANZAR", real=True)

    def test_dtos_en_lotes(self):
        self.m.cargar_excel(self.x)
        self.m.ver_plan({"001-00010-01": 19000})
        dtos = os.path.join(self.d, "dtos")
        os.makedirs(dtos)
        for a in self.m.plan["asignaciones"]:
            with open(os.path.join(dtos, "Comprobante_%s.xml" % a.comp.id_req), "w", encoding="utf-8") as f:
                f.write(DTO % dict(nd="%010d" % a.comp.partes["consecutivo"], clave=a.comp.clave, idr=a.comp.id_req))
        r = self.m.armar_dtos(dtos, self.d)
        self.assertEqual(len(r["listos"]), 5)

    def test_siguientes_en_texto(self):
        self.assertEqual(RP.leer_siguientes_texto("001-00010-01=18400\n\n001-00005-01 = 9"),
                         {"001-00010-01": 18400, "001-00005-01": 9})
        with self.assertRaises(ValueError):
            RP.leer_siguientes_texto("18400")


class _Espia:
    def __init__(self, cn):
        self.cn, self.llamadas = cn, []

    def cursor(self):
        self.llamadas.append("cursor")
        return self.cn.cursor()

    def commit(self):
        self.llamadas.append("commit")

    def rollback(self):
        self.llamadas.append("rollback")


class Ventana(unittest.TestCase):
    def test_dialogo_se_abre_y_el_boton_real_espera_la_palabra(self):
        app = RP.QApplication.instance() or RP.QApplication([])
        padre = RP.QWidget()
        d = RP.DialogoCostaRica(padre)
        self.assertFalse(d.b_real.isEnabled())
        d.e_palabra.setText("AVANZAR")
        self.assertTrue(d.b_real.isEnabled())
        d.e_palabra.setText("avanzar")
        self.assertFalse(d.b_real.isEnabled())
        d.close()
        self.assertTrue(app)


if __name__ == "__main__":
    unittest.main()
